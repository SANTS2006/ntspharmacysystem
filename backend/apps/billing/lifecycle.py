"""Trials, renewals, overdue handling and reactivation. Every function is safe to run again and again (scheduled jobs retry)."""
import calendar
from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit import services as audit
from apps.notifications import inapp

from .models import Invoice, Plan, Subscription

S = Subscription.Status
REMINDER_DAYS = 7
# who may move a subscription from one status to the next (anything else is refused)
TRANSITIONS = {
    S.TRIAL: {S.ACTIVE, S.EXPIRED, S.CANCELLED, S.SUSPENDED}, S.ACTIVE: {S.PAST_DUE, S.CANCELLED, S.SUSPENDED},
    S.PAST_DUE: {S.ACTIVE, S.SUSPENDED, S.CANCELLED}, S.EXPIRED: {S.ACTIVE, S.CANCELLED}, S.SUSPENDED: {S.ACTIVE, S.CANCELLED}, S.CANCELLED: {S.ACTIVE},
}


def add_period(start: date, interval: str) -> date:
    if interval == "yearly":
        try:
            return start.replace(year=start.year + 1)
        except ValueError:  # 29 Feb
            return start.replace(year=start.year + 1, day=28)
    month = start.month % 12 + 1
    year = start.year + (start.month == 12)
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def move(sub: Subscription, status: str, *, actor=None, reason="", request=None) -> bool:
    if sub.status == status:
        return False
    if status not in TRANSITIONS.get(sub.status, set()):
        raise ValidationError({"detail": f"A subscription cannot go from {sub.status} to {status}."})
    previous, sub.status = sub.status, status
    sub.save(update_fields=["status", "updated_at"])
    audit.record("subscription.status_changed", actor=actor, tenant=sub.pharmacy, target=sub, request=request, previous=previous, new=status, reason=reason)
    return True


def trial_eligible(pharmacy) -> bool:
    """One trial per business: a repeat registration number, contact email or administrator email does not earn another."""
    from apps.accounts.models import User
    from apps.tenants.models import Pharmacy
    used = Subscription.objects.filter(trial_started_at__isnull=False).exclude(pharmacy=pharmacy)
    same = Pharmacy.objects.filter(pk__in=used.values("pharmacy_id")).exclude(pk=pharmacy.pk)
    if pharmacy.registration_number and same.filter(registration_number__iexact=pharmacy.registration_number).exists():
        return False
    emails = {e.lower() for e in User.objects.filter(tenant=pharmacy, role__code="pharmacy_admin").values_list("email", flat=True) if e}
    if pharmacy.contact_email:
        emails.add(pharmacy.contact_email.lower())
    if emails and (same.filter(contact_email__in=emails).exists() or User.objects.filter(tenant__in=same, role__code="pharmacy_admin", email__in=emails).exists()):
        return False
    return True


@transaction.atomic
def start_subscription(pharmacy, plan: Plan, *, actor=None, request=None) -> Subscription:
    """Called at registration: a trial of plan.trial_days if the business is eligible, otherwise awaiting first payment."""
    if not plan.is_active or plan.archived_at:
        raise ValidationError({"plan": "This plan is not available."})
    existing = Subscription.objects.filter(pharmacy=pharmacy).first()
    if existing:
        return existing
    now, trial = timezone.now(), plan.trial_days > 0 and trial_eligible(pharmacy)
    sub = Subscription.objects.create(pharmacy=pharmacy, plan=plan, status=S.TRIAL if trial else S.EXPIRED, agreed_price=plan.price, agreed_currency=plan.currency,
                                      trial_started_at=now if trial else None, trial_ends_at=now + timedelta(days=plan.trial_days) if trial else None)
    audit.record("subscription.started", actor=actor, tenant=pharmacy, target=sub, request=request, plan=plan.code, trial=trial)
    if trial:
        inapp.push_staff(pharmacy.pk, "settings.manage", None, kind="billing", level="success", title=f"Your {plan.trial_days}-day free trial has started",
                         body=f"The {plan.name} plan is free until {sub.trial_ends_at:%d %b %Y}.", link="/subscription")
    else:
        issue_period_invoice(sub, kind="initial")
    return sub


