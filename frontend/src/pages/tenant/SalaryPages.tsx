/** Named salary structures (create, then assign staff) and each person's own "My salary" page. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Download, Pencil, Users } from "lucide-react";
import { useState, type FormEvent } from "react";
import { DataTable, EmptyState, ErrorState, Loading, Modal, PageHeader, Spinner, StatCard, StatusBadge, errorMessage, useToast } from "../../components/ui";
import type { ApiPage } from "../../components/ui/ServerTable";
import { api, openProtectedFile } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { day, money, words } from "../../lib/format";

export interface SalaryItem { component_id: number; component: string; kind: "earning" | "deduction"; calc: "fixed" | "percent_basic"; value: string; amount: string }
export interface Template { id: number; name: string; description: string; branch: number | null; branch_name: string; basic_salary: string; is_active: boolean; can_edit: boolean; assigned: number; items: SalaryItem[] }
interface Component { id: number; name: string; kind: string; calc: string; is_active: boolean }
interface Assignee { id: number; name: string; role: string; branch_name: string; current: string; assigned_here: boolean }

export const itemText = (i: SalaryItem) => `${i.component} ${i.calc === "percent_basic" ? `${Number(i.value)}%` : money(i.value)}${i.kind === "deduction" ? " (deduction)" : ""}`;

/** Create or edit a structure: basic salary plus the earnings and deductions that go with it. */
export function StructureEditor({ template, onClose, onSaved }: { template: Template | null; onClose: () => void; onSaved: (text: string) => void }) {
  const { user, can } = useAuth();
  const chooseBranch = !user?.branch && can("branch.view");
  const components = useQuery({ queryKey: ["pr-components"], queryFn: () => api<Component[]>("/payroll/components/") });
  const branches = useQuery({ queryKey: ["branches", "options"], queryFn: () => api<ApiPage<{ id: number; name: string }>>("/branches/?page_size=200"), enabled: chooseBranch });
  const [form, setForm] = useState({ name: template?.name ?? "", description: template?.description ?? "", basic: template?.basic_salary ?? "", branch: String(template?.branch ?? ""), active: template?.is_active ?? true });
  const [values, setValues] = useState<Record<number, string>>(() => Object.fromEntries((template?.items ?? []).map((i) => [i.component_id, i.value])));
  const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const usable = (components.data ?? []).filter((c) => c.is_active);
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const toggle = (id: number, on: boolean) => setValues((v) => { const next = { ...v }; if (on) next[id] = next[id] ?? ""; else delete next[id]; return next; });
  const save = async (e: FormEvent) => {
    e.preventDefault(); setError("");
    const missing = usable.find((c) => c.id in values && values[c.id] === "");
    if (missing) { setError(`Enter a value for ${missing.name}, or untick it.`); return; }
    setBusy(true);
    const body = { name: form.name.trim(), description: form.description.trim(), basic_salary: form.basic, is_active: form.active,
      ...(chooseBranch ? { branch: form.branch ? Number(form.branch) : null } : {}),
      items: usable.filter((c) => c.id in values).map((c) => ({ component: c.id, value: values[c.id] })) };
    try {
      await api(template ? `/payroll/templates/${template.id}/` : "/payroll/templates/", { method: template ? "PATCH" : "POST", body });
      onSaved(template ? "Salary structure updated." : "Salary structure created. You can now assign staff to it.");
      onClose();
    } catch (err) { setError(errorMessage(err)); setBusy(false); }
  };
  return (
    <Modal title={template ? `Edit ${template.name}` : "New salary structure"} size="lg" onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
        {error && <p role="alert" className="alert alert-error">{error}</p>}
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="field-label">Structure name<input className="mt-1.5 w-full" required maxLength={80} value={form.name} placeholder="Enter your structure name" onChange={(e) => set({ name: e.target.value })} /></label>
          <label className="field-label">Basic monthly salary<input className="mt-1.5 w-full" type="number" required min={0} step="0.01" value={form.basic} placeholder="Enter your basic monthly salary" onChange={(e) => set({ basic: e.target.value })} /></label>
          <label className="field-label sm:col-span-2">Description (optional)<input className="mt-1.5 w-full" maxLength={200} value={form.description} placeholder="Enter your description" onChange={(e) => set({ description: e.target.value })} /></label>
          {chooseBranch && <label className="field-label">Branch<select className="mt-1.5 w-full" value={form.branch} onChange={(e) => set({ branch: e.target.value })}><option value="">All branches</option>{branches.data?.results.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></label>}
        </div>
        <fieldset className="space-y-2">
          <legend className="field-label">Allowances and deductions</legend>
          {components.isLoading ? <Loading rows={2} /> : !usable.length ? <p className="text-sm text-muted">No salary components yet, so this structure is the basic salary only.</p> : usable.map((c) => (
            <div key={c.id} className="flex flex-wrap items-center gap-3">
              <label className="flex min-w-48 flex-1 items-center gap-2 text-sm"><input type="checkbox" checked={c.id in values} onChange={(e) => toggle(c.id, e.target.checked)} />{c.name}<span className="text-xs text-muted">{c.kind === "deduction" ? "deduction" : "earning"}</span></label>
              {c.id in values && <input type="number" min={0} max={c.calc === "percent_basic" ? 100 : undefined} step="0.01" className="w-44" aria-label={`${c.name} value`} placeholder={c.calc === "percent_basic" ? "Enter your percent" : "Enter your amount"} value={values[c.id]} onChange={(e) => setValues((v) => ({ ...v, [c.id]: e.target.value }))} />}
            </div>))}
        </fieldset>
        {template && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.active} onChange={(e) => set({ active: e.target.checked })} />Active (can be assigned to staff)</label>}
        {template && template.assigned > 0 && <p className="text-xs text-muted">Changes do not alter the salary of people already assigned. Assign them again from a later date to apply them.</p>}
        <div className="flex justify-end gap-2"><button type="button" className="btn btn-outline" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={busy}>{busy ? <Spinner /> : <Check size={16} aria-hidden />}Save structure</button></div>
      </form>
    </Modal>
  );
}

