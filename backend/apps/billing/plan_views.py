from datetime import date

from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformAdmin

from . import plan_services as ps
from .models import Invoice, Plan, PlanPriceHistory, Subscription

EDITABLE = ["name", "code", "description", "interval", "max_branches", "max_users", "trial_days", "modules", "features", "annual_price"]


class PlanSerializer(serializers.ModelSerializer):
    status = serializers.CharField(read_only=True)
    subscribers = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Plan
        fields = ["id", "code", "name", "description", "price", "annual_price", "currency", "interval", "max_branches", "max_users", "trial_days", "modules",
                  "modules", "features", "is_active", "status", "subscribers", "created_at", "updated_at"]
        read_only_fields = ["id", "is_active", "status", "subscribers", "created_at", "updated_at"]
        extra_kwargs = {"max_branches": {"min_value": 1}, "max_users": {"min_value": 1}, "trial_days": {"max_value": 90}}

    def validate_price(self, v):
        return ps.money(v)

    def validate_annual_price(self, v):
        return None if v is None else ps.money(v, "annual_price")

    def validate_code(self, v):
        qs = Plan.objects.filter(code__iexact=v)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("This plan code is already in use.")
        return v

    def validate_modules(self, v):
        from .entitlements import MODULES
        if not isinstance(v, list) or set(v) - set(MODULES):
            raise serializers.ValidationError("Choose from the listed modules.")
        return v

    def validate_features(self, v):
        if not isinstance(v, list) or not all(isinstance(x, str) and 0 < len(x) <= 80 for x in v):
            raise serializers.ValidationError("Features must be a list of short text items.")
        return v


def with_counts(qs):
    return qs.annotate(subscribers=Count("subscriptions", filter=Q(subscriptions__status__in=["trial", "active", "past_due"])))


class PlanListCreateView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"GET": "plans.view", "POST": "plans.manage"}

    def get(self, request):
        ps.apply_due_price_changes()
        return Response(PlanSerializer(with_counts(Plan.objects.all()).order_by("archived_at", "price"), many=True).data)

    def post(self, request):
        s = PlanSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        return Response(PlanSerializer(ps.create_plan(dict(s.validated_data), actor=request.user, request=request)).data, status=201)


class PlanDetailView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"GET": "plans.view", "PATCH": "plans.manage", "DELETE": "plans.delete"}

    def get(self, request, pk):
        plan = get_object_or_404(with_counts(Plan.objects.all()), pk=pk)
        h = PlanPriceHistory.objects.filter(plan=plan).select_related("changed_by")
        paid = Invoice.objects.filter(plan=plan, status__in=["paid", "refunded"])
        by_status = {r["status"]: r["n"] for r in Subscription.objects.filter(plan=plan).values("status").annotate(n=Count("id"))}
        return Response({**PlanSerializer(plan).data, "impact": ps.impact(plan), "subscriptions_by_status": by_status,
                         "revenue": paid.aggregate(t=Sum("amount"))["t"] or 0,
                         "price_history": [{"previous_price": x.previous_price, "new_price": x.new_price, "previous_currency": x.previous_currency,
                                            "new_currency": x.new_currency, "interval": x.interval, "effective_date": x.effective_date, "applied": x.applied,
                                            "reason": x.reason, "changed_by": x.changed_by.full_name if x.changed_by_id else "", "created_at": x.created_at,
                                            "affected_subscribers": x.affected_subscribers} for x in h]})

    def patch(self, request, pk):
        plan = get_object_or_404(Plan, pk=pk)
        if {"price", "currency"} & set(request.data):
            raise serializers.ValidationError({"price": "Change prices from the Change price action so the change is recorded."})
        s = PlanSerializer(plan, data={k: v for k, v in request.data.items() if k in EDITABLE}, partial=True)
        s.is_valid(raise_exception=True)
        return Response(PlanSerializer(ps.update_plan(plan, dict(s.validated_data), actor=request.user, request=request)).data)

    def delete(self, request, pk):
        plan = get_object_or_404(Plan, pk=pk)
        ps.delete_plan(plan, actor=request.user, request=request)
        return Response(status=204)


class PlanPriceView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "plans.price"

    def post(self, request, pk):
        plan, d = get_object_or_404(Plan, pk=pk), request.data
        eff = d.get("effective_date")
        try:
            eff = date.fromisoformat(eff) if eff else None
        except (TypeError, ValueError):
            raise serializers.ValidationError({"effective_date": "Enter a valid date."})
        h = ps.change_price(plan, price=d.get("price"), currency=d.get("currency") or None, effective_date=eff, reason=d.get("reason", ""),
                            confirm_existing=bool(d.get("confirm_existing")), actor=request.user, request=request)
        return Response({"applied": h.applied, "effective_date": h.effective_date, "affected_subscribers": h.affected_subscribers}, status=201)


class PlanStateView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "plans.manage"

    def post(self, request, pk):
        plan = ps.set_state(get_object_or_404(Plan, pk=pk), str(request.data.get("action", "")), actor=request.user, request=request)
        return Response(PlanSerializer(plan).data)


class PlanSubscribersView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "plans.view"

    def get(self, request, pk):
        plan = get_object_or_404(Plan, pk=pk)
        return Response([{"pharmacy": s.pharmacy.name, "status": s.status, "agreed_price": s.agreed_price if s.agreed_price is not None else plan.price,
                          "currency": s.agreed_currency or plan.currency, "current_period_end": s.current_period_end}
                         for s in Subscription.objects.filter(plan=plan).select_related("pharmacy").order_by("pharmacy__name")])


class PlanMigrateView(APIView):
    """Without confirm=true this only previews; with it, moves the tenants that fit and reports those that do not."""
    permission_classes = [IsPlatformAdmin]
    platform_permission = "plans.migrate"

    def post(self, request, pk):
        old, new = get_object_or_404(Plan, pk=pk), get_object_or_404(Plan, pk=request.data.get("target"))
        if not request.data.get("confirm"):
            return Response(ps.migration_preview(old, new))
        return Response(ps.migrate(old, new, reason=str(request.data.get("reason", "")), keep_pricing=bool(request.data.get("keep_pricing")),
                                   actor=request.user, request=request))
