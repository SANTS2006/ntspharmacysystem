from decimal import Decimal

from django.db import models

from apps.core.models import TimeStampedModel


class Plan(TimeStampedModel):
    code = models.SlugField(unique=True)
    name = models.CharField(max_length=80)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="USD")
    interval = models.CharField(max_length=10, choices=[("monthly", "Monthly"), ("yearly", "Yearly")], default="monthly")
    max_branches = models.PositiveIntegerField(default=1)
    max_users = models.PositiveIntegerField(default=10)
    features = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    description = models.CharField(max_length=300, blank=True)
    annual_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)  # optional yearly price
    trial_days = models.PositiveSmallIntegerField(default=14)
    modules = models.JSONField(default=list, blank=True)  # included modules; empty = all
    archived_at = models.DateTimeField(null=True, blank=True)  # archived plans stay readable but can never be chosen

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(price__gte=0), name="plan_price_not_negative")]

    @property
    def status(self) -> str:
        return "archived" if self.archived_at else "active" if self.is_active else "inactive"

    def __str__(self):
        return self.name


class PlanPriceHistory(models.Model):
    """Every price change, kept forever. Rows are only ever added."""
    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="price_history")
    previous_price = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    new_price = models.DecimalField(max_digits=12, decimal_places=2)
    previous_currency = models.CharField(max_length=3, blank=True)
    new_currency = models.CharField(max_length=3)
    interval = models.CharField(max_length=10)
    effective_date = models.DateField()
    applied = models.BooleanField(default=True)  # false while a future-dated change waits for its date
    reason = models.CharField(max_length=255, blank=True)
    changed_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    affected_subscribers = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class Subscription(TimeStampedModel):
    class Status(models.TextChoices):
        TRIAL = "trial"
        ACTIVE = "active"
        PAST_DUE = "past_due"
        EXPIRED = "expired"      # trial ended without payment
        SUSPENDED = "suspended"
        CANCELLED = "cancelled"


    pharmacy = models.OneToOneField("tenants.Pharmacy", on_delete=models.CASCADE, related_name="subscription")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.TRIAL, db_index=True)
    current_period_end = models.DateField(null=True, blank=True)
    # the price this pharmacy agreed to; a later change to the plan price never alters it silently
    agreed_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    agreed_currency = models.CharField(max_length=3, blank=True)
    trial_started_at = models.DateTimeField(null=True, blank=True)
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    last_reminder_for = models.DateField(null=True, blank=True)  # the period end a reminder was already sent for
    scheduled_plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.PROTECT, related_name="+")  # downgrade waiting for renewal

    @property
    def locked(self) -> bool:
        return self.status in ("past_due", "expired", "suspended", "cancelled")  # unpaid or ended: no operations until a confirmed payment


class Invoice(TimeStampedModel):
    """Financial record: amount/currency are fixed at issue. Only status/payment fields change, via services."""
    class Status(models.TextChoices):
        ISSUED = "issued"
        PAID = "paid"
        VOID = "void"
        REFUNDED = "refunded"

    number = models.CharField(max_length=30, unique=True)
    pharmacy = models.ForeignKey("tenants.Pharmacy", on_delete=models.PROTECT, related_name="invoices")
    plan = models.ForeignKey(Plan, null=True, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="USD")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ISSUED, db_index=True)
    due_date = models.DateField()
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=30, blank=True)
    payment_reference = models.CharField(max_length=100, blank=True)
    refunded_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    refunded_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    provider_session_id = models.CharField(max_length=100, blank=True, db_index=True)  # Monime checkout opened by the pharmacy
    checkout_url = models.URLField(max_length=500, blank=True)
    checkout_attempt = models.PositiveSmallIntegerField(default=0)
    kind = models.CharField(max_length=12, default="initial")  # initial / renewal / upgrade
    period_start = models.DateField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="invoice_amount_positive"),
            models.CheckConstraint(condition=models.Q(refunded_amount__gte=0, refunded_amount__lte=models.F("amount")),
                                   name="invoice_refund_within_amount"),
            models.UniqueConstraint(fields=["payment_reference"], condition=~models.Q(payment_reference=""),
                                    name="uniq_invoice_payment_reference"),  # blocks duplicate payment records
            models.UniqueConstraint(fields=["pharmacy", "period_start", "kind"], condition=models.Q(period_start__isnull=False) & ~models.Q(status="void"),
                                    name="uniq_invoice_period"),  # one invoice per billing period
        ]
