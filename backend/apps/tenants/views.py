from rest_framework import serializers, status

from apps.core.phone import PhoneField
from rest_framework.generics import ListCreateAPIView, RetrieveUpdateAPIView
from rest_framework.response import Response
from rest_framework.views import APIView
from django.shortcuts import get_object_or_404

from django.db import transaction

from apps.accounts.permissions import IsPlatformAdmin
from apps.audit import services as audit_service

from . import services
from .models import RESERVED_SLUGS, Pharmacy

READ_FIELDS = ["id", "name", "slug", "custom_domain", "logo", "description", "registration_number", "license_number",
               "license_expiry", "address", "country", "region", "city", "primary_color", "secondary_color",
               "contact_email", "contact_phone", "website_config", "status", "status_reason", "created_at"]


class PharmacySerializer(serializers.ModelSerializer):
    class Meta:
        model = Pharmacy
        fields = READ_FIELDS
        read_only_fields = ["id", "status", "status_reason", "created_at"]  # status only via suspend/activate

    def validate_slug(self, value):
        if value in RESERVED_SLUGS:
            raise serializers.ValidationError("This address is reserved.")
        return value


class PharmacyRegistrationSerializer(PharmacySerializer):
    admin_full_name = serializers.CharField(max_length=200)
    admin_email = serializers.EmailField()
    admin_phone = PhoneField(required=False, allow_blank=True)
    use_invitation = serializers.BooleanField(default=False)
    plan = serializers.PrimaryKeyRelatedField(queryset=__import__("apps.billing.models", fromlist=["Plan"]).Plan.objects.filter(is_active=True, archived_at__isnull=True), required=False, allow_null=True)

    class Meta(PharmacySerializer.Meta):
        fields = READ_FIELDS + ["admin_full_name", "admin_email", "admin_phone", "use_invitation", "plan"]


class PharmacyListCreateView(ListCreateAPIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"GET": "companies.view", "POST": "companies.edit"}
    queryset = Pharmacy.objects.all()

    def get_queryset(self):  # deleted companies live in their own list
        qs = super().get_queryset()
        return qs if self.request.query_params.get("status") == "deleted" else qs.exclude(status="deleted")
    filterset_fields = ["status", "country"]
    search_fields = ["name", "slug", "city"]
    ordering_fields = ["name", "created_at"]

    def get_serializer_class(self):
        return PharmacyRegistrationSerializer if self.request.method == "POST" else PharmacySerializer

    def create(self, request, *args, **kwargs):
        s = PharmacyRegistrationSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        data = dict(s.validated_data)
        extra = {k: data.pop(k, "" if k == "admin_phone" else None) for k in
                 ["admin_full_name", "admin_email", "admin_phone", "use_invitation", "plan"]}
        pharmacy = services.register_pharmacy(actor=request.user, request=request, **extra, **data)
        return Response(PharmacySerializer(pharmacy).data, status=status.HTTP_201_CREATED)


class AdministratorEdit(serializers.Serializer):
    admin_full_name = serializers.CharField(max_length=200, required=False)
    admin_email = serializers.EmailField(required=False)
    admin_phone = PhoneField(required=False, allow_blank=True)
    use_invitation = serializers.BooleanField(required=False, default=False)


class PharmacyDetailView(RetrieveUpdateAPIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"GET": "companies.view", "PATCH": "companies.edit"}
    queryset = Pharmacy.objects.all()
    serializer_class = PharmacySerializer
    http_method_names = ["get", "patch", "head", "options"]

    @transaction.atomic
    def perform_update(self, serializer):
        admin = AdministratorEdit(data=self.request.data)
        admin.is_valid(raise_exception=True)
        sent = {k: v for k, v in admin.validated_data.items() if k in self.request.data}
        pharmacy = serializer.save()
        audit_service.record("platform.pharmacy_updated", actor=self.request.user, tenant=pharmacy, target=pharmacy, request=self.request,
                             fields=sorted(serializer.validated_data))
        if sent:
            services.update_administrator(pharmacy, actor=self.request.user, request=self.request, **sent)


class PharmacyStatusView(APIView):
    permission_classes = [IsPlatformAdmin]
    target_status = None

    def post(self, request, pk):
        pharmacy = get_object_or_404(Pharmacy, pk=pk)
        pharmacy = services.set_status(pharmacy, self.target_status, actor=request.user,
                                       reason=str(request.data.get("reason", ""))[:255], request=request)
        return Response(PharmacySerializer(pharmacy).data)


class SuspendView(PharmacyStatusView):
    platform_permission = "companies.suspend"
    target_status = Pharmacy.Status.SUSPENDED


class ActivateView(PharmacyStatusView):
    platform_permission = "companies.activate"
    target_status = Pharmacy.Status.ACTIVE


