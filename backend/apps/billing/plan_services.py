"""Plan lifecycle for the platform administrator: pricing with history, activation, archiving, deletion and migration."""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.audit import services as audit
from apps.notifications import inapp
from apps.payments import monime

from . import entitlements
from .models import Invoice, Plan, PlanPriceHistory, Subscription


def money(value, field="price") -> Decimal:
    try:
        d = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError({field: "Enter a valid amount."})
    if d < 0 or d > Decimal("9999999999.99"):
        raise ValidationError({field: "The price cannot be negative."})
    return d


def check_currency(value):
    if value not in monime.CURRENCIES:
        raise ValidationError({"currency": f"Choose one of: {', '.join(monime.CURRENCIES)}."})


def subscribers(plan):
    return Subscription.objects.filter(plan=plan, status__in=entitlements.LIVE)


def impact(plan) -> dict:
    """What deleting or retiring a plan would touch."""
    return {"active_subscribers": subscribers(plan).count(), "historical_subscriptions": Subscription.objects.filter(plan=plan).count(),
            "invoices": Invoice.objects.filter(plan=plan).count(),
            "paid_invoices": Invoice.objects.filter(plan=plan, status__in=["paid", "refunded"]).count()}


@transaction.atomic
def create_plan(data: dict, *, actor, request=None) -> Plan:
    check_currency(data["currency"])
    data["price"] = money(data["price"])
    plan = Plan.objects.create(**data)
    PlanPriceHistory.objects.create(plan=plan, previous_price=None, new_price=plan.price, new_currency=plan.currency, interval=plan.interval,
                                    effective_date=timezone.now().date(), reason="Plan created", changed_by=actor)
    audit.record("plan.created", actor=actor, target=plan, request=request, code=plan.code, price=str(plan.price), currency=plan.currency)
    return plan


@transaction.atomic
def update_plan(plan: Plan, data: dict, *, actor, request=None) -> Plan:
    """Everything except price and currency, which go through change_price so they are recorded."""
    subs = subscribers(plan)
    historical = Subscription.objects.filter(plan=plan).exists() or Invoice.objects.filter(plan=plan).exists()
    if "code" in data and data["code"] != plan.code and historical:
        raise ValidationError({"code": "This plan has subscribers or invoices, so its code can no longer change."})
    if "interval" in data and data["interval"] != plan.interval and subs.exists():
        raise ValidationError({"interval": "Subscribers are billed on this interval. Create a new plan and migrate them instead."})
    for field, key in (("max_branches", "branches"), ("max_users", "users")):
        if field in data and data[field] < getattr(plan, field):
            over = [s.pharmacy.name for s in subs.select_related("pharmacy") if entitlements.usage(s.pharmacy)[key] > data[field]]
            if over:
                raise ValidationError({field: f"{len(over)} subscriber(s) already use more than {data[field]} {key} ({', '.join(over[:3])}). Nothing is removed automatically."})
    before = {k: getattr(plan, k) for k in data}
    for k, v in data.items():
        setattr(plan, k, v)
    plan.save()
    audit.record("plan.updated", actor=actor, target=plan, request=request, before={k: str(v) for k, v in before.items()},
                 after={k: str(v) for k, v in data.items()})
    return plan


def _freeze_and_apply(plan: Plan, history: PlanPriceHistory):
    # subscribers keep the price they agreed to until they are explicitly moved
    Subscription.objects.filter(plan=plan, agreed_price__isnull=True).update(agreed_price=plan.price, agreed_currency=plan.currency)
    plan.price, plan.currency = history.new_price, history.new_currency
    plan.save(update_fields=["price", "currency", "updated_at"])
    history.applied = True
    history.save(update_fields=["applied"])


@transaction.atomic
def change_price(plan: Plan, *, price, currency=None, effective_date=None, reason: str, confirm_existing=False, actor, request=None) -> PlanPriceHistory:
    plan = Plan.objects.select_for_update().get(pk=plan.pk)
    price, currency = money(price), currency or plan.currency
    check_currency(currency)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Give a reason for the price change."})
    today = timezone.now().date()
    effective = effective_date or today
    if not isinstance(effective, date) or effective < today:
        raise ValidationError({"effective_date": "The effective date cannot be in the past."})
    if price == plan.price and currency == plan.currency:
        raise ValidationError({"price": "That is already the current price."})
    n = subscribers(plan).count()
    if n and not confirm_existing:
        raise ValidationError({"detail": f"{n} pharmacies subscribe to this plan. They keep their agreed price, but confirm that you want to change the plan price."})
    h = PlanPriceHistory.objects.create(plan=plan, previous_price=plan.price, new_price=price, previous_currency=plan.currency, new_currency=currency,
                                        interval=plan.interval, effective_date=effective, applied=False, reason=reason[:255], changed_by=actor,
                                        affected_subscribers=n)
    if effective <= today:
        _freeze_and_apply(plan, h)
    audit.record("plan.price_changed", actor=actor, target=plan, request=request, previous=str(h.previous_price), new=str(price),
                 currency=currency, effective_date=str(effective), reason=h.reason, subscribers=n)
    for s in subscribers(plan).select_related("pharmacy"):
        inapp.push_staff(s.pharmacy_id, "settings.manage", None, kind="billing", level="info", title=f"{plan.name} plan price update",
                         body=f"The {plan.name} plan price changes from {h.previous_currency} {h.previous_price} to {currency} {price} on {effective:%d %b %Y}. "
                              f"{h.reason}. Your agreed price of {s.agreed_currency or h.previous_currency} {s.agreed_price or h.previous_price} is unchanged until you are told otherwise.",
                         link="/subscription")
    return h


