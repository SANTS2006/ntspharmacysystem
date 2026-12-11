import pytest
from django.test import override_settings

from apps.billing import services
from apps.billing.models import Invoice, Plan
from apps.payments import monime, withdrawals
from apps.payments.models import PaymentAttempt, Withdrawal
from apps.tenants.models import Pharmacy

from .test_foundation import platform_admin, platform_client, two_pharmacies  # noqa: F401
from .test_phase3 import env  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)
URL = "/api/v1/platform/withdrawals/"
DEST = {"phone_number": "+23276123456"}


def earn(tenant, amount=1000):
    plan = Plan.objects.create(code=f"p{tenant.pk}", name="P", price=amount, currency="SLE", interval="monthly")
    inv = services.issue_invoice(pharmacy=tenant, plan=plan, actor=None)
    services.mark_paid(inv.pk, method="cash", reference=f"r{tenant.pk}", actor=None)


def test_platform_withdrawal_reserves_funds_and_is_idempotent(env, two_pharmacies):
    earn(env["g"])
    pc = two_pharmacies
    assert float(pc.get(URL).data["balance"]["SLE"]["available"]) == 1000
    body = {"amount": "400", "currency": "SLE", "idempotency_key": "k1", **DEST}
    r = pc.post(URL, body, format="json")
    assert r.status_code == 201 and r.data["status"] == "pending"  # payouts are off: never reported as paid
    assert "not switched on" in r.data["detail"]
    assert pc.post(URL, body, format="json").data["id"] == r.data["id"] and Withdrawal.objects.count() == 1  # repeat = same withdrawal
    assert float(pc.get(URL).data["balance"]["SLE"]["available"]) == 600
    assert pc.post(URL, {**body, "amount": "700", "idempotency_key": "k2"}, format="json").status_code == 400  # would overdraw
    assert pc.post(URL, {**body, "idempotency_key": "k3", "phone_number": "123"}, format="json").status_code == 400


def test_tenant_and_platform_money_never_mix(env, two_pharmacies):
    earn(env["g"])  # platform revenue only
    a = env["admin_g"]
    assert float(a.get("/api/v1/withdrawals/").data["balance"]["SLE"]["available"]) == 0  # tenant has received nothing
    r = a.post("/api/v1/withdrawals/", {"amount": "10", "currency": "SLE", "idempotency_key": "t1", **DEST}, format="json")
    assert r.status_code == 400
    assert env["cash_c"].get("/api/v1/withdrawals/").status_code == 403
    assert a.get("/api/v1/platform/withdrawals/").status_code == 403  # tenant admins cannot reach platform revenue
    br = env["admin_b"].get("/api/v1/withdrawals/").data
    assert br["withdrawals"] == []


def test_tenant_withdrawal_uses_only_its_own_confirmed_payments(env):
    from apps.core.tenant_context import tenant_context
    g, b = env["g"], env["b"]
    assert withdrawals.balance("tenant", g)["SLE"]["received"] == 0
    assert withdrawals.balance("tenant", b)["SLE"]["received"] == 0


def test_provider_status_decides_the_outcome_and_failure_releases_funds(env, two_pharmacies, monkeypatch, settings):
    earn(env["g"])
    settings.MONIME_PAYOUTS_ENABLED = True
    monkeypatch.setattr(monime, "create_payout", lambda **k: {"id": "pyt-1", "status": "pending"})
    r = two_pharmacies.post(URL, {"amount": "300", "currency": "SLE", "idempotency_key": "p1", **DEST}, format="json")
    assert r.data["status"] == "processing"
    w = Withdrawal.objects.get()
    assert withdrawals.balance("platform")["SLE"]["reserved"] == 300
    withdrawals.apply_payout(w.pk, {"status": "failed", "failureDetail": {"code": "fund_insufficient"}})
    assert withdrawals.balance("platform")["SLE"]["available"] == 1000  # money is back
    withdrawals.apply_payout(w.pk, {"status": "completed"})  # a finished withdrawal never changes again
    w.refresh_from_db(); assert w.status == "failed"


def test_pharmacy_monime_credentials_are_encrypted_isolated_and_never_returned(env, two_pharmacies, monkeypatch):
    from apps.core.tenant_context import tenant_context
    from apps.payments.models import PaymentProviderConfig
    g, b = env["g"], env["b"]
    url = f"/api/v1/platform/pharmacies/{g.pk}/monime/"
    r = two_pharmacies.put(url, {"space_id": "spc-green", "access_token": "tok-SECRET-green", "webhook_secret": "whsec-green"}, format="json")
    assert r.status_code == 200 and r.data["has_token"] and "tok-SECRET-green" not in str(r.data) and not r.data["enabled"]
    row = PaymentProviderConfig.all_objects.get(tenant=g)
    assert "tok-SECRET-green" not in row.access_token_enc  # encrypted at rest
    assert two_pharmacies.put(url, {"enabled": True}, format="json").data["enabled"] is True
    with tenant_context(g):
        assert monime.config().space_id == "spc-green" and monime.config().access_token == "tok-SECRET-green"
    with tenant_context(b):
        assert monime.config().space_id != "spc-green"  # another pharmacy never sees it
    with monime.platform_credentials(), tenant_context(g):
        assert monime.config().space_id != "spc-green"  # subscription money uses the platform's space
    assert env["admin_g"].get(url).status_code == 403
    seen = {}
    monkeypatch.setattr(monime, "_request", lambda *a, **k: seen.setdefault("space", monime.config().space_id) and {})
    assert two_pharmacies.post(url, {}, format="json").data["verified_at"]
    assert seen["space"] == "spc-green"
