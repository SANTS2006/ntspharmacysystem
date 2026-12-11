"""Balances and withdrawals for the two separate money pools. Funds are reserved inside one locked transaction, so two requests can never
spend the same money, and a repeated request (same idempotency key) returns the first result instead of paying twice."""
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from apps.audit import services as audit

from . import monime
from .models import OrderRefund, PaymentAttempt, Withdrawal

W = Withdrawal.Status
HOLD = (W.PENDING, W.PROCESSING, W.COMPLETED)  # these reduce the balance; failed and cancelled give the money back
PHONE = re.compile(r"^\+\d{8,15}$")


def balance(owner: str, tenant=None) -> dict:
    """{currency: {received, withdrawn, reserved, available}}. Platform = paid subscription invoices; tenant = confirmed shop payments less refunds."""
    from apps.billing.models import Invoice
    out = {c: {"received": Decimal("0"), "withdrawn": Decimal("0"), "reserved": Decimal("0")} for c in monime.CURRENCIES}
    if owner == "platform":
        rows = Invoice.objects.filter(status__in=["paid", "refunded"]).values("currency").annotate(t=Sum("amount"), r=Sum("refunded_amount"))
        for r in rows:
            if r["currency"] in out:
                out[r["currency"]]["received"] += (r["t"] or 0) - (r["r"] or 0)
        mine = Withdrawal.objects.filter(owner="platform")
    else:
        for r in PaymentAttempt.all_objects.filter(tenant=tenant, status="completed").values("currency").annotate(t=Sum("amount")):
            if r["currency"] in out:
                out[r["currency"]]["received"] += r["t"] or 0
        refunds = OrderRefund.all_objects.filter(tenant=tenant).aggregate(t=Sum("amount"))["t"] or 0
        out["SLE"]["received"] -= refunds  # refunds are recorded without a currency; the shop takes online payments in SLE
        mine = Withdrawal.objects.filter(owner="tenant", tenant=tenant)
    for r in mine.filter(status__in=HOLD).values("currency", "status").annotate(t=Sum("amount"), f=Sum("fee")):
        if r["currency"] in out:
            key = "withdrawn" if r["status"] == W.COMPLETED else "reserved"
            out[r["currency"]][key] += (r["t"] or 0) + (r["f"] or 0)
    for v in out.values():
        v["available"] = v["received"] - v["withdrawn"] - v["reserved"]
    return out


def _lock(owner, tenant):
    from apps.accounts.models import User
    from apps.tenants.models import Pharmacy
    if owner == "tenant":
        Pharmacy.objects.select_for_update().get(pk=tenant.pk)
    else:  # one fixed row stands in for "the platform" so concurrent platform withdrawals queue up
        User.objects.select_for_update().filter(is_platform_admin=True).order_by("pk").first()


def clean_destination(d: dict) -> dict:
    """Only the documented wallet destination is accepted until the other shapes are confirmed with Monime."""
    phone = str((d or {}).get("phone_number", "")).replace(" ", "")
    if not PHONE.match(phone):
        raise ValidationError({"phone_number": "Enter the mobile money number with its country code, like +23276123456."})
    return {"type": "wallet", "providerId": "dw001", "phoneNumber": phone}


