from decimal import Decimal

from django.db import models

from apps.core.models import TenantOwnedModel, TimeStampedModel


class PaymentProviderConfig(TenantOwnedModel):
    """A pharmacy's own Monime space, so its customers' money lands in its own account. Secrets are encrypted at rest and never returned by any API.
    Set by the platform administrator. The platform's subscription space stays in the environment and is never stored here."""
    provider = models.CharField(max_length=20, default="monime")
    enabled = models.BooleanField(default=False)
    space_id = models.CharField(max_length=100, blank=True)
    access_token_enc = models.TextField(blank=True)
    webhook_secret_enc = models.TextField(blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True)

    class Meta(TenantOwnedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["tenant", "provider"], name="uniq_provider_config")]


class PaymentAttempt(TenantOwnedModel):
    class Status(models.TextChoices):
        INITIATED = "initiated"
        PENDING = "pending"
        COMPLETED = "completed"
        FAILED = "failed"
        CANCELLED = "cancelled"
        EXPIRED = "expired"

    order = models.ForeignKey("shop.Order", on_delete=models.PROTECT, related_name="payment_attempts")
    reference = models.CharField(max_length=40)  # our unique payment reference; also the provider idempotency key
    provider = models.CharField(max_length=20, default="monime")
    provider_session_id = models.CharField(max_length=100, null=True, blank=True)
    redirect_url = models.URLField(max_length=500, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.INITIATED, db_index=True)
    status_detail = models.CharField(max_length=200, blank=True)
    needs_refund = models.BooleanField(default=False)  # paid, but the order could no longer accept the payment
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta(TenantOwnedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant", "reference"], name="uniq_payment_reference_per_tenant"),
            models.UniqueConstraint(fields=["provider", "provider_session_id"], condition=models.Q(provider_session_id__isnull=False), name="uniq_provider_session"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="payment_attempt_positive"),
        ]
        indexes = [models.Index(fields=["tenant", "status", "created_at"])]
        ordering = ["-created_at"]


class WebhookEvent(TimeStampedModel):
    """Every webhook delivery, keyed by the provider's event id (duplicate deliveries are no-ops). Not tenant-owned: stored per tenant slug path."""
    provider = models.CharField(max_length=20)
    event_id = models.CharField(max_length=100)
    tenant = models.ForeignKey("tenants.Pharmacy", null=True, on_delete=models.SET_NULL, related_name="+")
    name = models.CharField(max_length=60)
    status = models.CharField(max_length=12, default="received")  # received | processed | ignored | failed
    detail = models.CharField(max_length=300, blank=True)
    object_id = models.CharField(max_length=100, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "event_id"], name="uniq_webhook_event")]
        ordering = ["-created_at"]


class OrderReceipt(TenantOwnedModel):
    """Permanent receipt for an online order, created when payment is confirmed."""
    order = models.OneToOneField("shop.Order", on_delete=models.PROTECT, related_name="receipt")
    number = models.CharField(max_length=30)
    data = models.JSONField()

    class Meta(TenantOwnedModel.Meta):
        constraints = [models.UniqueConstraint(fields=["tenant", "number"], name="uniq_order_receipt_number")]

    def save(self, *a, **k):
        if self.pk is not None:
            raise PermissionError("Receipts are immutable.")
        super().save(*a, **k)

    def delete(self, *a, **k):
        raise PermissionError("Receipts cannot be deleted.")


class OrderRefund(TenantOwnedModel):
    """Refund record for an online order. Money movement is done outside the platform (gateway refund API not integrated); this records and audits it."""
    order = models.ForeignKey("shop.Order", on_delete=models.PROTECT, related_name="refunds")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    method = models.CharField(max_length=30)
    reference = models.CharField(max_length=100)
    reason = models.CharField(max_length=255)
    processed_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta(TenantOwnedModel.Meta):
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="order_refund_positive"),
            models.UniqueConstraint(fields=["tenant", "reference"], name="uniq_order_refund_reference"),
        ]


class MobileMoneyCollection(TenantOwnedModel):
    """A USSD payment code raised at the till. A sale can only use it once the provider itself reports it as paid."""
    class Status(models.TextChoices):
        PENDING = "pending"
        PROCESSING = "processing"
        COMPLETED = "completed"
        CANCELLED = "cancelled"
        EXPIRED = "expired"
        FAILED = "failed"

    reference = models.CharField(max_length=40)
    provider_code_id = models.CharField(max_length=100, null=True, blank=True, unique=True)
    ussd_code = models.CharField(max_length=60, blank=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    branch = models.ForeignKey("tenants.Branch", on_delete=models.PROTECT, related_name="+")
    customer_name = models.CharField(max_length=100, blank=True)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")
    expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    used_at = models.DateTimeField(null=True, blank=True)  # set when a sale consumes the money: never twice
    used_for = models.CharField(max_length=40, blank=True)

    class Meta(TenantOwnedModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["tenant", "reference"], name="uniq_momo_reference"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="momo_amount_positive"),
        ]
        ordering = ["-created_at"]


class Withdrawal(TimeStampedModel):
    """Money leaving a balance. owner "platform" = subscription revenue; owner "tenant" = that pharmacy's own business funds.
    The two never mix: a row belongs to exactly one side, and every query is scoped to it."""
    class Status(models.TextChoices):
        PENDING = "pending"        # recorded and funds reserved; not yet accepted by the provider
        PROCESSING = "processing"
        COMPLETED = "completed"
        FAILED = "failed"          # funds are released again
        CANCELLED = "cancelled"

    owner = models.CharField(max_length=10)  # platform | tenant
    tenant = models.ForeignKey("tenants.Pharmacy", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=40, unique=True)
    idempotency_key = models.CharField(max_length=80)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3)
    fee = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"))
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    destination = models.JSONField(default=dict)
    provider_payout_id = models.CharField(max_length=100, blank=True)
    detail = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="withdrawal_amount_positive"),
            models.CheckConstraint(condition=(models.Q(owner="platform", tenant__isnull=True) | models.Q(owner="tenant", tenant__isnull=False)), name="withdrawal_owner_matches_tenant"),
            models.UniqueConstraint(fields=["owner", "tenant", "idempotency_key"], name="uniq_withdrawal_idempotency"),
        ]
