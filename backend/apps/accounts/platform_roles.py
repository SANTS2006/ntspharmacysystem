"""What each kind of platform staff may do. Existing platform administrators become super administrators, so nothing is taken from them."""
ALL = {
    "companies.view", "companies.edit", "companies.suspend", "companies.activate", "companies.delete", "companies.restore",
    "plans.view", "plans.manage", "plans.price", "plans.delete", "plans.migrate",
    "records.view", "records.edit", "records.delete", "records.restore", "records.permanent_delete",
    "finance.view", "finance.correct", "finance.withdraw", "audit.view", "analytics.view", "backups.manage", "platform.staff",
}
PLATFORM_ROLES = {
    "super_admin": ("Super Administrator", ALL),
    "platform_admin": ("Platform Administrator", ALL - {"finance.withdraw", "finance.correct", "records.permanent_delete", "platform.staff", "backups.manage"}),
    "support": ("Platform Support Administrator", {"companies.view", "plans.view", "records.view", "audit.view", "analytics.view", "finance.view"} - {"finance.view"}),
    "finance": ("Finance Administrator", {"companies.view", "plans.view", "finance.view", "finance.correct", "finance.withdraw", "analytics.view", "audit.view"}),
}
CHOICES = [(k, v[0]) for k, v in PLATFORM_ROLES.items()]


def permissions_for(role: str) -> set[str]:
    return set(PLATFORM_ROLES.get(role, PLATFORM_ROLES["support"])[1])  # an unknown role gets the least access
