"""Platform staff accounts: who works for the platform and what each person may do. Super administrators only."""
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit import services as audit
from apps.notifications.services import render_branded_html, send_email

from . import services
from .models import User
from .permissions import IsPlatformAdmin
from .platform_roles import CHOICES, PLATFORM_ROLES


def out(u: User) -> dict:
    return {"id": u.pk, "email": u.email, "full_name": u.full_name, "role": u.platform_role, "role_name": PLATFORM_ROLES.get(u.platform_role, ("", ()))[0],
            "is_active": u.is_active, "invited": u.must_change_password}


class StaffInput(serializers.Serializer):
    email = serializers.EmailField(required=False)
    full_name = serializers.CharField(max_length=200, required=False)
    role = serializers.ChoiceField(choices=CHOICES, required=False)
    is_active = serializers.BooleanField(required=False)


def _last_super(user: User) -> bool:
    return user.platform_role == "super_admin" and not User.objects.filter(is_platform_admin=True, platform_role="super_admin", is_active=True).exclude(pk=user.pk).exists()


class PlatformStaffView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "platform.staff"

    def get(self, request):
        return Response([out(u) for u in User.objects.filter(is_platform_admin=True).order_by("full_name")])

    @transaction.atomic
    def post(self, request):
        s = StaffInput(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if not {"email", "full_name", "role"} <= set(d):
            raise serializers.ValidationError("Email, name and role are required.")
        email = d["email"].lower()
        if User.objects.filter(email=email, tenant__isnull=True).exists():
            raise serializers.ValidationError({"email": "A platform account with this email already exists."})
        u = User.objects.create_platform_admin(email, None, full_name=d["full_name"], platform_role=d["role"], is_superuser=d["role"] == "super_admin", created_by=request.user)
        u.set_unusable_password()
        u.must_change_password = True
        u.save()
        link = f"{settings.FRONTEND_URL.rstrip('/')}/accept-invitation?token={services.create_invitation(u)}"
        send_email(to=email, subject=f"Your {settings.PLATFORM_NAME} platform account", template="platform_staff_invite",
                   text=f"Hello {u.full_name},\nYou have been added to the {settings.PLATFORM_NAME} platform team as {PLATFORM_ROLES[u.platform_role][0]}.\nSet your password: {link}",
                   html_body=render_branded_html(title="Your platform account", pharmacy=None, button=("Set my password", link), paragraphs=[f"Role: {PLATFORM_ROLES[u.platform_role][0]}"]))
        audit.record("platform.staff_created", actor=request.user, target=u, request=request, role=u.platform_role)
        return Response(out(u), status=201)


class PlatformStaffDetailView(APIView):
    permission_classes = [IsPlatformAdmin]
    platform_permission = "platform.staff"

    @transaction.atomic
    def patch(self, request, pk):
        u = get_object_or_404(User, pk=pk, is_platform_admin=True)
        s = StaffInput(data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        if u.pk == request.user.pk and ({"role", "is_active"} & set(d)):
            raise serializers.ValidationError("You cannot change your own role or status.")
        if _last_super(u) and (d.get("role", u.platform_role) != "super_admin" or d.get("is_active") is False):
            raise serializers.ValidationError("There must always be one active super administrator.")
        before = (u.platform_role, u.is_active)
        for k, v in d.items():
            setattr(u, "platform_role" if k == "role" else k, v)
        u.is_superuser = u.platform_role == "super_admin"
        if (u.platform_role, u.is_active) != before:
            u.credential_version = F("credential_version") + 1  # their sessions end so the new rights apply at once
        u.save()
        u.refresh_from_db()
        audit.record("platform.staff_updated", actor=request.user, target=u, request=request, before=list(before), after=[u.platform_role, u.is_active])
        return Response(out(u))
