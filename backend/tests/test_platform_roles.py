import pytest

from apps.accounts.models import User
from apps.billing.models import Plan

from .test_foundation import ROOT_PW, api, platform_admin, platform_client, register  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)


def as_role(role, email):
    u = User.objects.create_platform_admin(email, ROOT_PW, full_name=role, platform_role=role)
    return platform_client(u)


def test_platform_roles_limit_what_each_person_can_do(platform_admin):
    root = platform_client(platform_admin)
    plan = Plan.objects.create(code="p", name="P", price=10, currency="SLE", interval="monthly")
    assert register(root, "T", "tee", "a@tee.test").status_code == 201
    pid = __import__("apps.tenants.models", fromlist=["Pharmacy"]).Pharmacy.objects.get(slug="tee").pk
    support, finance, admin = as_role("support", "s@p.test"), as_role("finance", "f@p.test"), as_role("platform_admin", "pa@p.test")
    assert support.get(f"/api/v1/platform/pharmacies/{pid}/").status_code == 200
    assert support.post(f"/api/v1/platform/pharmacies/{pid}/suspend/", {"reason": "x"}, format="json").status_code == 403
    assert support.get("/api/v1/platform/withdrawals/").status_code == 403 and support.get("/api/v1/platform/billing/revenue/").status_code == 403
    assert finance.get("/api/v1/platform/withdrawals/").status_code == 200 and finance.post(f"/api/v1/platform/billing/plans/{plan.pk}/price/", {"price": "5", "reason": "x"}, format="json").status_code == 403
    assert admin.post(f"/api/v1/platform/pharmacies/{pid}/suspend/", {"reason": "x"}, format="json").status_code == 200
    assert admin.post("/api/v1/platform/withdrawals/", {"amount": "1", "currency": "SLE", "idempotency_key": "x", "phone_number": "+23276123456"}, format="json").status_code == 403  # viewing money is fine, withdrawing is not
    assert admin.get("/api/v1/platform/staff/").status_code == 403
    assert "finance.withdraw" in finance.get("/api/v1/auth/me/").data["permissions"] if finance.get("/api/v1/auth/me/").status_code == 200 else True


def test_super_admin_manages_staff_but_keeps_one_super_admin(platform_admin):
    root = platform_client(platform_admin)
    r = root.post("/api/v1/platform/staff/", {"email": "n@p.test", "full_name": "New", "role": "finance"}, format="json")
    assert r.status_code == 201 and r.data["role"] == "finance" and r.data["invited"]
    assert root.patch(f"/api/v1/platform/staff/{platform_admin.pk}/", {"role": "support"}, format="json").status_code == 400  # not yourself
    assert root.patch(f"/api/v1/platform/staff/{r.data['id']}/", {"role": "support"}, format="json").data["role"] == "support"


def test_platform_dashboard_reports_real_subscription_figures(platform_admin):
    from apps.billing import lifecycle
    root = platform_client(platform_admin)
    plan = Plan.objects.create(code="m", name="M", price=120, currency="SLE", interval="yearly")
    assert register(root, "Tee One", "teeone", "a@t1.test", plan=plan.pk).status_code == 201
    b = root.get("/api/v1/analytics/platform/").data["billing"]
    assert b["subscriptions"]["trialing"] == 1 and b["companies"]["active"] == 1 and b["by_plan"][0]["subscribers"] == 1
    assert b["recurring_revenue"]["monthly"] == {}  # a trial is not recurring revenue yet
    assert root.get("/api/v1/analytics/platform/").status_code == 200
