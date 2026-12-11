"""Global data management: a platform administrator can find, correct, switch off and bring back records across pharmacies.
Only an allow-list of record types is offered, always with the owning pharmacy shown, and nothing is ever destroyed: "delete"
switches a record off (it is hidden from the pharmacy) and "restore" switches it back on. Money records (payments, invoices, sales,
ledgers) are deliberately not here: they are corrected through reversals, never edited."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import IsPlatformAdmin
from apps.audit import services as audit
from apps.core.phone import normalize_phone
from apps.medicines.models import Medicine
from apps.procurement.models import Supplier

from .models import Branch, Pharmacy, RecordChange

# module -> (model, editable fields, (flag field, off value, on value), label field)
REGISTRY = {
    "branches": (Branch, ["name", "address", "phone", "email"], ("status", "inactive", "active"), "name"),
    "suppliers": (Supplier, ["name", "company_name", "contact_person", "email", "phone", "address", "country", "payment_terms_days"], ("status", "inactive", "active"), "name"),
    "medicines": (Medicine, ["name", "generic_name", "brand_name"], ("status", "inactive", "active"), "name"),
    "staff": (User, ["full_name", "phone"], ("is_active", False, True), "full_name"),
}


def rows(module):
    model = REGISTRY[module][0]
    return model.objects.filter(tenant__isnull=False).exclude(role__code="customer") if model is User else model.all_objects.all()


def get(module, pk):
    if module not in REGISTRY:
        raise serializers.ValidationError({"module": "Unknown record type."})
    return get_object_or_404(rows(module), pk=pk)


def is_off(module, obj) -> bool:
    flag, off, _ = REGISTRY[module][2]
    return getattr(obj, flag) == off


def out(module, obj) -> dict:
    fields = REGISTRY[module][1]
    return {"module": module, "id": obj.pk, "tenant": obj.tenant.name, "tenant_id": obj.tenant_id, "label": str(getattr(obj, REGISTRY[module][3])),
            "removed": is_off(module, obj), "values": {f: getattr(obj, f) for f in fields}}


def need_reason(d):
    reason = str((d or {}).get("reason", "")).strip()[:255]
    if not reason:
        raise serializers.ValidationError({"reason": "A reason is required."})
    return reason


def log(module, obj, action, before, after, reason, request):
    RecordChange.objects.create(module=module, record_id=obj.pk, label=str(getattr(obj, REGISTRY[module][3]))[:200], tenant_id=obj.tenant_id, action=action,
                                before=before, after=after, reason=reason, actor=request.user)
    audit.record(f"records.{action}", actor=request.user, tenant=obj.tenant, target=obj, request=request, module=module, reason=reason, fields=sorted(set(before) | set(after)))


class RecordsView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "records.view"

    def get(self, request):
        module = request.query_params.get("module", "branches")
        get_object = REGISTRY.get(module)
        if get_object is None:
            raise serializers.ValidationError({"module": "Unknown record type."})
        qs = rows(module).select_related("tenant")
        if request.query_params.get("tenant"):
            qs = qs.filter(tenant_id=request.query_params["tenant"])
        q = request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(**{f"{get_object[3]}__icontains": q})
        flag, off, on = get_object[2]
        if request.query_params.get("state") == "removed":
            qs = qs.filter(**{flag: off})
        elif request.query_params.get("state") != "all":
            qs = qs.filter(**{flag: on})
        return Response([out(module, o) for o in qs.order_by("tenant__name", get_object[3])[:200]])


class RecordEditView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"PATCH": "records.edit", "GET": "records.view"}

    def get(self, request, module, pk):
        obj = get(module, pk)
        return Response({**out(module, obj), "history": [{"action": c.action, "reason": c.reason, "by": c.actor.full_name if c.actor_id else "", "at": c.created_at, "before": c.before, "after": c.after} for c in RecordChange.objects.filter(module=module, record_id=pk)[:50]]})

    @transaction.atomic
    def patch(self, request, module, pk):
        obj = get(module, pk)
        reason = need_reason(request.data)
        allowed = REGISTRY[module][1]
        changes = {k: v for k, v in request.data.items() if k in allowed}
        if not changes:
            raise serializers.ValidationError("Nothing to change.")
        if "phone" in changes:
            changes["phone"] = normalize_phone(str(changes["phone"]))
        if "payment_terms_days" in changes:
            try:
                changes["payment_terms_days"] = int(changes["payment_terms_days"])
            except (TypeError, ValueError):
                raise serializers.ValidationError({"payment_terms_days": "Enter a whole number."})
        if any(k in ("name", "full_name") and not str(v).strip() for k, v in changes.items()):
            raise serializers.ValidationError({"name": "A name is required."})
        before = {k: str(getattr(obj, k)) for k in changes}
        for k, v in changes.items():
            setattr(obj, k, v)
        obj.save()
        log(module, obj, "edit", before, {k: str(v) for k, v in changes.items()}, reason, request)
        return Response(out(module, obj))


class RecordStateView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"POST": "records.delete"}
    removing = True

    @transaction.atomic
    def post(self, request, module, pk):
        obj = get(module, pk)
        reason = need_reason(request.data)
        flag, off, on = REGISTRY[module][2]
        if is_off(module, obj) == self.removing:
            raise serializers.ValidationError({"detail": "This record is already " + ("removed." if self.removing else "active.")})
        if self.removing and module == "branches" and Branch.all_objects.filter(tenant_id=obj.tenant_id, status="active").count() <= 1:
            raise serializers.ValidationError({"detail": "A pharmacy must keep at least one active branch."})
        if self.removing and module == "staff" and obj.is_platform_admin:
            raise serializers.ValidationError({"detail": "Platform staff are managed under Platform staff."})
        before = {flag: str(getattr(obj, flag))}
        setattr(obj, flag, off if self.removing else on)
        if module == "staff" and self.removing:
            obj.credential_version += 1  # their sessions end
        obj.save()
        log(module, obj, "delete" if self.removing else "restore", before, {flag: str(getattr(obj, flag))}, reason, request)
        return Response(out(module, obj))


class RecordRestoreView(RecordStateView):
    platform_permissions = {"POST": "records.restore"}
    removing = False


class RemovedRecordsView(APIView):
    """Deletion management: what was removed or restored, where, by whom and why, and whether it can still be restored."""
    permission_classes = [IsPlatformAdmin]
    platform_permission = "records.view"

    def get(self, request):
        out_rows = []
        for c in RecordChange.objects.exclude(action="edit").select_related("tenant", "actor")[:200]:
            obj = rows(c.module).filter(pk=c.record_id).first() if c.module in REGISTRY else None
            out_rows.append({"module": c.module, "record_id": c.record_id, "label": c.label, "tenant": c.tenant.name, "action": c.action, "reason": c.reason,
                             "by": c.actor.full_name if c.actor_id else "", "at": c.created_at, "type": "switched off (data kept)",
                             "can_restore": bool(obj and c.action == "delete" and is_off(c.module, obj))})
        return Response(out_rows)
