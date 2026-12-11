from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasTenantPermission, IsPlatformAdmin
from apps.core.views import TenantContextMixin

from . import withdrawals
from .models import Withdrawal


def out(w: Withdrawal) -> dict:
    return {"id": w.pk, "reference": w.reference, "amount": w.amount, "currency": w.currency, "fee": w.fee, "status": w.status, "detail": w.detail,
            "destination": {"phone_number": w.destination.get("phoneNumber", "")}, "created_at": w.created_at}


class Base:
    def owner_args(self, request):
        raise NotImplementedError

    def get(self, request):
        owner, tenant = self.owner_args(request)
        rows = Withdrawal.objects.filter(owner=owner, tenant=tenant)[:200]
        return Response({"balance": withdrawals.balance(owner, tenant), "withdrawals": [out(w) for w in rows]})

    def post(self, request):
        owner, tenant = self.owner_args(request)
        d = request.data
        w = withdrawals.request_withdrawal(owner=owner, tenant=tenant, amount=d.get("amount"), currency=str(d.get("currency", "")), destination=d,
                                           idempotency_key=str(d.get("idempotency_key", "")), actor=request.user, request=request)
        return Response(out(withdrawals.submit(w.pk)), status=201)


class PlatformWithdrawalsView(Base, APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permissions = {"GET": "finance.view", "POST": "finance.withdraw"}

    def owner_args(self, request):
        return "platform", None


class TenantWithdrawalsView(Base, TenantContextMixin, APIView):
    permission_classes = [HasTenantPermission]
    required_permissions = {"GET": "accounting.view", "POST": "accounting.manage"}

    def owner_args(self, request):
        return "tenant", request.user.tenant  # never taken from the request
