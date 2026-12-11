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
