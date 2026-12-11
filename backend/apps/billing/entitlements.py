"""What a pharmacy's plan allows, enforced on the server. A pharmacy with no subscription row is not limited (older tenants)."""
from rest_framework.exceptions import PermissionDenied

from .models import Subscription

LIVE = (Subscription.Status.TRIAL, Subscription.Status.ACTIVE, Subscription.Status.PAST_DUE)


def plan_of(tenant):
    sub = Subscription.objects.select_related("plan").filter(pharmacy=tenant).first()
    return sub.plan if sub else None


def usage(tenant) -> dict:
    """Branches and users counted against the plan. Administrators count as users; shoppers (customers) never do."""
    from apps.accounts.models import User
    from apps.accounts.permissions_registry import STAFF_ROLE_CODES
    from apps.tenants.models import Branch
    return {"branches": Branch.all_objects.filter(tenant=tenant, status="active").count(),
            "users": User.objects.filter(tenant=tenant, is_active=True, role__code__in=STAFF_ROLE_CODES).count()}


def _refuse(what: str, plan, used: int, limit: int):
    raise PermissionDenied(detail=f"Your {plan.name} plan allows {limit} {what}, and {used} are already in use. Upgrade your plan to add more.", code="plan_limit_reached")


def check_branch_limit(tenant, adding: int = 1):
    plan = plan_of(tenant)
    if plan and usage(tenant)["branches"] + adding > plan.max_branches:
        _refuse("branches", plan, usage(tenant)["branches"], plan.max_branches)


def check_user_limit(tenant, adding: int = 1):
    plan = plan_of(tenant)
    if plan and usage(tenant)["users"] + adding > plan.max_users:
        _refuse("users", plan, usage(tenant)["users"], plan.max_users)


# Plan modules: which parts of the pharmacy system a plan includes. An empty list means everything (older plans keep working).
MODULES = {
    "medicines": ("Medicines and products", ("medicine.",)), "inventory": ("Inventory and stock", ("inventory.",)),
    "procurement": ("Suppliers and purchases", ("procurement.",)), "prescriptions": ("Prescriptions", ("prescription.",)),
    "sales": ("Sales, point of sale and returns", ("pos.", "order.", "sales.")), "accounting": ("Accounting and expenses", ("accounting.",)),
    "hr": ("Staff management and payroll", ("hr.", "payroll.")), "reports": ("Reports and analytics", ("report.",)),
    "audit": ("Audit logs", ("audit.",)), "delivery": ("Deliveries", ("delivery.",)), "engagement": ("Customer engagement and website services", ("engagement.", "service.")),
    "customers": ("Customer management", ("customer.",)),
}


def module_of(permission: str):
    for key, (_, prefixes) in MODULES.items():
        if permission.startswith(prefixes):
            return key
    return None  # core: branches, staff, roles, settings


def check_feature(tenant, permission: str):
    """Refuse a request whose module the pharmacy's plan does not include. Applies to every API, whatever the frontend shows."""
    key = module_of(permission)
    plan = plan_of(tenant) if key else None
    if plan and plan.modules and key not in plan.modules:
        raise PermissionDenied(detail=f"{MODULES[key][0]} is not included in your {plan.name} plan. Upgrade your plan to use it.", code="feature_not_in_plan")
