from django.conf import settings
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import GenericAPIView, ListAPIView, ListCreateAPIView, RetrieveUpdateAPIView
from rest_framework.response import Response

from apps.audit import services as audit
from apps.core.phone import PhoneField
from apps.billing import entitlements
from apps.core.views import TenantContextMixin
from apps.core.links import site_url
from apps.notifications.services import render_branded_html, send_email
from apps.tenants.models import Branch

from . import services
from .models import Role, User
from .permissions import HasTenantPermission
from .permissions_registry import PERMISSIONS, STAFF_ROLE_CODES


# holding the key gives at least the access of the values, so they do not count as extra access
IMPLIED = {"sales.view_branch": {"sales.view_own"}}  # seeing the branch's sales includes seeing one's own


def can_assign(actor: User, role: Role) -> bool:
    """Anti-escalation: only a pharmacy admin may grant admin; everyone else only roles whose permissions
    are a subset of their own."""
    if role.code == "pharmacy_admin":
        return actor.role.code == "pharmacy_admin"
    mine = set(actor.role.permissions)
    mine.update(*(IMPLIED[p] for p in mine & set(IMPLIED)))
    return set(role.permissions) <= mine


class TenantRoleField(serializers.SlugRelatedField):
    """Resolve role codes only within the caller's pharmacy (codes repeat across tenants)."""

    def get_queryset(self):
        return Role.objects.filter(tenant=self.context["request"].tenant)


