"""Who may use a pharmacy while its subscription is unpaid: only its administrator, and only the billing pages."""
from rest_framework.exceptions import PermissionDenied

BILLING_PATHS = ("/api/v1/auth/", "/api/v1/subscription/", "/api/v1/notifications/", "/api/v1/me/")
MESSAGE = "This pharmacy's subscription is inactive. Please contact the business administrator."


def is_billing_admin(user) -> bool:
    return bool(user.role_id and user.role.code == "pharmacy_admin")


def check(user, path: str):
    tenant = user.tenant if user.tenant_id else None
    if tenant is None or not tenant.is_active_tenant or not tenant.billing_locked:
        return
    if not (is_billing_admin(user) and path.startswith(BILLING_PATHS)):
        raise PermissionDenied(detail=MESSAGE, code="subscription_inactive")
