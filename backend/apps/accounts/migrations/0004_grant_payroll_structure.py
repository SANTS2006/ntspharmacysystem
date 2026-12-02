"""Roles are stored per pharmacy, so a new permission has to be added to the roles that already exist."""
from django.db import migrations

CODES = ["pharmacy_admin", "branch_manager", "hr_manager"]
PERM = "payroll.structure"


def grant(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    for role in Role.objects.filter(code__in=CODES):
        if PERM not in role.permissions:
            role.permissions = sorted([*role.permissions, PERM])
            role.save(update_fields=["permissions"])


def revoke(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    for role in Role.objects.filter(code__in=CODES):
        if PERM in role.permissions:
            role.permissions = [p for p in role.permissions if p != PERM]
            role.save(update_fields=["permissions"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_user_avatar_emailchange")]
    operations = [migrations.RunPython(grant, revoke)]
