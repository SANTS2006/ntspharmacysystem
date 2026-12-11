import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { DataTable, FormModal, Tabs, errorMessage, usePrompt, useToast } from "../../components/ui";
import { api } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { dateTime } from "../../lib/format";

interface Rec { module: string; id: number; tenant: string; label: string; removed: boolean; values: Record<string, string | number> }
interface Gone { module: string; record_id: number; label: string; tenant: string; action: string; reason: string; by: string; at: string; can_restore: boolean }
const MODULES: [string, string][] = [["branches", "Branches"], ["suppliers", "Suppliers"], ["medicines", "Medicines"], ["staff", "Staff"]];

/** Platform-wide record management. Removing switches a record off and keeps its data; money records are never edited here. */
export default function DataManagement() {
  const { can } = useAuth(); const qc = useQueryClient(); const toast = useToast(); const prompt = usePrompt();
  const [module, setModule] = useState("branches"); const [q, setQ] = useState(""); const [state, setState] = useState("active"); const [edit, setEdit] = useState<Rec | null>(null); const [tab, setTab] = useState("records");
  const list = useQuery({ queryKey: ["records", module, q, state], queryFn: () => api<Rec[]>(`/platform/records/?module=${module}&q=${encodeURIComponent(q)}&state=${state}`), enabled: tab === "records" });
  const gone = useQuery({ queryKey: ["records-removed"], queryFn: () => api<Gone[]>("/platform/records/removed/"), enabled: tab === "removed" });
  const refresh = () => { qc.invalidateQueries({ queryKey: ["records"] }); qc.invalidateQueries({ queryKey: ["records-removed"] }); };
  const change = async (m: string, id: number, label: string, what: "delete" | "restore") => {
    const v = await prompt({ title: `${what === "delete" ? "Remove" : "Restore"} ${label}?`, message: what === "delete" ? "It is switched off and hidden from the pharmacy. Nothing is destroyed." : "It is switched back on.", confirmLabel: what === "delete" ? "Remove" : "Restore", danger: what === "delete", fields: [{ name: "reason", label: "Reason", type: "textarea", required: true }] });
    if (v) api(`/platform/records/${m}/${id}/${what}/`, { method: "POST", body: v }).then(() => { refresh(); toast("Done."); }).catch((e) => toast(errorMessage(e), "error"));
  };
  return (
    <div className="space-y-5">
      <div><h1 className="page-title">Data management</h1><p className="text-sm text-muted">Find and correct records across pharmacies. Every change needs a reason and is kept in the history. Payments, invoices and sales are not editable here.</p></div>
      <Tabs value={tab} onChange={setTab} tabs={[["records", "Records"], ["removed", "Removed records"]]} />
      {tab === "records" ? <>
        <div className="flex flex-wrap gap-2">
          <select aria-label="Record type" value={module} onChange={(e) => setModule(e.target.value)}>{MODULES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
          <select aria-label="State" value={state} onChange={(e) => setState(e.target.value)}><option value="active">Active</option><option value="removed">Removed</option><option value="all">All</option></select>
          <input aria-label="Search" placeholder="Search by name" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <DataTable rows={list.data} loading={list.isLoading} rowKey={(r) => `${r.module}${r.id}`} empty="No records." columns={[
          { key: "t", header: "Pharmacy", render: (r) => r.tenant }, { key: "l", header: "Name", render: (r) => <b>{r.label}</b> },
          { key: "s", header: "State", render: (r) => (r.removed ? "Removed" : "Active") },
          { key: "a", header: "", render: (r) => <div className="flex gap-2">
            {can("records.edit") && <button className="btn btn-outline btn-sm" onClick={() => setEdit(r)}>Edit</button>}
            {!r.removed && can("records.delete") && <button className="btn btn-outline btn-sm btn-link-danger" onClick={() => change(r.module, r.id, r.label, "delete")}>Remove</button>}
            {r.removed && can("records.restore") && <button className="btn btn-outline btn-sm" onClick={() => change(r.module, r.id, r.label, "restore")}>Restore</button>}</div> }]} />
      </> : <DataTable rows={gone.data} loading={gone.isLoading} rowKey={(r) => `${r.module}${r.record_id}${r.at}`} empty="Nothing removed yet." columns={[
        { key: "t", header: "Pharmacy", render: (r) => r.tenant }, { key: "l", header: "Record", render: (r) => `${r.label} (${r.module})` }, { key: "a", header: "Action", render: (r) => r.action },
        { key: "r", header: "Reason", render: (r) => r.reason }, { key: "b", header: "By", render: (r) => r.by }, { key: "w", header: "When", render: (r) => dateTime(r.at) },
        { key: "x", header: "", render: (r) => r.can_restore && can("records.restore") ? <button className="btn btn-outline btn-sm" onClick={() => change(r.module, r.record_id, r.label, "restore")}>Restore</button> : null }]} />}
      {edit && <FormModal title={`Edit ${edit.label}`} onClose={() => setEdit(null)} description={`Pharmacy: ${edit.tenant}`}
        fields={[...Object.entries(edit.values).map(([k, v]) => ({ name: k, label: k.replace(/_/g, " "), defaultValue: String(v ?? ""), required: false, type: k === "phone" ? ("tel" as const) : ("text" as const) })), { name: "reason", label: "Reason for the change", type: "textarea" as const }]}
        onSubmit={async (v) => { await api(`/platform/records/${edit.module}/${edit.id}/`, { method: "PATCH", body: v }); refresh(); toast("Saved."); }} />}
    </div>
  );
}
