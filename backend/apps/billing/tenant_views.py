"""A pharmacy's own subscription and invoices, with online payment. Scoped to the caller's pharmacy: no tenant id is ever accepted."""
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasTenantPermission
from apps.core.views import TenantContextMixin
from apps.payments import monime

from . import services
from .models import Invoice, Subscription


def invoice_out(i: Invoice):
    return {"id": i.pk, "number": i.number, "plan": i.plan.name if i.plan_id else None, "amount": i.amount, "currency": i.currency, "status": i.status,
            "due_date": i.due_date, "paid_at": i.paid_at, "payment_method": i.payment_method, "payment_reference": i.payment_reference,
            "created_at": i.created_at, "payable_online": i.status == "issued" and monime.platform_config().ready and i.currency in monime.CURRENCIES,
            "checkout_open": bool(i.checkout_url) and i.status == "issued"}


class Base(TenantContextMixin, APIView):
    permission_classes = [HasTenantPermission]
    required_permission = "settings.manage"

    def mine(self):
        return Invoice.objects.filter(pharmacy=self.request.user.tenant).select_related("plan")


class SubscriptionView(Base):
    def get(self, request):
        sub = Subscription.objects.select_related("plan").filter(pharmacy=request.user.tenant).first()
        from . import entitlements
        pharmacy = request.user.tenant
        return Response({"usage": {**entitlements.usage(pharmacy), "max_branches": sub.plan.max_branches if sub else None, "max_users": sub.plan.max_users if sub else None},
                         "subscription": None if not sub else {"plan": sub.plan.name, "plan_id": sub.plan_id, "trial_ends_at": sub.trial_ends_at,
                                                             "scheduled_plan": sub.scheduled_plan.name if sub.scheduled_plan_id else None, "locked": sub.locked,
                                                             "price": sub.agreed_price if sub.agreed_price is not None else sub.plan.price, "currency": sub.agreed_currency or sub.plan.currency,
                                                             "interval": sub.plan.interval, "status": sub.status, "current_period_end": sub.current_period_end,
                                                             "features": sub.plan.features, "modules": sub.plan.modules},
                         "invoices": [invoice_out(i) for i in self.mine()[:100]]})


class PayInvoiceView(Base):
    def post(self, request, pk):
        inv = get_object_or_404(self.mine(), pk=pk)
        inv = services.start_invoice_checkout(inv.pk, actor=request.user, request=request)
        if inv.status == "paid":
            return Response({"paid": True, "redirect_url": None})
        return Response({"paid": False, "redirect_url": inv.checkout_url})


class RefreshInvoiceView(Base):
    def post(self, request, pk):
        inv = get_object_or_404(self.mine(), pk=pk)
        if inv.status == "issued" and inv.provider_session_id:
            try:
                with monime.platform_credentials():
                    services.apply_invoice_session(inv.pk, monime.retrieve_checkout_session(inv.provider_session_id))
            except monime.ProviderError:
                pass
        return Response(invoice_out(self.mine().get(pk=pk)))


class PlansView(Base):
    """Plans the pharmacy could move to, with whether its current usage fits each."""
    def get(self, request):
        from . import lifecycle
        from .models import Plan
        t = request.user.tenant
        sub = Subscription.objects.filter(pharmacy=t).first()
        return Response([{"id": p.pk, "name": p.name, "description": p.description, "price": p.price, "currency": p.currency, "interval": p.interval,
                          "max_branches": p.max_branches, "max_users": p.max_users, "features": p.features, "modules": p.modules, "current": bool(sub and sub.plan_id == p.pk),
                          "blockers": lifecycle._fits(t, p)} for p in Plan.objects.filter(is_active=True, archived_at__isnull=True).order_by("price")])


class ChangePlanView(Base):
    def post(self, request):
        from . import lifecycle
        from .models import Plan
        sub = get_object_or_404(Subscription, pharmacy=request.user.tenant)
        return Response(lifecycle.change_plan(sub, get_object_or_404(Plan, pk=request.data.get("plan")), actor=request.user, request=request))