def issue_period_invoice(sub: Subscription, *, kind="renewal", start: date | None = None) -> Invoice | None:
    """One invoice per billing period; running twice returns nothing the second time."""
    from . import services
    start = start or sub.current_period_end or timezone.now().date()
    plan = sub.scheduled_plan or sub.plan  # a downgrade starts with the next invoice
    if sub.scheduled_plan:
        amount, currency = plan.price, plan.currency
    else:
        amount = sub.agreed_price if sub.agreed_price is not None else plan.price
        currency = sub.agreed_currency or plan.currency
    if amount <= 0:
        return None
    try:
        with transaction.atomic():
            inv = Invoice.objects.create(number=services._next_number(), pharmacy=sub.pharmacy, plan=plan, amount=amount, currency=currency, kind=kind,
                                         period_start=start, period_end=add_period(start, plan.interval), due_date=max(start, timezone.now().date()))
    except IntegrityError:
        return None
    audit.record("billing.invoice_issued", actor=None, tenant=sub.pharmacy, target=inv, amount=str(amount), kind=kind)
    inapp.push_staff(sub.pharmacy_id, "settings.manage", None, kind="billing", level="warning", title=f"Invoice {inv.number} is ready",
                     body=f"{inv.currency} {inv.amount} for {inv.period_start:%d %b %Y} to {inv.period_end:%d %b %Y}.", link="/subscription")
    return inv


def activate_after_payment(inv: Invoice) -> None:
    """A confirmed payment: open the period and let the pharmacy work again. Called only from billing.services.mark_paid."""
    sub = Subscription.objects.select_for_update().select_related("pharmacy", "plan").filter(pharmacy=inv.pharmacy).first()
    if sub is None:
        return
    today = timezone.now().date()
    if inv.kind == "renewal" and inv.period_end:
        end = inv.period_end  # paid early or on time: the period continues from where it ended
    elif inv.kind == "upgrade" and sub.current_period_end:
        end = sub.current_period_end
    else:
        end = add_period(today, sub.plan.interval)
    if end <= today:  # paid very late: a full period from today
        end = add_period(today, sub.plan.interval)
    was_locked = sub.locked
    sub.current_period_end = end
    if sub.scheduled_plan_id and inv.kind == "renewal":
        sub.plan, sub.scheduled_plan = sub.scheduled_plan, None
        sub.agreed_price, sub.agreed_currency = inv.amount, inv.currency
    elif inv.kind == "upgrade" and inv.plan_id:
        sub.plan, sub.scheduled_plan = inv.plan, None
        sub.agreed_price, sub.agreed_currency = inv.plan.price, inv.plan.currency
    sub.status = S.ACTIVE
    sub.save()
    if was_locked:
        audit.record("subscription.reactivated", actor=None, tenant=sub.pharmacy, target=sub, until=str(end))
        inapp.push_staff(sub.pharmacy_id, "settings.manage", None, kind="billing", level="success", title="Subscription active again",
                         body=f"Payment received. Your pharmacy is open until {end:%d %b %Y}.", link="/subscription")


def expire_trials(now=None) -> int:
    now = now or timezone.now()
    n = 0
    for pk in Subscription.objects.filter(status=S.TRIAL, trial_ends_at__lte=now).values_list("pk", flat=True):
        with transaction.atomic():
            sub = Subscription.objects.select_for_update().select_related("pharmacy", "plan").get(pk=pk)
            if sub.status != S.TRIAL:
                continue
            move(sub, S.EXPIRED, reason="trial ended")
            issue_period_invoice(sub, kind="initial", start=now.date())
            inapp.push_staff(sub.pharmacy_id, "settings.manage", None, kind="billing", level="error", title="Your free trial has ended",
                             body="Pay your first invoice to keep using the pharmacy. Your data is safe.", link="/subscription")
            n += 1
    return n


def issue_renewals(today=None) -> int:
    today, n = today or timezone.now().date(), 0
    for sub in Subscription.objects.filter(status=S.ACTIVE, current_period_end__lte=today + timedelta(days=REMINDER_DAYS)).select_related("pharmacy", "plan"):
        if issue_period_invoice(sub, kind="renewal"):
            n += 1
    return n


def mark_overdue(today=None) -> int:
    """Active subscriptions whose period ended with the renewal unpaid, and unpaid first invoices past due, become PAST_DUE."""
    today, n = today or timezone.now().date(), 0
    for pk in Subscription.objects.filter(status=S.ACTIVE, current_period_end__lt=today).values_list("pk", flat=True):
        with transaction.atomic():
            sub = Subscription.objects.select_for_update().select_related("pharmacy").get(pk=pk)
            if sub.status == S.ACTIVE and sub.current_period_end < today and move(sub, S.PAST_DUE, reason="renewal unpaid"):
                inapp.push_staff(sub.pharmacy_id, "settings.manage", None, kind="billing", level="error", title="Subscription payment overdue",
                                 body="Your pharmacy is paused until the open invoice is paid. Your data is safe.", link="/subscription")
                n += 1
    return n