def apply_due_price_changes() -> int:
    """Scheduled changes whose date has come. Safe to run repeatedly."""
    done = 0
    for pk in PlanPriceHistory.objects.filter(applied=False, effective_date__lte=timezone.now().date()).order_by("effective_date", "id").values_list("pk", flat=True):
        with transaction.atomic():
            h = PlanPriceHistory.objects.select_for_update().select_related("plan").get(pk=pk)
            if not h.applied:
                _freeze_and_apply(h.plan, h)
                done += 1
    return done


@transaction.atomic
def set_state(plan: Plan, action: str, *, actor, request=None) -> Plan:
    if action == "activate":
        if plan.archived_at:
            raise ValidationError({"detail": "Restore an archived plan before activating it."})
        plan.is_active = True
    elif action == "deactivate":
        plan.is_active = False
    elif action == "archive":
        plan.is_active, plan.archived_at = False, timezone.now()
    elif action == "restore":
        if not plan.archived_at:
            raise ValidationError({"detail": "This plan is not archived."})
        plan.archived_at = None  # comes back inactive; activating it is a separate decision
    else:
        raise ValidationError({"action": "Unknown action."})
    plan.save()
    audit.record(f"plan.{action}", actor=actor, target=plan, request=request, code=plan.code, **impact(plan))
    return plan


@transaction.atomic
def delete_plan(plan: Plan, *, actor, request=None):
    i = impact(plan)
    if i["historical_subscriptions"] or i["invoices"]:
        raise ValidationError({"detail": "This plan has subscription or invoice history, so it cannot be deleted. Archive it instead."})
    audit.record("plan.deleted", actor=actor, target=plan, request=request, code=plan.code, name=plan.name)
    plan.delete()


def migration_preview(old: Plan, new: Plan) -> dict:
    if old.pk == new.pk:
        raise ValidationError({"target": "Choose a different plan."})
    if not new.is_active or new.archived_at:
        raise ValidationError({"target": "The replacement plan must be active."})
    rows = []
    for s in subscribers(old).select_related("pharmacy"):
        u, blockers = entitlements.usage(s.pharmacy), []
        if u["branches"] > new.max_branches:
            blockers.append(f"Uses {u['branches']} branches; {new.name} allows {new.max_branches}.")
        if u["users"] > new.max_users:
            blockers.append(f"Has {u['users']} users; {new.name} allows {new.max_users}.")
        rows.append({"subscription": s.pk, "pharmacy": s.pharmacy.name, "status": s.status, "usage": u, "blockers": blockers,
                     "current_price": str(s.agreed_price if s.agreed_price is not None else old.price), "current_currency": s.agreed_currency or old.currency,
                     "new_price": str(new.price), "new_currency": new.currency})
    return {"from": old.name, "to": new.name, "limits": {"branches": [old.max_branches, new.max_branches], "users": [old.max_users, new.max_users]},
            "features_lost": sorted(set(old.features) - set(new.features)), "features_gained": sorted(set(new.features) - set(old.features)),
            "tenants": rows, "movable": sum(1 for r in rows if not r["blockers"]), "blocked": sum(1 for r in rows if r["blockers"])}


@transaction.atomic
def migrate(old: Plan, new: Plan, *, reason: str, keep_pricing: bool, actor, request=None) -> dict:
    if not (reason or "").strip():
        raise ValidationError({"reason": "Give a reason for the migration."})
    preview = migration_preview(old, new)
    moved = 0
    for row in preview["tenants"]:
        if row["blockers"]:
            continue
        s = Subscription.objects.select_for_update().select_related("pharmacy").get(pk=row["subscription"])
        if s.plan_id != old.pk:
            continue
        s.plan = new
        if not keep_pricing:
            s.agreed_price, s.agreed_currency = new.price, new.currency
        s.save()
        moved += 1
        audit.record("plan.subscription_migrated", actor=actor, tenant=s.pharmacy, target=s, request=request, from_plan=old.code, to_plan=new.code,
                     keep_pricing=keep_pricing, reason=reason[:255])
        inapp.push_staff(s.pharmacy_id, "settings.manage", None, kind="billing", level="info", title=f"Your plan moved to {new.name}",
                         body=f"The {old.name} plan is being retired. Your pharmacy is now on {new.name}. {reason}", link="/subscription")
    return {"moved": moved, "blocked": preview["blocked"], "blocked_tenants": [r["pharmacy"] for r in preview["tenants"] if r["blockers"]]}
