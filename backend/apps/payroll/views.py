from decimal import Decimal

from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import HasTenantPermission, IsAuthenticatedAndSettled
from apps.audit import services as audit
from apps.core.fields import TenantPKField
from apps.core.views import TenantContextMixin
from apps.hr.services import user_scope
from apps.tenants.models import Branch

from . import services
from .models import PayrollAdjustment, PayrollLine, PayrollRun, SalaryAdvance, SalaryComponent, SalaryPayment, SalaryStructure, SalaryTemplate


class Base(TenantContextMixin):
    permission_classes = [HasTenantPermission]


def visible_lines(actor):
    """Payroll lines the actor may see: pharmacy-level payroll roles see all, branch-scoped managers only their branch's staff."""
    qs = PayrollLine.objects.select_related("user", "run", "branch")
    return qs.filter(user__branch_id=actor.branch_id) if actor.is_branch_scoped else qs


def line_out(l: PayrollLine, detail=False):
    d = {"id": l.pk, "run": l.run_id, "period": l.run.period, "user": l.user_id, "name": l.user.full_name, "branch": l.branch_id, "basic": l.basic, "allowances": l.allowances,
         "extras": l.extras, "gross": l.gross, "tax": l.tax, "pension_employee": l.pension_employee, "other_deductions": l.other_deductions, "advance_recovery": l.advance_recovery,
         "net": l.net, "paid_amount": l.paid_amount, "warnings": l.warnings}
    if detail:
        d["details"] = l.details
    return d


def run_out(r: PayrollRun, actor=None, with_lines=False):
    lines = r.lines.all()
    if actor is not None and actor.is_branch_scoped:
        lines = lines.filter(user__branch_id=actor.branch_id)  # branch managers never see other branches' totals
    from django.db.models import Sum
    t = lines.aggregate(g=Sum("gross"), n=Sum("net"), x=Sum("tax"), p=Sum("paid_amount"), c=Sum("pension_employer"))
    d = {"id": r.pk, "period": r.period, "branch": r.branch_id, "status": r.status, "created_by": r.created_by_id, "approved_by": r.approved_by_id, "note": r.note,
         "staff": lines.count(), "gross": t["g"] or 0, "net": t["n"] or 0, "tax": t["x"] or 0, "paid": t["p"] or 0, "employer_pension": t["c"] or 0}
    if with_lines:
        d["lines"] = [line_out(l) for l in lines.select_related("user", "run")]
    return d


# ---------------- configuration, components ----------------
class ConfigView(Base, APIView):
    required_permissions = {"GET": "payroll.view", "PUT": "payroll.manage"}

    def get(self, request):
        return Response((request.tenant.settings or {}).get("payroll") or {"pension_employee_pct": "0", "pension_employer_pct": "0", "tax_brackets": []})

    def put(self, request):
        cfg = services.validate_config(request.data)
        s = dict(request.tenant.settings or {})
        s["payroll"] = cfg
        request.tenant.settings = s
        request.tenant.save(update_fields=["settings", "updated_at"])
        audit.record("payroll.config_updated", actor=request.user, tenant=request.tenant)
        return Response(cfg)


class ComponentsView(Base, APIView):
    required_permissions = {"GET": "payroll.view", "POST": "payroll.manage"}

    def get(self, request):
        return Response([{"id": c.pk, "name": c.name, "kind": c.kind, "calc": c.calc, "taxable": c.taxable, "is_active": c.is_active} for c in SalaryComponent.objects.all()])

    def post(self, request):
        d = request.data
        name = str(d.get("name", "")).strip()
        if not name or SalaryComponent.objects.filter(name__iexact=name).exists():
            raise serializers.ValidationError({"name": "Enter a unique component name."})
        if d.get("kind") not in ("earning", "deduction") or d.get("calc", "fixed") not in ("fixed", "percent_basic"):
            raise serializers.ValidationError({"kind": "Choose earning or deduction, and fixed or percent_basic."})
        c = SalaryComponent.objects.create(name=name[:80], kind=d["kind"], calc=d.get("calc", "fixed"), taxable=bool(d.get("taxable", True)))
        audit.record("payroll.component_created", actor=request.user, target=c)
        return Response({"id": c.pk, "name": c.name}, status=201)


