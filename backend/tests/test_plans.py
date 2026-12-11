import pytest

from apps.billing import entitlements
from apps.billing.models import Invoice, Plan, PlanPriceHistory, Subscription
from apps.tenants.models import Pharmacy

from .test_foundation import platform_admin, platform_client, two_pharmacies  # noqa: F401
from .test_phase3 import env  # noqa: F401

pytestmark = pytest.mark.django_db
P = "/api/v1/platform/billing/plans/"


@pytest.fixture
def pc(two_pharmacies):
    return two_pharmacies


def make(pc, code="basic", **kw):
    r = pc.post(P, {"name": code.title(), "code": code, "price": "100", "currency": "SLE", "interval": "monthly", "max_branches": 2, "max_users": 5, **kw}, format="json")
    assert r.status_code == 201, r.data
    return r.data


def test_create_edit_and_unique_code(pc):
    p = make(pc)
    assert PlanPriceHistory.objects.filter(plan_id=p["id"]).count() == 1
    assert pc.post(P, {"name": "X", "code": "BASIC", "price": "5", "currency": "SLE", "interval": "monthly"}, format="json").status_code == 400
    assert pc.post(P, {"name": "X", "code": "neg", "price": "-5", "currency": "SLE", "interval": "monthly"}, format="json").status_code == 400
    assert pc.post(P, {"name": "X", "code": "zero", "price": "5", "currency": "SLE", "interval": "monthly", "max_users": 0}, format="json").status_code == 400
    assert pc.patch(f"{P}{p['id']}/", {"name": "Basic+", "max_users": 8}, format="json").data["max_users"] == 8
    assert pc.patch(f"{P}{p['id']}/", {"price": "1"}, format="json").status_code == 400  # prices go through the price action


def test_price_change_keeps_history_and_protects_subscribers(pc, two_pharmacies):
    from apps.billing import services
    p = Plan.objects.get(pk=make(pc)["id"])
    g = Pharmacy.objects.get(slug="greenlife")
    inv = services.issue_invoice(pharmacy=g, plan=p, actor=None)
    assert inv.amount == 100
    r = pc.post(f"{P}{p.pk}/price/", {"price": "150", "reason": "Costs"}, format="json")
    assert r.status_code == 400 and "confirm" in r.data["error"]["message"]
    assert pc.post(f"{P}{p.pk}/price/", {"price": "150", "reason": ""}, format="json", ).status_code == 400
    assert pc.post(f"{P}{p.pk}/price/", {"price": "150", "reason": "Costs", "confirm_existing": True}, format="json").status_code == 201
    p.refresh_from_db()
    assert p.price == 150
    inv.refresh_from_db()
    assert inv.amount == 100  # issued invoice untouched
    nxt = services.issue_invoice(pharmacy=g, plan=p, actor=None)
    assert nxt.amount == 100  # the subscriber keeps the agreed price
    other = services.issue_invoice(pharmacy=Pharmacy.objects.get(slug="bluecross"), plan=p, actor=None)
    assert other.amount == 150  # new subscribers pay the current price
    d = pc.get(f"{P}{p.pk}/").data
    assert [float(h["new_price"]) for h in d["price_history"]] == [150, 100] and d["price_history"][0]["reason"] == "Costs"


def test_future_dated_price_waits_for_its_day(pc):
    from datetime import timedelta
    from django.utils import timezone
    from apps.billing import plan_services
    p = Plan.objects.get(pk=make(pc)["id"])
    day = (timezone.now().date() + timedelta(days=5)).isoformat()
    assert pc.post(f"{P}{p.pk}/price/", {"price": "120", "reason": "Later", "effective_date": day}, format="json").data["applied"] is False
    p.refresh_from_db(); assert p.price == 100
    assert plan_services.apply_due_price_changes() == 0
    PlanPriceHistory.objects.filter(plan=p, applied=False).update(effective_date=timezone.now().date())
    assert plan_services.apply_due_price_changes() == 1 and plan_services.apply_due_price_changes() == 0
    p.refresh_from_db(); assert p.price == 120


def test_state_and_delete_rules(pc):
    from apps.billing import services
    unused = make(pc, "unused")
    used = Plan.objects.get(pk=make(pc, "used")["id"])
    services.issue_invoice(pharmacy=Pharmacy.objects.get(slug="greenlife"), plan=used, actor=None)
    assert pc.post(f"{P}{used.pk}/state/", {"action": "deactivate"}, format="json").data["status"] == "inactive"
    assert pc.post(f"{P}{used.pk}/state/", {"action": "activate"}, format="json").data["status"] == "active"
    assert pc.post(f"{P}{used.pk}/state/", {"action": "archive"}, format="json").data["status"] == "archived"
    assert pc.post(f"{P}{used.pk}/state/", {"action": "activate"}, format="json").status_code == 400
    assert pc.post(f"{P}{used.pk}/state/", {"action": "restore"}, format="json").data["status"] == "inactive"
    assert pc.delete(f"{P}{used.pk}/").status_code == 400 and Invoice.objects.filter(plan=used).exists()
    assert pc.delete(f"{P}{unused['id']}/").status_code == 204
    assert pc.post("/api/v1/platform/billing/invoices/issue/", {"pharmacy": Pharmacy.objects.get(slug="bluecross").pk, "plan": used.pk}, format="json").status_code == 404


