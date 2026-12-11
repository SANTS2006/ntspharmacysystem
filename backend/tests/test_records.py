from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.billing import lifecycle
from apps.billing.models import Plan, Subscription
from apps.notifications.models import Notification
from apps.tenants.models import Branch, RecordChange

from .test_foundation import ROOT_PW, platform_admin, platform_client, register, two_pharmacies  # noqa: F401
from .test_phase3 import env  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)


def test_records_edit_switch_off_and_restore_with_history(env, platform_admin):
    pc = platform_client(platform_admin)
    b = Branch.all_objects.get(tenant=env["g"], code="B2")
    url = f"/api/v1/platform/records/branches/{b.pk}/"
    assert pc.patch(url, {"name": "Renamed"}, format="json").status_code == 400  # a reason is required
    r = pc.patch(url, {"name": "Renamed", "reason": "Typo"}, format="json")
    assert r.status_code == 200 and r.data["tenant"] == "Green Life Pharmacy" and r.data["values"]["name"] == "Renamed"
    assert pc.patch(url, {"status": "inactive", "reason": "x"}, format="json").status_code == 400  # only allow-listed fields
    assert pc.post(url + "delete/", {"reason": "Closed"}, format="json").data["removed"] is True
    assert Branch.all_objects.get(pk=b.pk).status == "inactive"  # kept, just off
    assert [x["label"] for x in pc.get("/api/v1/platform/records/removed/").data] == ["Renamed"]
    assert pc.get("/api/v1/platform/records/?module=branches&state=removed").data[0]["id"] == b.pk
    assert pc.post(url + "restore/", {"reason": "Reopened"}, format="json").data["removed"] is False
    assert [c.action for c in RecordChange.objects.filter(record_id=b.pk).order_by("id")] == ["edit", "delete", "restore"]
    main = Branch.all_objects.get(tenant=env["g"], code="MAIN")
    pc.post(f"/api/v1/platform/records/branches/{b.pk}/delete/", {"reason": "again"}, format="json")
    assert pc.post(f"/api/v1/platform/records/branches/{main.pk}/delete/", {"reason": "no"}, format="json").status_code == 400  # last active branch
    assert env["admin_g"].get("/api/v1/platform/records/").status_code == 403  # pharmacies cannot use it
    staff = env["cash"]
    assert pc.post(f"/api/v1/platform/records/staff/{staff.pk}/delete/", {"reason": "left"}, format="json").status_code == 200
    staff.refresh_from_db(); assert not staff.is_active


def test_reminders_are_sent_once(platform_admin):
    pc = platform_client(platform_admin)
    plan = Plan.objects.create(code="r", name="R", price=10, currency="SLE", interval="monthly")
    assert register(pc, "Rem One", "remone", "a@rem.test", plan=plan.pk).status_code == 201
    Subscription.objects.update(trial_ends_at=timezone.now() + timedelta(days=2))
    assert lifecycle.send_reminders() == 1 and lifecycle.send_reminders() == 0


def test_permanent_deletion_erases_business_data_but_keeps_audit_and_money(env, platform_admin, settings):
    from apps.audit.models import AuditLog
    from apps.tenants.models import Pharmacy
    pc = platform_client(platform_admin)
    g = env["g"]
    url = f"/api/v1/platform/pharmacies/{g.pk}/purge/"
    body = {"reason": "Customer left", "confirm": "greenlife"}
    assert pc.post(url, body, format="json").status_code == 400  # not deleted yet
    assert pc.post(f"/api/v1/platform/pharmacies/{g.pk}/delete/", {"reason": "closing"}, format="json").status_code == 200
    assert pc.post(url, body, format="json").status_code == 400  # waiting period
    Pharmacy.objects.filter(pk=g.pk).update(deleted_at=timezone.now() - timedelta(days=31))
    assert pc.post(url, {**body, "confirm": "wrong"}, format="json").status_code == 400
    assert pc.post(url, {**body, "reason": ""}, format="json").status_code == 400
    r = pc.post(url, body, format="json")
    assert r.status_code == 200 and r.data["records_removed"] > 0
    assert not Branch.all_objects.filter(tenant=g).exists() and not User.objects.filter(tenant=g, is_active=True).exists()
    g.refresh_from_db(); assert g.purged_at and g.name.startswith("Removed") and g.slug == "greenlife"
    assert AuditLog.objects.filter(tenant=g, action="company.purged").exists()
    assert pc.post(url, body, format="json").status_code == 400  # only once
    other = platform_client(User.objects.create_platform_admin("sup@x.test", ROOT_PW, full_name="S", platform_role="platform_admin"))
    assert other.post(url, body, format="json").status_code == 403
