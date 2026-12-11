import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { DataTable, FormModal, StatusBadge, errorMessage, useToast } from "../../components/ui";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";

interface Staff { id: number; email: string; full_name: string; role: string; role_name: string; is_active: boolean; invited: boolean }
const ROLES: [string, string][] = [["super_admin", "Super Administrator"], ["platform_admin", "Platform Administrator"], ["support", "Support Administrator"], ["finance", "Finance Administrator"]];
const ABOUT: Record<string, string> = { super_admin: "Everything, including staff, withdrawals and permanent deletion.", platform_admin: "Companies, plans, records and analytics. No withdrawals or staff changes.", support: "Read-only view of companies, plans, records, audit and analytics.", finance: "Billing, corrections and withdrawals. Read-only elsewhere." };

export default function PlatformStaff() {
  const { user } = useAuth(); const qc = useQueryClient(); const toast = useToast();
  const [form, setForm] = useState<Staff | "new" | null>(null);
  const q = useQuery({ queryKey: ["platform-staff"], queryFn: () => api<Staff[]>("/platform/staff/") });
  const refresh = () => qc.invalidateQueries({ queryKey: ["platform-staff"] });
  const patch = (s: Staff, body: object, ok: string) => api(`/platform/staff/${s.id}/`, { method: "PATCH", body }).then(() => { refresh(); toast(ok); }).catch((e) => toast(errorMessage(e), "error"));
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3"><div><h1 className="page-title">Platform staff</h1><p className="text-sm text-muted">The people who run the platform and what each may do. Changes take effect at once and sign the person out.</p></div>
        <button className="btn btn-primary" onClick={() => setForm("new")}><Plus size={16} aria-hidden />Add staff</button></div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">{ROLES.map(([k, l]) => <div key={k} className="card p-4 text-sm"><b>{l}</b><p className="mt-1 text-muted">{ABOUT[k]}</p></div>)}</div>
      <DataTable rows={q.data} loading={q.isLoading} rowKey={(s) => s.id} empty="No staff." columns={[
        { key: "n", header: "Name", render: (s) => <b>{s.full_name}{s.id === user?.id ? " (you)" : ""}</b> }, { key: "e", header: "Email", render: (s) => s.email },
        { key: "r", header: "Role", render: (s) => s.role_name }, { key: "s", header: "Status", render: (s) => <StatusBadge status={!s.is_active ? "inactive" : s.invited ? "invited" : "active"} /> },
        { key: "a", header: "", render: (s) => s.id === user?.id ? null : <div className="flex gap-2"><button className="btn btn-outline btn-sm" onClick={() => setForm(s)}>Change role</button>
          <button className="btn btn-outline btn-sm" onClick={() => patch(s, { is_active: !s.is_active }, s.is_active ? "Access removed." : "Access restored.")}>{s.is_active ? "Deactivate" : "Reactivate"}</button></div> }]} />
      {form && <FormModal title={form === "new" ? "Add platform staff" : `Change role: ${form.full_name}`} onClose={() => setForm(null)} description={form === "new" ? "They receive an email to set their password." : undefined}
        fields={[...(form === "new" ? [{ name: "full_name", label: "Full name" }, { name: "email", label: "Email", type: "email" as const }] : []), { name: "role", label: "Role", type: "select" as const, options: ROLES, defaultValue: form === "new" ? "support" : form.role }]}
        onSubmit={async (v) => { if (form === "new") await api("/platform/staff/", { method: "POST", body: v }); else await api(`/platform/staff/${form.id}/`, { method: "PATCH", body: { role: v.role } }); refresh(); toast("Saved."); }} />}
    </div>
  );
}