def test_migration_moves_only_tenants_that_fit(pc, env):
    from apps.billing import services
    old, small = Plan.objects.get(pk=make(pc, "old", max_branches=5)["id"]), make(pc, "small", max_branches=1, max_users=50)
    big = make(pc, "big", max_branches=5, max_users=50)
    g, b = env["g"], env["b"]  # greenlife has 2 branches, bluecross 1
    for t in (g, b):
        services.issue_invoice(pharmacy=t, plan=old, actor=None)
    pv = pc.post(f"{P}{old.pk}/migrate/", {"target": small["id"]}, format="json").data
    assert pv["movable"] == 1 and pv["blocked"] == 1
    r = pc.post(f"{P}{old.pk}/migrate/", {"target": small["id"], "confirm": True}, format="json")
    assert r.status_code == 400  # a reason is required
    r = pc.post(f"{P}{old.pk}/migrate/", {"target": small["id"], "confirm": True, "reason": "Retiring"}, format="json").data
    assert r["moved"] == 1 and r["blocked_tenants"] == ["Green Life Pharmacy"]
    assert Subscription.objects.get(pharmacy=g).plan_id == old.pk and Subscription.objects.get(pharmacy=b).plan.code == "small"
    assert pc.delete(f"{P}{old.pk}/").status_code == 400
    assert pc.patch(f"{P}{old.pk}/", {"max_branches": 1}, format="json").status_code == 400  # greenlife already uses 2


def test_limits_are_enforced_by_the_api(env, pc):
    from apps.billing import services
    plan = Plan.objects.get(pk=make(pc, "tiny", max_branches=2, max_users=3)["id"])
    g = env["g"]
    services.issue_invoice(pharmacy=g, plan=plan, actor=None)
    a = env["admin_g"]
    r = a.post("/api/v1/branches/", {"name": "Third", "code": "B3"}, format="json")
    assert r.status_code == 403 and r.data["error"]["code"] == "plan_limit_reached" and "allows 2 branches" in r.data["error"]["message"]
    # admin + manager + cashier already fill 3 seats
    assert entitlements.usage(g)["users"] == 3
    body = {"email": "x@green.test", "full_name": "Extra", "role": "cashier", "branch": env["main"].pk}
    assert a.post("/api/v1/staff/", body, format="json").status_code == 403
    Plan.objects.filter(pk=plan.pk).update(max_users=4, max_branches=3)
    assert a.post("/api/v1/staff/", body, format="json").status_code == 201
    assert a.post("/api/v1/branches/", {"name": "Third", "code": "B3"}, format="json").status_code == 201
    # switching a person back on needs a seat as well
    uid = a.get("/api/v1/staff/").data["results"][0]["id"]
    assert a.patch(f"/api/v1/staff/{env['cash'].pk}/", {"is_active": False}, format="json").status_code == 200
    assert a.post("/api/v1/staff/", {**body, "email": "y@green.test"}, format="json").status_code == 201
    assert a.patch(f"/api/v1/staff/{env['cash'].pk}/", {"is_active": True}, format="json").status_code == 403
    # other pharmacies with no subscription are never limited
    assert env["admin_b"].post("/api/v1/branches/", {"name": "N", "code": "NEW"}, format="json").status_code == 201


def test_plan_modules_are_enforced_on_the_api(env, pc):
    from apps.billing import services
    plan = Plan.objects.get(pk=make(pc, "lite", modules=["medicines"])["id"])
    services.issue_invoice(pharmacy=env["g"], plan=plan, actor=None)
    a = env["admin_g"]
    assert a.get("/api/v1/medicines/").status_code == 200
    r = a.get("/api/v1/accounting/expenses/")
    assert r.status_code == 403 and r.data["error"]["code"] == "feature_not_in_plan"
    assert pc.post(P, {"name": "X", "code": "bad", "price": "5", "currency": "SLE", "interval": "monthly", "modules": ["nope"]}, format="json").status_code == 400
    Plan.objects.filter(pk=plan.pk).update(modules=[])
    assert a.get("/api/v1/accounting/expenses/").status_code == 200  # empty list = everything


def test_modules_missing_from_the_plan_are_hidden_from_the_user_permissions(env):
    from apps.billing.models import Plan, Subscription
    me = lambda: env["admin_g"].get("/api/v1/auth/me/").data["permissions"]
    assert "inventory.view" in me()
    plan = Plan.objects.create(code="lite2", name="Lite", price=1, currency="SLE", interval="monthly", modules=["medicines"])
    from apps.billing import lifecycle
    lifecycle.start_subscription(env["g"], plan)
    perms = me()
    assert "medicine.view" in perms and "inventory.view" not in perms and "settings.manage" in perms