@transaction.atomic
def request_withdrawal(*, owner: str, tenant, amount, currency: str, destination: dict, idempotency_key: str, actor, request=None) -> Withdrawal:
    key = (idempotency_key or "").strip()[:80]
    if not key:
        raise ValidationError({"idempotency_key": "A request key is required so a repeat cannot pay twice."})
    if owner == "platform":
        tenant = None
    _lock(owner, tenant)
    existing = Withdrawal.objects.filter(owner=owner, tenant=tenant, idempotency_key=key).first()
    if existing:
        return existing
    if currency not in monime.CURRENCIES:
        raise ValidationError({"currency": f"Choose one of: {', '.join(monime.CURRENCIES)}."})
    try:
        amount = Decimal(str(amount)).quantize(Decimal("0.01"))
    except Exception:
        raise ValidationError({"amount": "Enter a valid amount."})
    if amount <= 0:
        raise ValidationError({"amount": "The amount must be more than zero."})
    dest = clean_destination(destination)
    available = balance(owner, tenant)[currency]["available"]
    if amount > available:
        raise ValidationError({"amount": f"Only {currency} {available} is available."})
    w = Withdrawal.objects.create(owner=owner, tenant=tenant, reference=f"WD-{uuid.uuid4().hex[:16].upper()}", idempotency_key=key, amount=amount,
                                  currency=currency, destination=dest, created_by=actor)
    audit.record("withdrawal.requested", actor=actor, tenant=tenant, target=w, request=request, owner=owner, amount=str(amount), currency=currency)
    return w


def submit(w_id: int) -> Withdrawal:
    """Hand a pending withdrawal to Monime. Never marks anything paid by itself: only the provider's own status can complete it."""
    with transaction.atomic():
        w = Withdrawal.objects.select_for_update().get(pk=w_id)
        if w.status != W.PENDING or w.provider_payout_id:
            return w
        if w.owner == "tenant":  # tenant funds need that pharmacy's own Monime Space, which is not configurable yet
            w.detail = "Waiting for this pharmacy's own payment account to be connected."
            w.save(update_fields=["detail", "updated_at"])
            return w
        if not getattr(settings, "MONIME_PAYOUTS_ENABLED", False):
            w.detail = "Payouts are not switched on yet. The money stays reserved."
            w.save(update_fields=["detail", "updated_at"])
            return w
        try:
            with monime.platform_credentials():
                res = monime.create_payout(key=monime.idempotency_key("wd", w.reference), amount_minor=monime.to_minor(w.amount), currency=w.currency,
                                           destination=w.destination, reference=w.reference)
        except monime.ProviderError as e:
            w.status, w.detail = W.FAILED, str(e.detail)[:300]
        else:
            w.provider_payout_id, w.status = str(res.get("id", ""))[:100], W.PROCESSING
        w.save()
        return w


def apply_payout(w_id: int, payout: dict) -> Withdrawal:
    with transaction.atomic():
        w = Withdrawal.objects.select_for_update().get(pk=w_id)
        if w.status in (W.COMPLETED, W.FAILED, W.CANCELLED):
            return w
        status = str(payout.get("status", "")).lower()
        if status == "completed":
            w.status = W.COMPLETED
        elif status == "failed":
            w.status, w.detail = W.FAILED, str((payout.get("failureDetail") or {}).get("code", "failed"))[:300]
        w.save()
        if w.status in (W.COMPLETED, W.FAILED):
            audit.record(f"withdrawal.{w.status}", actor=None, tenant=w.tenant, target=w, owner=w.owner, amount=str(w.amount))
            from apps.notifications import inapp
            ok = w.status == W.COMPLETED
            title, body = (f"Withdrawal {w.reference} completed", f"{w.currency} {w.amount} was sent.") if ok else (f"Withdrawal {w.reference} failed", f"{w.detail or 'The provider could not complete it'}. The money is available again.")
            if w.owner == "tenant":
                inapp.push_staff(w.tenant_id, "accounting.manage", None, kind="billing", level="success" if ok else "error", title=title, body=body, link="/funds")
            else:
                inapp.push(inapp.platform_admins(), kind="billing", level="success" if ok else "error", title=title, body=body, link="/billing")
        return w


def reconcile() -> int:
    n = 0
    for w in Withdrawal.objects.filter(status=W.PROCESSING).exclude(provider_payout_id=""):
        try:
            with monime.platform_credentials():
                payout = monime.retrieve_payout(w.provider_payout_id)
            apply_payout(w.pk, payout)
            n += 1
        except monime.ProviderError:
            continue
    return n