# ---------------- salary structures ----------------
class StructureItemIn(serializers.Serializer):
    component = TenantPKField(SalaryComponent)
    value = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0)


class StructureIn(serializers.Serializer):
    user = serializers.IntegerField()
    basic_salary = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    effective_from = serializers.DateField()
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    items = StructureItemIn(many=True, required=False, default=list)


def items_out(owner, basic):
    """Components with the money each one is worth on this basic salary."""
    return [{"component_id": i.component_id, "component": i.component.name, "kind": i.component.kind, "calc": i.component.calc, "value": i.value,
             "amount": (basic * i.value / 100).quantize(Decimal("0.01")) if i.component.calc == SalaryComponent.Calc.PERCENT_BASIC else i.value}
            for i in owner.items.select_related("component")]


def structure_out(st: SalaryStructure):
    return {"id": st.pk, "user": st.user_id, "name": st.user.full_name, "basic_salary": st.basic_salary, "effective_from": st.effective_from, "note": st.note,
            "template": st.template_id, "structure_name": st.template.name if st.template_id else "", "items": items_out(st, st.basic_salary)}


class StructuresView(Base, APIView):
    required_permissions = {"GET": "payroll.view", "POST": "payroll.manage"}

    def get(self, request):
        qs = SalaryStructure.objects.select_related("user", "template").prefetch_related("items__component")
        if request.user.is_branch_scoped:
            qs = qs.filter(user__branch_id=request.user.branch_id)
        if request.query_params.get("user"):
            qs = qs.filter(user_id=request.query_params["user"])
        return Response([structure_out(s) for s in qs[:200]])

    def post(self, request):
        s = StructureIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        target = get_object_or_404(user_scope(request.user), pk=d["user"])
        st = services.set_structure(target=target, basic=d["basic_salary"], items=d["items"], effective_from=d["effective_from"], actor=request.user, note=d["note"])
        return Response(structure_out(st), status=201)


