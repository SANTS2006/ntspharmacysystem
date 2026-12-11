"""The platform administrator connects each pharmacy to its own Monime space. Secrets go in, never come back out."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformAdmin
from apps.audit import services as audit
from apps.core.tenant_context import tenant_context
from apps.tenants.models import Pharmacy

from . import monime
from .crypto import encrypt
from .models import PaymentProviderConfig


def state(p: Pharmacy) -> dict:
    row = PaymentProviderConfig.all_objects.filter(tenant=p, provider="monime").first()
    if row is None:
        return {"configured": False, "enabled": False, "space_id": "", "has_token": False, "has_webhook_secret": False, "verified_at": None, "last_error": ""}
    return {"configured": bool(row.space_id and row.access_token_enc), "enabled": row.enabled, "space_id": row.space_id, "has_token": bool(row.access_token_enc),
            "has_webhook_secret": bool(row.webhook_secret_enc), "verified_at": row.verified_at, "last_error": row.last_error}


class In(serializers.Serializer):
    space_id = serializers.CharField(max_length=100, required=False)
    access_token = serializers.CharField(max_length=500, required=False, allow_blank=False, trim_whitespace=True)
    webhook_secret = serializers.CharField(max_length=500, required=False, allow_blank=False, trim_whitespace=True)
    enabled = serializers.BooleanField(required=False)


class PharmacyMonimeView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"GET": "companies.view", "PUT": "companies.edit", "POST": "companies.edit"}

    def get(self, request, pk):
        return Response(state(get_object_or_404(Pharmacy, pk=pk)))

    @transaction.atomic
    def put(self, request, pk):
        p = get_object_or_404(Pharmacy, pk=pk)
        s = In(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        row, created = PaymentProviderConfig.all_objects.get_or_create(tenant=p, provider="monime")
        changed = []
        if "space_id" in d:
            row.space_id = d["space_id"].strip()
            changed.append("space_id")
        for key, field in (("access_token", "access_token_enc"), ("webhook_secret", "webhook_secret_enc")):
            if key in d:  # sending a new value replaces (rotates) the old one
                setattr(row, field, encrypt(d[key]))
                changed.append(key)
        if "enabled" in d:
            if d["enabled"] and not (row.space_id and row.access_token_enc):
                raise serializers.ValidationError({"enabled": "Add the space id and access token first."})
            row.enabled = d["enabled"]
            changed.append("enabled")
        if set(changed) - {"enabled"}:
            row.verified_at, row.last_error = None, ""  # new credentials must be checked again
        row.save()
        audit.record("monime.credentials_updated", actor=request.user, tenant=p, target=p, request=request, fields=changed)  # field names only, never values
        return Response(state(p))

    def post(self, request, pk):
        """Check the saved credentials with a harmless read-only call to Monime."""
        p = get_object_or_404(Pharmacy, pk=pk)
        row = PaymentProviderConfig.all_objects.filter(tenant=p, provider="monime").first()
        if row is None or not (row.space_id and row.access_token_enc):
            raise serializers.ValidationError("Save the space id and access token first.")
        was = row.enabled
        PaymentProviderConfig.all_objects.filter(pk=row.pk).update(enabled=True)  # so config() picks them up for this call
        try:
            with tenant_context(p):
                monime.check_credentials()
            row.verified_at, row.last_error = timezone.now(), ""
        except monime.ProviderError as e:
            row.verified_at, row.last_error = None, str(e.detail)[:200]
        row.enabled = was
        row.save()
        audit.record("monime.credentials_checked", actor=request.user, tenant=p, target=p, request=request, ok=bool(row.verified_at))
        if not row.verified_at:
            from apps.notifications import inapp
            inapp.push(inapp.platform_admins(), kind="platform", level="error", title=f"Monime check failed for {p.name}", body=row.last_error, link=f"/pharmacies/{p.pk}")
        return Response(state(p))
