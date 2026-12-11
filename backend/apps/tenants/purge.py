"""Permanent deletion of a pharmacy's business data.

What is erased: every record the pharmacy owned (medicines, stock, sales, customers, staff pay, ...), its branches and roles, its logo and
website, and the personal details of its users. What is kept, on purpose: the audit trail (it is append-only), the platform's own invoices,
payments and withdrawals (financial records), and a bare tenant row (name and address cleared, address reserved) that those records point to."""
from django.apps import apps
from django.conf import settings
from django.db import transaction
from django.db.models import ProtectedError, RestrictedError
from django.utils import timezone
from rest_framework import serializers

from apps.accounts.models import User
from apps.audit import services as audit
from apps.core.models import TenantOwnedModel

from .models import Pharmacy


def check_ready(p: Pharmacy, confirm: str):
    if p.status != Pharmacy.Status.DELETED:
        raise serializers.ValidationError({"detail": "Only a deleted company can be permanently deleted."})
    if p.purged_at:
        raise serializers.ValidationError({"detail": "This company's data was already permanently deleted."})
    wait = getattr(settings, "PURGE_AFTER_DAYS", 30)
    if p.deleted_at and timezone.now() < p.deleted_at + timezone.timedelta(days=wait):
        raise serializers.ValidationError({"detail": f"A company must stay deleted for {wait} days before its data can be erased, so it can still be restored."})
    from apps.payments.models import Withdrawal
    if Withdrawal.objects.filter(tenant=p, status__in=["pending", "processing"]).exists():
        raise serializers.ValidationError({"detail": "A withdrawal is still in progress for this company."})
    if confirm.strip() != p.slug:
        raise serializers.ValidationError({"confirm": "Type the company's web address name exactly to confirm."})


def tenant_models():
    return [m for m in apps.get_models() if issubclass(m, TenantOwnedModel) and not m._meta.abstract]


@transaction.atomic
def purge(p: Pharmacy, *, actor, reason: str, confirm: str, request=None) -> dict:
    check_ready(p, confirm)
    if not reason.strip():
        raise serializers.ValidationError({"reason": "A reason is required."})
    pending, removed = tenant_models(), 0
    for _ in range(12):  # records point at each other; keep going until nothing more can go
        stuck = []
        for m in pending:
            try:
                n, _x = m.all_objects.filter(tenant_id=p.pk).delete()
                removed += n
            except (ProtectedError, RestrictedError):
                stuck.append(m)
        if not stuck:
            break
        pending = stuck
    else:
        raise serializers.ValidationError({"detail": "Some records are still linked to each other and could not be erased. Nothing was changed."})
    users = User.objects.filter(tenant_id=p.pk)
    for u in users:
        User.objects.filter(pk=u.pk).update(email=f"removed-{u.pk}@removed.invalid", full_name="Removed user", phone="", is_active=False,
                                            password="!", credential_version=u.credential_version + 1)
    if p.logo:
        p.logo.delete(save=False)
    for f, v in dict(name=f"Removed pharmacy {p.pk}", description="", registration_number="", license_number="", address="", region="", city="",
                     contact_email="", contact_phone="", website_config={}, settings={}, license_expiry=None).items():
        setattr(p, f, v)
    p.custom_domain = None
    p.purged_at = timezone.now()
    p.save()
    audit.record("company.purged", actor=actor, tenant=p, target=p, request=request, reason=reason[:255], records_removed=removed)
    return {"records_removed": removed, "users_anonymised": users.count()}
