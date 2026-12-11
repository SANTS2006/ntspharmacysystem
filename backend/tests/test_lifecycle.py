from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import lifecycle, services
from apps.billing.models import Invoice, Plan, Subscription
from apps.tenants.models import Pharmacy

from .test_foundation import STRONG, api, login, platform_admin, platform_client, register  # noqa: F401
from .test_foundation import temp_pw

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def setup(platform_admin):
    pc = platform_client(platform_admin)
    plan = Plan.objects.create(code="std", name="Std", price=100, currency="SLE", interval="monthly", max_branches=3, max_users=10)
    return pc, plan


def reg(pc, plan, slug, email, **kw):
    r = register(pc, slug.title(), slug, email, plan=plan.pk, **kw)
    assert r.status_code == 201, r.data
    return Pharmacy.objects.get(slug=slug)



def test_registration_starts_exact_14_day_trial_and_one_trial_per_business(setup):
    pc, plan = setup
    t = reg(pc, plan, "alpha", "a@alpha.test", registration_number="REG-1")
    s = t.subscription
    assert s.status == "trial" and (s.trial_ends_at - s.trial_started_at) == timedelta(days=14)
    again = reg(pc, plan, "alpha2", "other@alpha2.test", registration_number="reg-1")  # same business, new name
    assert again.subscription.status == "expired" and again.subscription.trial_started_at is None
    assert Invoice.objects.filter(pharmacy=again, kind="initial").count() == 1


def test_trial_expiry_locks_everyone_but_the_billing_admin_and_payment_unlocks(setup):
    from apps.accounts.models import User
    pc, plan = setup
    t = reg(pc, plan, "beta", "a@beta.test")
    admin = User.objects.get(tenant=t, email="a@beta.test")
    admin.set_password(STRONG); admin.must_change_password = False; admin.save()
    cash = User.objects.create_user("c@beta.test", STRONG, tenant=t, full_name="C", role=t.roles.get(code="cashier"), branch=t.branches.first() if hasattr(t, "branches") else None)
    tok = lambda e: api("beta", login("beta", e, STRONG).data["tokens"]["access"])  # noqa: E731
    a, c = tok("a@beta.test"), tok("c@beta.test")
    assert c.get("/api/v1/branches/").status_code in (200, 403)
    Subscription.objects.filter(pharmacy=t).update(trial_ends_at=timezone.now() - timedelta(minutes=1))
    assert lifecycle.expire_trials() == 1 and lifecycle.expire_trials() == 0  # idempotent
    assert Invoice.objects.filter(pharmacy=t).count() == 1
    r = c.get("/api/v1/branches/")
    assert r.status_code == 403 and r.data["error"]["code"] == "subscription_inactive"
    assert login("beta", "c@beta.test", STRONG).status_code == 403  # staff cannot sign in
    assert a.get("/api/v1/branches/").status_code == 403  # the admin cannot run the pharmacy...
    sub = a.get("/api/v1/subscription/")
    assert sub.status_code == 200 and sub.data["subscription"]["status"] == "expired"  # ...but sees billing
    inv = Invoice.objects.get(pharmacy=t)
    services.mark_paid(inv.pk, method="monime", reference="ref-1", actor=None)
    assert Subscription.objects.get(pharmacy=t).status == "active"
    assert a.get("/api/v1/branches/").status_code == 200 and c.get("/api/v1/branches/").data.get("error", {}).get("code") != "subscription_inactive"
    assert login("beta", "c@beta.test", STRONG).status_code == 200


def test_renewals_are_invoiced_once_and_unpaid_ones_pause_the_pharmacy(setup):
    pc, plan = setup
    t = reg(pc, plan, "gamma", "a@gamma.test")
    inv = Invoice.objects.create(number="X1", pharmacy=t, plan=plan, amount=100, currency="SLE", due_date=timezone.now().date())
    Subscription.objects.filter(pharmacy=t).update(status="trial", trial_ends_at=timezone.now() - timedelta(minutes=1))
    lifecycle.expire_trials(); Invoice.objects.filter(pharmacy=t, number="X1").delete()
    services.mark_paid(Invoice.objects.get(pharmacy=t).pk, method="cash", reference="p1", actor=None)
    sub = Subscription.objects.get(pharmacy=t)
    sub.current_period_end = timezone.now().date() + timedelta(days=3); sub.save()
    assert lifecycle.issue_renewals() == 1 and lifecycle.issue_renewals() == 0  # one invoice per period
    renewal = Invoice.objects.get(pharmacy=t, kind="renewal")
    assert renewal.period_start == sub.current_period_end
    Subscription.objects.filter(pharmacy=t).update(current_period_end=timezone.now().date() - timedelta(days=1))
    assert lifecycle.mark_overdue() == 1 and Subscription.objects.get(pharmacy=t).status == "past_due"
    services.mark_paid(renewal.pk, method="cash", reference="p2", actor=None)
    sub.refresh_from_db()
    assert sub.status == "active" and sub.current_period_end > timezone.now().date()
    with pytest.raises(Exception):
        lifecycle.move(sub, "trial")  # not an allowed transition