export function AssignStaff({ template, onClose, onSaved }: { template: Template; onClose: () => void; onSaved: (text: string) => void }) {
  const staff = useQuery({ queryKey: ["pr-assignees", template.id], queryFn: () => api<Assignee[]>(`/payroll/templates/${template.id}/staff/`) });
  const [chosen, setChosen] = useState<number[]>([]); const [term, setTerm] = useState("");
  const [from, setFrom] = useState(new Date().toISOString().slice(0, 10)); const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false); const [error, setError] = useState("");
  const shown = (staff.data ?? []).filter((s) => `${s.name} ${s.role} ${s.branch_name}`.toLowerCase().includes(term.trim().toLowerCase()));
  const save = async (e: FormEvent) => {
    e.preventDefault(); setError("");
    if (!chosen.length) { setError("Choose at least one staff member."); return; }
    setBusy(true);
    try {
      await api(`/payroll/templates/${template.id}/assign/`, { method: "POST", body: { users: chosen, effective_from: from, note } });
      onSaved(`${chosen.length} staff assigned to ${template.name}.`); onClose();
    } catch (err) { setError(errorMessage(err)); setBusy(false); }
  };
  return (
    <Modal title={`Assign staff to ${template.name}`} size="lg" onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
        {error && <p role="alert" className="alert alert-error">{error}</p>}
        <p className="text-sm text-muted">{money(template.basic_salary)} basic per month{template.items.length ? ` · ${template.items.map(itemText).join(", ")}` : ""}</p>
        <input type="search" aria-label="Search staff" className="w-full" value={term} placeholder="Enter your staff name or role" onChange={(e) => setTerm(e.target.value)} />
        {staff.isLoading ? <Loading rows={3} /> : staff.isError ? <p role="alert" className="alert alert-error">{errorMessage(staff.error)}</p> : !shown.length ? <p className="py-4 text-center text-sm text-muted">No staff to show.</p> : (
          <ul aria-label="Staff" className="max-h-64 divide-y divide-line overflow-y-auto rounded-xl border border-line">
            {shown.map((s) => (
              <li key={s.id}><label className="flex items-center gap-3 px-3 py-2 text-sm">
                <input type="checkbox" checked={chosen.includes(s.id)} onChange={(e) => setChosen((c) => e.target.checked ? [...c, s.id] : c.filter((x) => x !== s.id))} />
                <span className="min-w-0 flex-1"><b className="block">{s.name}</b><span className="text-xs text-muted">{[s.role, s.branch_name].filter(Boolean).join(" · ")}</span></span>
                <span className={`badge ${s.assigned_here ? "badge-success" : "badge-neutral"}`}>{s.current || "No salary yet"}</span>
              </label></li>))}
          </ul>)}
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="field-label">Effective date<input type="date" required className="mt-1.5 w-full" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label className="field-label">Note (optional)<input className="mt-1.5 w-full" maxLength={200} value={note} placeholder="Enter your note" onChange={(e) => setNote(e.target.value)} /></label>
        </div>
        <div className="flex justify-end gap-2"><button type="button" className="btn btn-outline" onClick={onClose}>Cancel</button><button className="btn btn-primary" disabled={busy}>{busy ? <Spinner /> : <Users size={16} aria-hidden />}Assign {chosen.length || ""} staff</button></div>
      </form>
    </Modal>
  );
}