def run_all() -> dict:
    return {"trials_expired": expire_trials(), "renewals_invoiced": issue_renewals(), "marked_overdue": mark_overdue(), "reminders": send_reminders()}


def _fits(tenant, plan: Plan) -> list[str]:
    from . import entitlements
    u, out = entitlements.usage(tenant), []
    if u["branches"] > plan.max_branches:
        out.append(f"You use {u['branches']} branches but {plan.name} allows {plan.max_branches}.")
    if u["users"] > plan.max_users:
        out.append(f"You have {u['users']} users but {plan.name} allows {plan.max_users}.")
    return out


@transaction.atomic
def change_plan(sub: Subscription, new: Plan, *, actor, request=None) -> dict:
    """Upgrade (pay the prorated difference now) or downgrade (starts at the next renewal). Nothing is ever deleted."""
    sub = Subscription.objects.select_for_update().select_related("pharmacy", "plan").get(pk=sub.pk)
    if not new.is_active or new.archived_at:
        raise ValidationError({"plan": "This plan is not available."})
    if new.pk == sub.plan_id:
        raise ValidationError({"plan": "You are already on this plan."})
    problems = _fits(sub.pharmacy, new)
    if problems:
        raise ValidationError({"detail": " ".join(problems) + " Reduce your usage first. Nothing is removed automatically."})
    today = timezone.now().date()
    if sub.status == S.ACTIVE:
        current = sub.agreed_price if sub.agreed_price is not None else sub.plan.price
        if new.price > current and new.currency == (sub.agreed_currency or sub.plan.currency) and sub.current_period_end:
            span = 365 if sub.plan.interval == "yearly" else 30
            left = max(0, min(span, (sub.current_period_end - today).days))
            amount = max((new.price - current) * left / span, 0).quantize(current.__class__("0.01"))
            if amount > 0:
                from . import services
                inv = Invoice.objects.create(number=services._next_number(), pharmacy=sub.pharmacy, plan=new, amount=amount, currency=new.currency,
                                             kind="upgrade", due_date=today)
                audit.record("subscription.upgrade_requested", actor=actor, tenant=sub.pharmacy, target=inv, request=request, to=new.code, amount=str(amount))
                return {"mode": "upgrade", "invoice": inv.pk, "amount": str(amount)}
        sub.scheduled_plan = new  # same or lower price: changes at the next renewal
        sub.save(update_fields=["scheduled_plan", "updated_at"])
        audit.record("subscription.downgrade_scheduled", actor=actor, tenant=sub.pharmacy, target=sub, request=request, to=new.code)
        return {"mode": "scheduled", "effective": str(sub.current_period_end)}
    # trial or unpaid: switch now, and replace any open invoice with one for the new plan
    sub.plan, sub.agreed_price, sub.agreed_currency, sub.scheduled_plan = new, new.price, new.currency, None
    sub.save()
    Invoice.objects.filter(pharmacy=sub.pharmacy, status="issued").update(status="void", notes="Replaced by a plan change")
    audit.record("subscription.plan_changed", actor=actor, tenant=sub.pharmacy, target=sub, request=request, to=new.code)
    if sub.status != S.TRIAL:
        issue_period_invoice(sub, kind="initial", start=today)
    return {"mode": "switched"}


def send_reminders(now=None) -> int:
    """Heads-up messages, each sent once: trial ending within 3 days, renewal due within 7 days."""
    now = now or timezone.now()
    n = 0
    for s in Subscription.objects.filter(status=S.TRIAL, trial_ends_at__gt=now, trial_ends_at__lte=now + timedelta(days=3)).select_related("pharmacy"):
        marker = s.trial_ends_at.date()
        if s.last_reminder_for == marker:
            continue
        Subscription.objects.filter(pk=s.pk).update(last_reminder_for=marker)
        inapp.push_staff(s.pharmacy_id, "settings.manage", None, kind="billing", level="warning", title="Your free trial is ending soon",
                         body=f"It ends on {s.trial_ends_at:%d %b %Y}. Pay before then to keep working without a break.", link="/subscription")
        n += 1
    for s in Subscription.objects.filter(status=S.ACTIVE, current_period_end__gte=now.date(), current_period_end__lte=now.date() + timedelta(days=REMINDER_DAYS)).select_related("pharmacy"):
        if s.last_reminder_for == s.current_period_end:
            continue
        Subscription.objects.filter(pk=s.pk).update(last_reminder_for=s.current_period_end)
        inapp.push_staff(s.pharmacy_id, "settings.manage", None, kind="billing", level="info", title="Subscription renewal coming up",
                         body=f"Your plan renews on {s.current_period_end:%d %b %Y}.", link="/subscription")
        n += 1
    return n