class PurgeView(APIView):
    """Permanent deletion: super administrators only, after the waiting period, with the company's address name typed to confirm."""
    permission_classes = [IsPlatformAdmin]
    platform_permission = "records.permanent_delete"

    def post(self, request, pk):
        from . import purge
        p = get_object_or_404(Pharmacy, pk=pk)
        return Response(purge.purge(p, actor=request.user, reason=str(request.data.get("reason", "")), confirm=str(request.data.get("confirm", "")), request=request))


# ---------------- platform dashboard ----------------
from django.db.models import Count  # noqa: E402
from django.db.models.functions import TruncMonth  # noqa: E402
from datetime import timedelta  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.accounts.models import User  # noqa: E402
from apps.audit.models import AuditLog  # noqa: E402
from apps.billing.models import Invoice  # noqa: E402
from apps.core.tenant_context import unscoped  # noqa: E402
from apps.notifications.models import EmailLog  # noqa: E402

from .models import Branch  # noqa: E402


class PlatformDashboardView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "analytics.view"

    def get(self, request):
        from django.db import connection
        from django.db.models import Sum
        by_status = dict(Pharmacy.objects.values_list("status").annotate(n=Count("id")))
        with unscoped():
            branches = Branch.objects.count()
        tenant_users = User.objects.filter(tenant__isnull=False)
        trend = (Pharmacy.objects.filter(created_at__gte=timezone.now() - timedelta(days=366))
                 .annotate(m=TruncMonth("created_at")).values("m").annotate(n=Count("id")).order_by("m"))
        paid = Invoice.objects.filter(status__in=["paid", "refunded"]).aggregate(t=Sum("amount"), r=Sum("refunded_amount"))
        try:
            connection.ensure_connection()
            db_ok = True
        except Exception:
            db_ok = False
        recent = AuditLog.objects.select_related("actor", "tenant")[:10]
        return Response({
            "pharmacies": {"total": sum(by_status.values()), "active": by_status.get("active", 0),
                           "suspended": by_status.get("suspended", 0), "deactivated": by_status.get("deactivated", 0)},
            "branches": branches,
            "users": tenant_users.exclude(role__code="customer").count(),
            "customers": tenant_users.filter(role__code="customer").count(),
            "subscription_revenue": {"collected": paid["t"] or 0, "refunded": paid["r"] or 0,
                                     "outstanding": Invoice.objects.filter(status="issued").aggregate(t=Sum("amount"))["t"] or 0},
            "registration_trend": [{"month": r["m"].strftime("%Y-%m"), "count": r["n"]} for r in trend],
            "usage": {"emails_sent_30d": EmailLog.objects.filter(status="sent", created_at__gte=timezone.now() - timedelta(days=30)).count(),
                      "emails_failed_30d": EmailLog.objects.filter(status="failed", created_at__gte=timezone.now() - timedelta(days=30)).count()},
            "system_health": {"database": "ok" if db_ok else "error"},
            "recent_activity": [{"id": a.id, "action": a.action, "actor": a.actor.email if a.actor else None,
                                 "tenant": a.tenant.name if a.tenant else None, "at": a.created_at} for a in recent],
        })


class PharmacyDetailExtrasView(APIView):
    """Admins, branches and subscription for one pharmacy (platform view)."""
    permission_classes = [IsPlatformAdmin]
    platform_permission = "companies.view"

    def get(self, request, pk):
        pharmacy = get_object_or_404(Pharmacy, pk=pk)
        with unscoped():
            branches = list(Branch.objects.filter(tenant=pharmacy).values("id", "name", "code", "status"))
        admins = list(User.objects.filter(User.holding("pharmacy_admin"), tenant=pharmacy)
                      .values("id", "email", "full_name", "phone", "is_active", "must_change_password"))
        sub = getattr(pharmacy, "subscription", None) if hasattr(pharmacy, "subscription") else None
        return Response({
            "branches": branches, "administrators": admins,
            "user_count": User.objects.filter(tenant=pharmacy).count(),
            "subscription": {"plan": sub.plan.name, "status": sub.status, "current_period_end": sub.current_period_end} if sub else None,
        })


class DeleteView(PharmacyStatusView):
    platform_permission = "companies.delete"
    target_status = Pharmacy.Status.DELETED


class RestoreView(PharmacyStatusView):
    platform_permission = "companies.restore"
    """Only a deleted company can be restored; it returns active (an unpaid subscription still keeps it locked)."""
    target_status = Pharmacy.Status.ACTIVE

    def post(self, request, pk):
        if get_object_or_404(Pharmacy, pk=pk).status != Pharmacy.Status.DELETED:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"detail": "Only a deleted pharmacy can be restored."})
        return super().post(request, pk)


class StatusHistoryView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "companies.view"

    def get(self, request, pk):
        p = get_object_or_404(Pharmacy, pk=pk)
        return Response([{"from": h.from_status, "to": h.to_status, "reason": h.reason, "by": h.actor.full_name if h.actor_id else "", "at": h.created_at}
                         for h in p.status_history.select_related("actor")])