export function StructuresTab({ onEdit }: { onEdit: (t: Template) => void }) {
  const { can } = useAuth(); const qc = useQueryClient(); const toast = useToast();
  const [assigning, setAssigning] = useState<Template | null>(null);
  const assign = can("payroll.structure");
  const list = useQuery({ queryKey: ["pr-templates"], queryFn: () => api<Template[]>("/payroll/templates/") });
  return (
    <>
      <DataTable<Template> rows={list.data} loading={list.isLoading} rowKey={(t) => t.id} search={(t) => t.name} empty="No salary structures yet."
        columns={[
          { key: "name", header: "Structure", render: (t) => <><b>{t.name}</b>{!t.is_active && <span className="badge badge-neutral ml-2">Inactive</span>}{t.description && <span className="block text-xs text-muted">{t.description}</span>}</> },
          { key: "branch", header: "Branch", render: (t) => t.branch_name || "All branches" },
          { key: "basic", header: "Basic salary", align: "right", render: (t) => money(t.basic_salary), sort: (t) => Number(t.basic_salary) },
          { key: "items", header: "Allowances and deductions", render: (t) => t.items.map(itemText).join(", ") || "None" },
          { key: "assigned", header: "Staff", align: "center", render: (t) => t.assigned },
          ...(assign ? [{ key: "actions", header: "Actions", align: "right" as const, render: (t: Template) => <span className="inline-flex gap-1.5">
            {t.is_active && <button className="btn-link" onClick={() => setAssigning(t)}><Users size={13} aria-hidden />Assign staff</button>}
            {t.can_edit && <button className="btn-link" onClick={() => onEdit(t)}><Pencil size={13} aria-hidden />Edit</button>}</span> }] : []),
        ]} />
      {assigning && <AssignStaff template={assigning} onClose={() => setAssigning(null)} onSaved={(t) => { toast(t); void qc.invalidateQueries({ predicate: (q) => String(q.queryKey[0]).startsWith("pr-") }); }} />}
    </>
  );
}

// ---------------- the signed-in person's own salary ----------------
interface Version { id: number; basic_salary: string; effective_from: string; note: string; structure_name: string; items: SalaryItem[] }
interface Payment { id: number; line: number; period: string; amount: string; method: string; reference: string; date: string; net: string }
interface Advance { id: number; amount: string; balance: string; monthly_recovery: string; status: string; method: string; reference: string; date: string }
interface MySalary { current: Version | null; upcoming: Version | null; history: Version[]; payments: Payment[]; total_paid: string; advances: Advance[] }
const structureName = (v: Version) => v.structure_name || "Individual salary";