def test_company_status_changes_need_reasons_end_sessions_and_restore(setup):
    from apps.accounts.models import User
    pc, plan = setup
    t = reg(pc, plan, "delta", "a@delta.test")
    base = f"/api/v1/platform/pharmacies/{t.pk}/"
    admin = User.objects.get(tenant=t)
    v0 = admin.credential_version
    assert pc.post(base + "suspend/", {}, format="json").status_code == 400  # reason required
    assert pc.post(base + "suspend/", {"reason": "Complaint"}, format="json").status_code == 200
    admin.refresh_from_db(); assert admin.credential_version > v0
    assert pc.post(base + "restore/", {}, format="json").status_code == 400  # not deleted
    assert pc.post(base + "delete/", {"reason": "Closed down"}, format="json").status_code == 200
    ids = lambda q: {p["id"] for p in pc.get("/api/v1/platform/pharmacies/" + q).data["results"]}  # noqa: E731
    assert t.pk not in ids("") and t.pk in ids("?status=deleted")
    assert pc.post(base + "suspend/", {"reason": "x"}, format="json").status_code == 400  # restore first
    assert pc.post(base + "restore/", {}, format="json").status_code == 200
    assert [h["to"] for h in pc.get(base + "history/").data] == ["active", "deleted", "suspended"]
    t.refresh_from_db(); assert t.status == "active" and t.deleted_at is None


def test_upgrade_is_prorated_and_downgrade_waits_for_renewal(setup):
    from apps.accounts.models import User
    pc, plan = setup
    big = Plan.objects.create(code="big", name="Big", price=300, currency="SLE", interval="monthly", max_branches=9, max_users=50)
    small = Plan.objects.create(code="small", name="Small", price=50, currency="SLE", interval="monthly", max_branches=1, max_users=5)
    t = reg(pc, plan, "eps", "a@eps.test")
    u = User.objects.get(tenant=t); u.set_password(STRONG); u.must_change_password = False; u.save()
    a = api("eps", login("eps", "a@eps.test", STRONG).data["tokens"]["access"])
    assert a.post("/api/v1/subscription/change-plan/", {"plan": big.pk}, format="json").data["mode"] == "switched"  # still on trial
    Subscription.objects.filter(pharmacy=t).update(trial_ends_at=timezone.now() - timedelta(minutes=1))
    lifecycle.expire_trials()
    old = Invoice.objects.get(pharmacy=t, status="issued")
    assert a.post("/api/v1/subscription/change-plan/", {"plan": plan.pk}, format="json").data["mode"] == "switched"
    assert Invoice.objects.get(pk=old.pk).status == "void"
    services.mark_paid(Invoice.objects.get(pharmacy=t, status="issued").pk, method="cash", reference="e1", actor=None)
    up = a.post("/api/v1/subscription/change-plan/", {"plan": big.pk}, format="json").data
    assert up["mode"] == "upgrade" and 0 < float(up["amount"]) <= 200
    services.mark_paid(up["invoice"], method="cash", reference="e2", actor=None)
    sub = Subscription.objects.get(pharmacy=t)
    assert sub.plan_id == big.pk and sub.status == "active"
    assert a.post("/api/v1/subscription/change-plan/", {"plan": small.pk}, format="json").data["mode"] == "scheduled"
    sub.refresh_from_db(); assert sub.plan_id == big.pk and sub.scheduled_plan_id == small.pk  # nothing changes yet
    plans = {p["name"]: p for p in a.get("/api/v1/subscription/plans/").data}
    assert plans["Big"]["current"] and not plans["Small"]["blockers"]