class StaffSerializer(serializers.ModelSerializer):
    phone = PhoneField(required=False, allow_blank=True)
    role = TenantRoleField(slug_field="code", required=False)
    role_name = serializers.CharField(source="role.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)
    use_invitation = serializers.BooleanField(write_only=True, default=True)
    roles = serializers.ListField(child=serializers.CharField(), required=False, write_only=True, allow_empty=False, max_length=12)

    class Meta:
        model = User
        fields = ["id", "email", "full_name", "phone", "role", "role_name", "branch", "branch_name", "is_active",
                  "must_change_password", "date_joined", "use_invitation", "roles"]
        read_only_fields = ["id", "must_change_password", "date_joined"]

    def validate_role(self, role):
        actor, tenant = self.context["request"].user, self.context["request"].tenant
        if role.tenant_id != tenant.pk or role.code not in STAFF_ROLE_CODES:
            raise serializers.ValidationError("Select a valid staff role.")
        if not can_assign(actor, role):
            raise serializers.ValidationError("You cannot assign a role with more access than your own.")
        return role

    def validate_roles(self, codes):
        found = {r.code: r for r in Role.objects.filter(tenant=self.context["request"].tenant, code__in=codes)}
        if set(codes) - set(found):
            raise serializers.ValidationError("Select a valid staff role.")
        return [self.validate_role(found[c]) for c in dict.fromkeys(codes)]

    def to_representation(self, user):
        data = super().to_representation(user)
        held = user.held_roles()
        data["roles"] = [r.code for r in held]
        data["role_names"] = [r.name for r in held]
        return data

    def validate_branch(self, branch):
        actor, tenant = self.context["request"].user, self.context["request"].tenant
        if branch is not None and branch.tenant_id != tenant.pk:
            raise serializers.ValidationError("Select a branch of this pharmacy.")
        if actor.is_branch_scoped and (branch is None or branch.pk != actor.branch_id):
            raise serializers.ValidationError("You can only manage staff of your own branch.")
        return branch

    def validate_email(self, value):
        value = value.strip().lower()
        qs = User.objects.filter(tenant=self.context["request"].tenant, email=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A user with this email already exists.")
        return value

    def validate(self, attrs):
        # `roles` gives the whole set; a lone `role` replaces it with that one
        chosen = attrs.pop("roles", None) or ([attrs["role"]] if attrs.get("role") else None)
        held = chosen if chosen is not None else (self.instance.held_roles() if self.instance else [])
        if not held:
            raise serializers.ValidationError({"role": "Choose at least one role."})
        branch = attrs.get("branch", self.instance.branch if self.instance else None)
        if branch is None and any(r.branch_scoped for r in held):
            raise serializers.ValidationError({"branch": "This role must be assigned to a branch."})
        if self.instance:
            actor = self.context["request"].user
            if self.instance.pk == actor.pk and (chosen is not None or {"is_active", "branch"} & set(attrs)):
                raise serializers.ValidationError("You cannot change your own role, branch or status.")
            # every role they hold counts, not only the one they are acting in
            if not all(can_assign(actor, r) for r in self.instance.held_roles()):
                raise serializers.ValidationError("You cannot modify a user with more access than your own.")
        if chosen is not None:
            current = self.instance.role if self.instance else None
            wanted = attrs.get("role") or current
            attrs["role"] = wanted if wanted in chosen else chosen[0]  # stay in the role they are using if they keep it
            attrs["held_roles"] = chosen
        return attrs


class StaffScopedMixin:
    def get_queryset(self):
        u = self.request.user
        qs = (User.objects.filter(tenant=u.tenant, role__code__in=STAFF_ROLE_CODES).select_related("role", "branch").prefetch_related("assigned_roles")
              .order_by("full_name"))
        code = self.request.query_params.get("role__code")
        if code:  # anyone holding the role, not only those acting in it right now
            qs = qs.filter(pk__in=User.objects.filter(User.holding(code), tenant=u.tenant).values("pk"))
        return qs.filter(branch_id=u.branch_id) if u.is_branch_scoped else qs


class StaffListCreateView(TenantContextMixin, StaffScopedMixin, ListCreateAPIView):
    serializer_class = StaffSerializer
    permission_classes = [HasTenantPermission]
    required_permissions = {"GET": "staff.view", "POST": "staff.manage"}
    search_fields = ["full_name", "email", "phone"]
    filterset_fields = ["branch", "is_active"]

    @transaction.atomic
    def perform_create(self, serializer):
        d, actor, tenant = dict(serializer.validated_data), self.request.user, self.request.tenant
        invite = d.pop("use_invitation", True)
        held = d.pop("held_roles")
        entitlements.check_user_limit(tenant)
        user = User.objects.create_user(tenant=tenant, created_by=actor, password=None, **d)
        user.assigned_roles.set(held)
        urls = site_url(tenant.slug, "/login")
        if invite:
            user.set_unusable_password()
            user.must_change_password = True
            user.save()
            link = f"{settings.FRONTEND_URL.rstrip('/')}/accept-invitation?token={services.create_invitation(user)}"
            cred, method = f"Set your password with this one-time link: {link}", "invitation"
        else:
            temp = services.build_default_password(tenant.name)
            services.issue_temporary_credentials(user, temp)
            cred, method = f"Temporary password: {temp} (expires in {settings.TEMP_CREDENTIAL_TTL_HOURS} hours; you must change it at first login).", "temporary_password"
        audit.record("staff.created", actor=actor, target=user, branch_id=user.branch_id, request=self.request, role=user.role.code, roles=sorted(r.code for r in held))
        audit.record("auth.credentials_issued", actor=actor, target=user, branch_id=user.branch_id, request=self.request, method=method)
        text = f"Hello {user.full_name},\nYou have been added to {tenant.name} as {user.role.name}.\nLogin: {urls}\nEmail: {user.email}\n{cred}"
        send_email(to=user.email, subject=f"Your {tenant.name} staff account", text=text, tenant=tenant, template="staff_onboarding",
                   html_body=render_branded_html(title="Your staff account", pharmacy=tenant, button=("Open login", urls),
                                                 paragraphs=[f"You have been added as {user.role.name}.", f"Email: {user.email}", cred]))
        serializer.instance = user
        from apps.notifications import inapp
        inapp.push([user], kind="account", level="success", title=f"Welcome to {tenant.name}", body=f"You were added as {user.role.name}. Complete your profile and add a photo.", link="/settings")


class StaffDetailView(TenantContextMixin, StaffScopedMixin, RetrieveUpdateAPIView):
    serializer_class = StaffSerializer
    permission_classes = [HasTenantPermission]
    required_permissions = {"GET": "staff.view", "PATCH": "staff.manage"}
    http_method_names = ["get", "patch", "head", "options"]

    @transaction.atomic
    def perform_update(self, serializer):
        old = self.get_object()
        old_role, old_active, old_email = old.role.code, old.is_active, old.email
        old_held = sorted(r.code for r in old.held_roles())
        serializer.validated_data.pop("use_invitation", None)
        held = serializer.validated_data.pop("held_roles", None)
        if serializer.validated_data.get("is_active") and not old_active:
            entitlements.check_user_limit(self.request.tenant)  # switching someone back on uses a seat
        user = serializer.save()
        if held is not None:
            user.assigned_roles.set(held)
            getattr(user, "_prefetched_objects_cache", {}).clear()
        new_held = sorted(r.code for r in user.held_roles())
        revoke = (user.role.code != old_role) or (new_held != old_held) or (old_active and not user.is_active)
        if revoke:
            user.credential_version += 1  # role change / deactivation takes effect immediately
            user.save(update_fields=["credential_version"])
        if user.role.code != old_role or new_held != old_held:
            audit.record("staff.role_changed", actor=self.request.user, target=user, branch_id=user.branch_id,
                         request=self.request, old=old_role, new=user.role.code, old_roles=old_held, new_roles=new_held)
        if old_active != user.is_active:
            audit.record("staff.activated" if user.is_active else "staff.deactivated", actor=self.request.user,
                         target=user, branch_id=user.branch_id, request=self.request)
        audit.record("staff.updated", actor=self.request.user, target=user, branch_id=user.branch_id, request=self.request,
                     fields=sorted(serializer.validated_data))
        if user.email != old_email:
            self._email_changed(user, old_email)

    def _email_changed(self, user, old_email):
        """Tell the person at the new address. Someone still "invited" gets a fresh invitation link there, and whatever
        was sent to the old address stops working. (Django's password reset links already die with the old address.)"""
        tenant = self.request.tenant
        urls = site_url(tenant.slug, "/login")
        user.invitations.filter(used_at__isnull=True).delete()
        invited = user.is_active and user.must_change_password
        if invited:
            user.set_unusable_password()  # also cancels a temporary password sent to the old address
            user.temp_password_expires_at = None
            user.credential_version += 1
            user.save(update_fields=["password", "temp_password_expires_at", "credential_version"])
            link = f"{settings.FRONTEND_URL.rstrip('/')}/accept-invitation?token={services.create_invitation(user)}"
            subject, title, button = f"Your {tenant.name} staff invitation", "Your staff invitation", ("Set your password", link)
            lines = [f"You have been invited to join {tenant.name}.", f"Email: {user.email}", f"Set your password with this one-time link: {link}"]
            audit.record("auth.credentials_issued", actor=self.request.user, target=user, branch_id=user.branch_id, request=self.request, method="invitation")
        else:
            subject, title, button = f"Your {tenant.name} sign-in email was changed", "Your sign-in email was changed", ("Open login", urls)
            lines = [f"An administrator changed the email address on your {tenant.name} account.", f"Sign in with {user.email} from now on. Your password has not changed."]
        send_email(to=user.email, subject=subject, text="\n".join([f"Hello {user.full_name},", *lines, f"Login: {urls}"]), tenant=tenant,
                   template="staff_onboarding" if invited else "email_changed", html_body=render_branded_html(title=title, pharmacy=tenant, button=button, paragraphs=lines))
        if not invited:  # warn the old address too, so an unexpected change is noticed
            warning = [f"The email address on your {tenant.name} account was changed by an administrator, so this address can no longer be used to sign in.",
                       "If you did not expect this, contact your pharmacy administrator."]
            send_email(to=old_email, subject=subject, text="\n".join([f"Hello {user.full_name},", *warning]), tenant=tenant, template="email_changed",
                       html_body=render_branded_html(title=title, pharmacy=tenant, paragraphs=warning))


class RoleSerializer(serializers.ModelSerializer):
    assignable = serializers.SerializerMethodField()  # may the signed-in person give someone this role?

    class Meta:
        model = Role
        fields = ["id", "code", "name", "permissions", "branch_scoped", "is_system", "assignable"]
        read_only_fields = ["id", "code", "name", "is_system"]

    def get_assignable(self, role) -> bool:
        return can_assign(self.context["request"].user, role)

    def validate_permissions(self, perms):
        unknown = set(perms) - PERMISSIONS
        if unknown:
            raise serializers.ValidationError(f"Unknown permissions: {sorted(unknown)}")
        actor = self.context["request"].user
        if not set(perms) <= set(actor.role.permissions):
            raise serializers.ValidationError("You cannot grant permissions you do not have.")
        return sorted(set(perms))


class RoleListView(TenantContextMixin, ListAPIView):
    serializer_class = RoleSerializer
    permission_classes = [HasTenantPermission]
    required_permission = "staff.view"
    pagination_class = None

    def get_queryset(self):
        return Role.objects.filter(tenant=self.request.user.tenant).order_by("name")


class RoleDetailView(TenantContextMixin, RetrieveUpdateAPIView):
    serializer_class = RoleSerializer
    permission_classes = [HasTenantPermission]
    required_permissions = {"GET": "staff.view", "PATCH": "role.manage"}
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return Role.objects.filter(tenant=self.request.user.tenant)

    @transaction.atomic
    def perform_update(self, serializer):
        role = serializer.instance
        if role.code == "pharmacy_admin":
            raise PermissionDenied("The administrator role cannot be modified.")
        old = list(role.permissions)
        role = serializer.save()
        # permission changes must apply at once: revoke sessions of everyone holding the role
        User.objects.filter(role=role).update(credential_version=models_F("credential_version") + 1)
        audit.record("role.permissions_changed", actor=self.request.user, target=role, request=self.request,
                     added=sorted(set(role.permissions) - set(old)), removed=sorted(set(old) - set(role.permissions)))


from django.db.models import F as models_F  # noqa: E402