export function MySalaryPage() {
  const toast = useToast();
  const q = useQuery({ queryKey: ["my-salary"], queryFn: () => api<MySalary>("/hr/me/salary/") });
  const slips = useQuery({ queryKey: ["my-slips"], queryFn: () => api<{ id: number; period: string; net: string; paid: string; status: string }[]>("/hr/me/payslips/") });
  const payslip = (line: number) => openProtectedFile(`/hr/me/payslips/${line}/pdf/`).catch((e) => toast(errorMessage(e), "error"));
  const slipButton = (line: number) => <button className="btn-link" onClick={() => payslip(line)}><Download size={13} aria-hidden />Payslip</button>;
  const s = q.data;
  return (
    <div className="space-y-6">
      <PageHeader title="My salary" subtitle="Your salary structure and every salary payment made to you. Only you can see this page." />
      {q.isError ? <ErrorState onRetry={() => void q.refetch()}>{errorMessage(q.error)}</ErrorState> : !s ? <Loading /> : <>
        <div className="grid gap-4 sm:grid-cols-3">
          <StatCard label="Salary structure" value={s.current ? structureName(s.current) : "Not assigned"} hint={s.current ? `Since ${day(s.current.effective_from)}` : undefined} />
          <StatCard label="Basic monthly salary" value={s.current ? money(s.current.basic_salary) : "—"} />
          <StatCard label="Total paid to you" value={money(s.total_paid)} hint={`${s.payments.length} payment${s.payments.length === 1 ? "" : "s"}`} />
        </div>
        {s.upcoming && <p className="alert alert-info">From {day(s.upcoming.effective_from)} your salary changes to {structureName(s.upcoming)}, {money(s.upcoming.basic_salary)} basic.</p>}
        <section className="space-y-2"><h2 className="section-title">What your salary is made of</h2>
          {!s.current ? <EmptyState>You have not been assigned a salary structure yet.</EmptyState> : <div className="table-wrap"><table className="table">
            <thead><tr><th>Item</th><th>Type</th><th className="text-right">Monthly amount</th></tr></thead>
            <tbody>
              <tr><td><b>Basic salary</b></td><td>Earning</td><td className="text-right">{money(s.current.basic_salary)}</td></tr>
              {s.current.items.map((i) => <tr key={i.component_id}><td>{i.component}{i.calc === "percent_basic" && <span className="text-xs text-muted"> ({Number(i.value)}% of basic)</span>}</td><td className="capitalize">{i.kind}</td><td className="text-right">{money(i.amount)}</td></tr>)}
            </tbody></table></div>}
          {s.current && <p className="text-xs text-muted">Tax, pension, bonuses and advance recoveries are worked out each month and shown on your payslip.</p>}
        </section>
        <section className="space-y-2"><h2 className="section-title">Salary payments</h2>
          <DataTable<Payment> rows={s.payments} rowKey={(p) => p.id} pageSize={10} search={(p) => `${p.period} ${p.reference} ${words(p.method)}`} empty="No salary payments have been recorded yet."
            columns={[{ key: "date", header: "Paid on", render: (p) => day(p.date), sort: (p) => p.date }, { key: "period", header: "For month", render: (p) => <b>{p.period}</b> }, { key: "amount", header: "Amount", align: "right", render: (p) => <b>{money(p.amount)}</b>, sort: (p) => Number(p.amount) }, { key: "method", header: "Method", render: (p) => <span className="capitalize">{words(p.method)}</span> }, { key: "reference", header: "Reference", render: (p) => p.reference }, { key: "actions", header: "Actions", align: "right", render: (p) => slipButton(p.line) }]} />
        </section>
        <section className="space-y-2"><h2 className="section-title">Salary slips</h2>
          <DataTable rows={slips.data} loading={slips.isLoading} rowKey={(x) => x.id} pageSize={6} empty="No salary slips yet."
            columns={[{ key: "period", header: "Month", render: (x) => <b>{x.period}</b> }, { key: "net", header: "Net pay", align: "right", render: (x) => money(x.net) }, { key: "paid", header: "Paid", align: "right", render: (x) => money(x.paid) }, { key: "status", header: "Status", render: (x) => <StatusBadge status={x.status} /> }, { key: "actions", header: "Actions", align: "right", render: (x) => slipButton(x.id) }]} />
        </section>
        {s.advances.length > 0 && <section className="space-y-2"><h2 className="section-title">Salary advances</h2>
          <DataTable<Advance> rows={s.advances} rowKey={(a) => a.id} pageSize={6}
            columns={[{ key: "date", header: "Given on", render: (a) => day(a.date) }, { key: "amount", header: "Amount", align: "right", render: (a) => money(a.amount) }, { key: "recovery", header: "Recovered monthly", align: "right", render: (a) => money(a.monthly_recovery) }, { key: "balance", header: "Still owed", align: "right", render: (a) => <b>{money(a.balance)}</b> }, { key: "status", header: "Status", render: (a) => <StatusBadge status={a.status} /> }]} />
        </section>}
        {s.history.length > 0 && <section className="space-y-2"><h2 className="section-title">Salary history</h2>
          <DataTable<Version> rows={s.history} rowKey={(v) => v.id} pageSize={6}
            columns={[{ key: "from", header: "Effective from", render: (v) => day(v.effective_from) }, { key: "structure", header: "Structure", render: (v) => <b>{structureName(v)}</b> }, { key: "basic", header: "Basic salary", align: "right", render: (v) => money(v.basic_salary) }, { key: "items", header: "Allowances and deductions", render: (v) => v.items.map(itemText).join(", ") || "None" }]} />
        </section>}
      </>}
    </div>
  );
}