# ---------------- named salary structures and who is assigned to them ----------------
class TemplateIn(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    description = serializers.CharField(max_length=200, required=False, allow_blank=True)
    basic_salary = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    branch = TenantPKField(Branch, required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)
    items = StructureItemIn(many=True, required=False)


class AssignIn(serializers.Serializer):
    users = serializers.ListField(child=serializers.IntegerField(), allow_empty=False, max_length=200)
    effective_from = serializers.DateField()
    note = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


def visible_templates(actor):
    """A branch manager sees pharmacy-wide structures and their own branch's."""
    qs = SalaryTemplate.objects.select_related("branch")
    return qs.filter(Q(branch__isnull=True) | Q(branch_id=actor.branch_id)) if actor.is_branch_scoped else qs


def salary_staff(actor):
    """Who the actor may put on a structure. Nobody sets their own pay unless they can also approve payroll."""
    qs = user_scope(actor).filter(is_active=True)
    return qs if actor.has_tenant_perm("payroll.approve") else qs.exclude(pk=actor.pk)


def current_assignments(actor):
    """user id -> the salary version in force today."""
    from django.utils import timezone
    qs = SalaryStructure.objects.filter(effective_from__lte=timezone.localdate(), user__in=user_scope(actor)).select_related("template").order_by("user_id", "-effective_from")
    out = {}
    for st in qs:
        out.setdefault(st.user_id, st)
    return out


def can_edit(actor, template):
    return actor.has_tenant_perm("payroll.structure") and (not actor.is_branch_scoped or template.branch_id == actor.branch_id)


def template_out(t: SalaryTemplate, actor, current):
    return {"id": t.pk, "name": t.name, "description": t.description, "branch": t.branch_id, "branch_name": t.branch.name if t.branch_id else "",
            "basic_salary": t.basic_salary, "is_active": t.is_active, "can_edit": can_edit(actor, t),
            "assigned": sum(1 for s in current.values() if s.template_id == t.pk), "items": items_out(t, t.basic_salary)}


class TemplatesView(Base, APIView):
    required_permissions = {"GET": "payroll.view", "POST": "payroll.structure"}

    def get(self, request):
        current = current_assignments(request.user)
        return Response([template_out(t, request.user, current) for t in visible_templates(request.user)])

    def post(self, request):
        s = TemplateIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        items = d.pop("items", [])
        if request.user.is_branch_scoped:
            d["branch"] = request.user.branch  # a branch manager's structures belong to their branch
        t = services.save_template(template=SalaryTemplate(created_by=request.user, **d), items=items, actor=request.user)
        return Response(template_out(t, request.user, {}), status=201)


class TemplateDetailView(Base, APIView):
    required_permission = "payroll.structure"

    def patch(self, request, pk):
        t = get_object_or_404(visible_templates(request.user), pk=pk)
        if not can_edit(request.user, t):
            raise PermissionDenied("Only a pharmacy-wide role can change this structure.")
        s = TemplateIn(data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        d = dict(s.validated_data)
        items = d.pop("items", None)
        if request.user.is_branch_scoped:
            d.pop("branch", None)
        for k, v in d.items():
            setattr(t, k, v)
        t = services.save_template(template=t, items=items, actor=request.user)
        return Response(template_out(t, request.user, current_assignments(request.user)))


class TemplateStaffView(Base, APIView):
    """The people who can be assigned to a structure, and what each is on today."""
    required_permission = "payroll.structure"

    def get(self, request, pk):
        t = get_object_or_404(visible_templates(request.user), pk=pk)
        current = current_assignments(request.user)
        staff = salary_staff(request.user).select_related("role", "branch").order_by("full_name")
        if t.branch_id:
            staff = staff.filter(branch_id=t.branch_id)
        return Response([{"id": u.pk, "name": u.full_name, "role": u.role.name if u.role_id else "", "branch_name": u.branch.name if u.branch_id else "",
                          "assigned_here": u.pk in current and current[u.pk].template_id == t.pk,
                          "current": ((current[u.pk].template.name if current[u.pk].template_id else "Individual salary") if u.pk in current else "")} for u in staff])


class TemplateAssignView(Base, APIView):
    required_permission = "payroll.structure"

    def post(self, request, pk):
        t = get_object_or_404(visible_templates(request.user), pk=pk)
        s = AssignIn(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        allowed = salary_staff(request.user)
        if t.branch_id:
            allowed = allowed.filter(branch_id=t.branch_id)
        ids = set(d["users"])
        targets = list(allowed.filter(pk__in=ids))
        if len(targets) != len(ids):
            raise serializers.ValidationError({"users": "Some of the chosen people cannot be assigned to this structure."})
        made = services.assign_template(template=t, targets=targets, effective_from=d["effective_from"], actor=request.user, note=d["note"])
        return Response({"assigned": len(made)}, status=201)


# ---------------- adjustments and advances ----------------
class AdjustmentsView(Base, APIView):
    required_permissions = {"GET": "payroll.view", "POST": "payroll.manage"}

    def get(self, request):
        qs = PayrollAdjustment.objects.select_related("user")
        if request.user.is_branch_scoped:
            qs = qs.filter(user__branch_id=request.user.branch_id)
        if request.query_params.get("period"):
            qs = qs.filter(period=request.query_params["period"])
        return Response([{"id": a.pk, "user": a.user_id, "name": a.user.full_name, "period": a.period, "kind": a.kind, "amount": a.amount, "note": a.note, "applied": a.applied_run_id is not None} for a in qs[:200]])

    def post(self, request):
        d = request.data
        target = get_object_or_404(user_scope(request.user), pk=d.get("user"))
        services.period_bounds(str(d.get("period", "")))
        amount = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("0.01")).run_validation(d.get("amount"))
        if d.get("kind") not in ("bonus", "commission", "overtime", "deduction") or not str(d.get("note", "")).strip():
            raise serializers.ValidationError({"detail": "Choose a kind and enter a note."})
        if PayrollRun.objects.filter(period=d["period"]).exclude(status="cancelled").exclude(status="draft").exists():
            raise serializers.ValidationError({"period": "This period's payroll is already submitted or approved."})
        a = PayrollAdjustment.objects.create(user=target, period=d["period"], kind=d["kind"], amount=amount, taxable=bool(d.get("taxable", True)), note=str(d["note"])[:200], created_by=request.user)
        audit.record("payroll.adjustment_added", actor=request.user, target=a, user=target.pk, period=a.period)
        return Response({"id": a.pk}, status=201)


class AdvancesView(Base, APIView):
    required_permissions = {"GET": "payroll.view", "POST": "payroll.approve"}  # cash leaves the business: approver-level

    def get(self, request):
        qs = SalaryAdvance.objects.select_related("user")
        if request.user.is_branch_scoped:
            qs = qs.filter(user__branch_id=request.user.branch_id)
        return Response([{"id": a.pk, "user": a.user_id, "name": a.user.full_name, "amount": a.amount, "balance": a.balance, "monthly_recovery": a.monthly_recovery, "status": a.status} for a in qs[:200]])

    def post(self, request):
        d = request.data
        target = get_object_or_404(user_scope(request.user), pk=d.get("user"))
        dec = lambda k: serializers.DecimalField(max_digits=14, decimal_places=2).run_validation(d.get(k))  # noqa: E731
        a = services.grant_advance(target=target, amount=dec("amount"), monthly_recovery=dec("monthly_recovery"), method=str(d.get("method", "")), reference=str(d.get("reference", "")), actor=request.user)
        return Response({"id": a.pk, "balance": a.balance}, status=201)


# ---------------- runs ----------------
class RunsView(Base, APIView):
    required_permissions = {"GET": "payroll.view", "POST": "payroll.manage"}

    def get(self, request):
        pg = PageNumberPagination()
        qs = PayrollRun.objects.all()
        return pg.get_paginated_response([run_out(r, request.user) for r in pg.paginate_queryset(qs, request)])

    def post(self, request):
        if request.user.is_branch_scoped:
            raise PermissionDenied("Payroll runs are created by pharmacy-level payroll staff.")
        branch = get_object_or_404(Branch, pk=request.data["branch"]) if request.data.get("branch") else None
        r = services.create_run(period=str(request.data.get("period", "")), branch=branch, actor=request.user, note=str(request.data.get("note", "")))
        return Response(run_out(r, request.user, True), status=201)


class RunDetailView(Base, APIView):
    required_permission = "payroll.view"

    def get(self, request, pk):
        return Response(run_out(get_object_or_404(PayrollRun, pk=pk), request.user, True))


class RunActionView(Base, APIView):
    required_permission = "payroll.manage"
    action = None

    def post(self, request, pk):
        run = get_object_or_404(PayrollRun, pk=pk)
        fn = {"recalculate": services.recalculate, "submit": services.submit, "cancel": services.cancel, "approve": services.approve}[self.action]
        return Response(run_out(fn(run.pk, actor=request.user), request.user, True))


def _action(name, perm):
    return type(f"Run{name.title()}", (RunActionView,), {"action": name, "required_permission": perm})


RunRecalculate, RunSubmit, RunCancel = _action("recalculate", "payroll.manage"), _action("submit", "payroll.manage"), _action("cancel", "payroll.manage")
RunApprove = _action("approve", "payroll.approve")


class PayLineView(Base, APIView):
    required_permission = "payroll.manage"

    def post(self, request, pk):
        line = get_object_or_404(PayrollLine, pk=pk)
        amount = serializers.DecimalField(max_digits=14, decimal_places=2).run_validation(request.data.get("amount", line.net - line.paid_amount))
        p = services.pay_line(line.pk, amount=amount, method=str(request.data.get("method", "")), reference=str(request.data.get("reference", "")), actor=request.user)
        line.refresh_from_db()
        return Response({"payment": p.pk, "line": line_out(line)}, status=201)


def _pdf(data):
    r = HttpResponse(services.render_payslip_pdf(data), content_type="application/pdf")
    r["Content-Disposition"] = f'attachment; filename="{data["reference"]}.pdf"'
    r["X-Content-Type-Options"] = "nosniff"
    r["Cache-Control"] = "private, no-store"
    return r


class PayslipView(Base, APIView):
    required_permission = "payroll.view"
    pdf = False

    def get(self, request, pk):
        line = get_object_or_404(visible_lines(request.user).exclude(run__status__in=["draft", "cancelled"]), pk=pk)
        audit.record("payroll.payslip_viewed", actor=request.user, target=line, user=line.user_id, request=request)
        d = services.payslip_data(line)
        return _pdf(d) if self.pdf else Response(d)


class PayslipPdfView(PayslipView):
    pdf = True


# ---------------- employee self-service: ONLY the caller's own pay ----------------
class IsStaff(IsAuthenticatedAndSettled):
    def has_permission(self, request, view):
        u = request.user
        return super().has_permission(request, view) and not u.is_platform_admin and bool(u.role_id and u.role.code != "customer")


class MySalaryView(TenantContextMixin, APIView):
    """Everything about the signed-in person's own pay: structure, history, payments and advances."""
    permission_classes = [IsStaff]

    def get(self, request):
        from django.utils import timezone
        st = services.structure_on(request.user, timezone.localdate())
        mine = SalaryStructure.objects.filter(user=request.user).select_related("template").prefetch_related("items__component")
        payments = SalaryPayment.objects.filter(line__user=request.user).select_related("line__run").order_by("-created_at", "-pk")
        upcoming = mine.filter(effective_from__gt=timezone.localdate()).order_by("effective_from").first()
        return Response({
            "current": structure_out(st) if st else None,
            "upcoming": structure_out(upcoming) if upcoming else None,
            "history": [structure_out(x) for x in mine],
            "payments": [{"id": x.pk, "line": x.line_id, "period": x.line.run.period, "amount": x.amount, "method": x.method, "reference": x.reference,
                          "date": x.created_at, "net": x.line.net} for x in payments],
            "total_paid": sum((x.amount for x in payments), Decimal("0.00")),
            "advances": [{"id": a.pk, "amount": a.amount, "balance": a.balance, "monthly_recovery": a.monthly_recovery, "status": a.status,
                          "method": a.method, "reference": a.reference, "date": a.created_at} for a in SalaryAdvance.objects.filter(user=request.user).order_by("-created_at")],
        })


class MyPayslipsView(TenantContextMixin, APIView):
    permission_classes = [IsStaff]

    def get(self, request):
        lines = PayrollLine.objects.filter(user=request.user, run__status__in=["approved", "paid"]).select_related("run", "user")
        return Response([{"id": l.pk, "period": l.run.period, "net": l.net, "paid": l.paid_amount, "status": "paid" if l.paid_amount == l.net else "pending"} for l in lines])


class MyPayslipView(TenantContextMixin, APIView):
    permission_classes = [IsStaff]
    pdf = False

    def get(self, request, pk):
        line = get_object_or_404(PayrollLine.objects.select_related("run", "user", "branch"), pk=pk, user=request.user, run__status__in=["approved", "paid"])
        d = services.payslip_data(line)
        return _pdf(d) if self.pdf else Response(d)


class MyPayslipPdfView(MyPayslipView):
    pdf = True
