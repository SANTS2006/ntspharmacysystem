import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { DataTable, FormModal, Modal, StatusBadge, errorMessage, useConfirm, usePrompt, useToast } from "../../components/ui";
import { api } from "../../lib/api";
import { day, money } from "../../lib/format";

export interface Plan {
  id: number; name: string; code: string; description: string; price: string; annual_price: string | null; currency: string; interval: string;
  max_branches: number; max_users: number; trial_days: number; modules?: string[]; features: string[]; status: string; subscribers: number;
}
interface Detail extends Plan {
  impact: { active_subscribers: number; historical_subscriptions: number; invoices: number; paid_invoices: number };
  revenue: string;
  price_history: { previous_price: string | null; new_price: string; new_currency: string; effective_date: string; applied: boolean; reason: string; changed_by: string; created_at: string; affected_subscribers: number }[];
}
interface Preview {
  from: string; to: string; movable: number; blocked: number; features_lost: string[]; features_gained: string[];
  limits: { branches: number[]; users: number[] };
  tenants: { pharmacy: string; blockers: string[]; current_price: string; current_currency: string; new_price: string; new_currency: string }[];
}

const BASE = "/platform/billing/plans/";
const MODULE_OPTIONS: [string, string][] = [["medicines", "Medicines and products"], ["inventory", "Inventory and stock"], ["procurement", "Suppliers and purchases"], ["prescriptions", "Prescriptions"], ["sales", "Sales, point of sale and returns"], ["accounting", "Accounting and expenses"], ["hr", "Staff management and payroll"], ["reports", "Reports and analytics"], ["audit", "Audit logs"], ["delivery", "Deliveries"], ["engagement", "Customer engagement"], ["customers", "Customer management"]];
const splitList = (s: string | undefined) => (s ?? "").split(",").map((x) => x.trim()).filter(Boolean);

export function planFields(p?: Plan) {
  return [
    { name: "name", label: "Plan name", defaultValue: p?.name }, { name: "code", label: "Plan code", defaultValue: p?.code },
    { name: "description", label: "Description", type: "textarea" as const, required: false, wide: true, defaultValue: p?.description },
    ...(p ? [] : [{ name: "price", label: "Price", type: "number" as const, min: 0, step: "0.01" },
      { name: "currency", label: "Currency", type: "select" as const, defaultValue: "SLE", options: [["SLE", "SLE (Leone)"], ["USD", "USD"]] as [string, string][] }]),
    { name: "interval", label: "Billing interval", type: "select" as const, defaultValue: p?.interval ?? "monthly", options: [["monthly", "Monthly"], ["yearly", "Yearly"]] as [string, string][] },
    { name: "annual_price", label: "Annual price (optional)", type: "number" as const, min: 0, step: "0.01", required: false, defaultValue: p?.annual_price ?? "" },
    { name: "max_branches", label: "Maximum branches", type: "number" as const, min: 1, step: "1", defaultValue: p?.max_branches ?? 1 },
    { name: "max_users", label: "Maximum users (including administrators)", type: "number" as const, min: 1, step: "1", defaultValue: p?.max_users ?? 10 },
    { name: "trial_days", label: "Free trial days", type: "number" as const, min: 0, max: 90, step: "1", defaultValue: p?.trial_days ?? 14 },
    { name: "modules", label: "Included modules (none ticked = everything)", type: "checklist" as const, required: false, defaultValue: p?.modules?.join(",") ?? "", options: MODULE_OPTIONS },
    { name: "features", label: "Features (comma separated)", required: false, wide: true, defaultValue: p?.features.join(", ") ?? "" },
  ];
}
export const planBody = (v: Record<string, string>) => ({ ...v, features: splitList(v.features), modules: splitList(v.modules), annual_price: v.annual_price === "" ? null : v.annual_price });

export default function PlanManager({ plans, loading }: { plans?: Plan[]; loading: boolean }) {
  const confirm = useConfirm(); const prompt = usePrompt(); const toast = useToast(); const qc = useQueryClient();
  const [editing, setEditing] = useState<Plan | null>(null);
  const [pricing, setPricing] = useState<Plan | null>(null);
  const [viewing, setViewing] = useState<number | null>(null);
  const refresh = () => ["plans-admin", "revenue", "plan-detail"].forEach((k) => qc.invalidateQueries({ queryKey: [k] }));
  const run = async (fn: () => Promise<unknown>, ok: string) => { try { await fn(); refresh(); toast(ok); } catch (e) { toast(errorMessage(e), "error"); } };

  const state = async (p: Plan, action: string, title: string, message: string, danger = false) => {
    if (await confirm({ title, message, confirmLabel: title.split(" ")[0], danger })) run(() => api(`${BASE}${p.id}/state/`, { method: "POST", body: { action } }), `Plan ${action}d.`);
  };
  const remove = async (p: Plan) => {
    try {
      const d = await api<Detail>(`${BASE}${p.id}/`);
      const used = d.impact.historical_subscriptions + d.impact.invoices > 0;
      if (await confirm({ title: used ? "This plan cannot be deleted" : `Delete ${p.name}?`, danger: true, confirmLabel: used ? "Archive instead" : "Delete plan",
        message: `${p.name} (${p.code}) · ${d.impact.active_subscribers} active subscribers · ${d.impact.historical_subscriptions} subscriptions in total · ${d.impact.invoices} invoices (${d.impact.paid_invoices} paid). ${used ? "It has history that must be kept, so it can only be archived: no new subscriptions, existing ones continue." : "It was never used, so it is removed permanently."}` })) {
        await run(() => (used ? api(`${BASE}${p.id}/state/`, { method: "POST", body: { action: "archive" } }) : api(`${BASE}${p.id}/`, { method: "DELETE" })), used ? "Plan archived." : "Plan deleted.");
      }
    } catch (e) { toast(errorMessage(e), "error"); }
  };
  const migrate = async (p: Plan) => {
    const targets = (plans ?? []).filter((x) => x.id !== p.id && x.status === "active");
    if (!targets.length) return toast("Create or activate another plan to migrate to.", "error");
    const pick = await prompt({ title: `Migrate subscribers from ${p.name}`, confirmLabel: "Preview", fields: [{ name: "target", label: "Replacement plan", type: "select", options: targets.map((x) => [String(x.id), `${x.name} (${x.currency} ${x.price})`]) }] });
    if (!pick) return;
    try {
      const pv = await api<Preview>(`${BASE}${p.id}/migrate/`, { method: "POST", body: { target: pick.target } });
      const lines = [`${pv.movable} can move, ${pv.blocked} cannot yet (they use more than the new limits; nothing is removed).`,
        `Limits: branches ${pv.limits.branches.join(" → ")}, users ${pv.limits.users.join(" → ")}.`,
        pv.features_lost.length ? `Features lost: ${pv.features_lost.join(", ")}.` : "", pv.features_gained.length ? `Features gained: ${pv.features_gained.join(", ")}.` : "",
        ...pv.tenants.map((t) => `${t.pharmacy}: ${t.blockers.length ? "blocked — " + t.blockers.join(" ") : `${t.current_currency} ${t.current_price} → ${t.new_currency} ${t.new_price}`}`)].filter(Boolean);
      const v = await prompt({ title: `Move to ${pv.to}?`, message: <ul className="list-disc space-y-1 pl-5 text-sm">{lines.map((l) => <li key={l}>{l}</li>)}</ul>, confirmLabel: "Migrate",
        fields: [{ name: "reason", label: "Reason" }, { name: "keep_pricing", label: "Keep each tenant's current agreed price", type: "checkbox", required: false }] });
      if (v) await run(async () => { const r = await api<{ moved: number; blocked: number }>(`${BASE}${p.id}/migrate/`, { method: "POST", body: { target: pick.target, confirm: true, reason: v.reason, keep_pricing: v.keep_pricing === "true" } }); toast(`${r.moved} moved, ${r.blocked} blocked.`); }, "Migration finished.");
    } catch (e) { toast(errorMessage(e), "error"); }
  };

  return (
    <>
      <DataTable<Plan> rows={plans} loading={loading} rowKey={(x) => x.id} empty="No plans yet."
        columns={[
          { key: "name", header: "Plan", render: (x) => <><b className="block">{x.name}</b><span className="text-xs text-muted">{x.code}</span></> },
          { key: "price", header: "Price", align: "right", render: (x) => <b>{money(x.price, x.currency)}</b>, sort: (x) => Number(x.price) },
          { key: "interval", header: "Billed", render: (x) => <span className="capitalize">{x.interval}</span> },
          { key: "limits", header: "Branches / users", align: "center", render: (x) => `${x.max_branches} / ${x.max_users}` },
          { key: "subs", header: "Subscribers", align: "center", render: (x) => x.subscribers, sort: (x) => x.subscribers },
          { key: "status", header: "Status", render: (x) => <StatusBadge status={x.status} /> },
          { key: "actions", header: "Actions", align: "right", render: (x) => (
            <span className="inline-flex flex-wrap justify-end gap-x-2 gap-y-1">
              <button className="btn-link" onClick={() => setViewing(x.id)}>Details</button>
              {x.status !== "archived" && <><button className="btn-link" onClick={() => setEditing(x)}>Edit</button><button className="btn-link" onClick={() => setPricing(x)}>Change price</button></>}
              {x.status === "inactive" && <button className="btn-link" onClick={() => state(x, "activate", "Activate plan", `${x.name} becomes available to new pharmacies.`)}>Activate</button>}
              {x.status === "active" && <button className="btn-link" onClick={() => state(x, "deactivate", "Deactivate plan", `New pharmacies can no longer choose ${x.name}. Current subscribers are not affected.`)}>Deactivate</button>}
              {x.status !== "archived" && x.subscribers > 0 && <button className="btn-link" onClick={() => migrate(x)}>Migrate</button>}
              {x.status !== "archived" && <button className="btn-link" onClick={() => state(x, "archive", "Archive plan", `${x.name} is retired: nobody can choose it, current subscribers and all history are kept.`, true)}>Archive</button>}
              {x.status === "archived" && <button className="btn-link" onClick={() => state(x, "restore", "Restore plan", `${x.name} returns as an inactive plan.`)}>Restore</button>}
              <button className="btn-link btn-link-danger" onClick={() => remove(x)}>Delete</button>
            </span>) }]} />
      {editing && <FormModal title={`Edit ${editing.name}`} submitLabel="Save changes" onClose={() => setEditing(null)} fields={planFields(editing)}
        onSubmit={async (v) => { await api(`${BASE}${editing.id}/`, { method: "PATCH", body: planBody(v) }); refresh(); toast("Plan updated."); }} />}
      {pricing && <FormModal title={`Change price · ${pricing.name}`} submitLabel="Change price" danger={pricing.subscribers > 0} onClose={() => setPricing(null)}
        description={`Current price ${money(pricing.price, pricing.currency)}. ${pricing.subscribers} subscriber(s) keep the price they agreed to; invoices already issued never change.`}
        fields={[{ name: "price", label: "New price", type: "number", min: 0, step: "0.01", defaultValue: pricing.price }, { name: "currency", label: "Currency", type: "select", defaultValue: pricing.currency, options: [["SLE", "SLE (Leone)"], ["USD", "USD"]] },
          { name: "effective_date", label: "Effective date (optional)", type: "date", required: false }, { name: "reason", label: "Reason for the change", type: "textarea", wide: true }]}
        onSubmit={async (v) => {
          if (pricing.subscribers > 0 && !(await confirm({ title: "Change a plan with subscribers?", message: `${pricing.subscribers} pharmacies are on ${pricing.name}. They keep their agreed price and are notified.`, confirmLabel: "Confirm change", danger: true }))) throw new Error("Price not changed.");
          const r = await api<{ applied: boolean; effective_date: string }>(`${BASE}${pricing.id}/price/`, { method: "POST", body: { ...v, effective_date: v.effective_date || null, confirm_existing: pricing.subscribers > 0 } });
          refresh(); toast(r.applied ? "Price changed." : `Price change scheduled for ${day(r.effective_date)}.`);
        }} />}
      {viewing !== null && <PlanDetailModal id={viewing} onClose={() => setViewing(null)} />}
    </>
  );
}

function PlanDetailModal({ id, onClose }: { id: number; onClose: () => void }) {
  const q = useQuery({ queryKey: ["plan-detail", id], queryFn: () => api<Detail>(`${BASE}${id}/`) });
  const d = q.data;
  return (
    <Modal title={d ? `${d.name} · details` : "Plan details"} onClose={onClose} size="lg">
      {!d ? <p className="text-sm text-muted">{q.isError ? errorMessage(q.error) : "Loading…"}</p> : (
        <div className="space-y-4 text-sm">
          <p>{d.impact.active_subscribers} active subscribers · {d.impact.historical_subscriptions} subscriptions in total · {d.impact.invoices} invoices · revenue {money(d.revenue, d.currency)}</p>
          <p>Trial {d.trial_days} days · features: {d.features.join(", ") || "none listed"}</p>
          <h3 className="font-semibold">Price history</h3>
          <DataTable rows={d.price_history} rowKey={(h) => h.created_at} empty="No changes yet."
            columns={[{ key: "n", header: "New price", render: (h) => <b>{money(h.new_price, h.new_currency)}</b> }, { key: "p", header: "Previous", render: (h) => (h.previous_price ? money(h.previous_price) : "—") },
              { key: "e", header: "Effective", render: (h) => <>{day(h.effective_date)}{!h.applied && <span className="block text-xs text-warning">scheduled</span>}</> },
              { key: "w", header: "Changed by", render: (h) => h.changed_by || "—" }, { key: "r", header: "Reason", render: (h) => h.reason }]} />
        </div>)}
    </Modal>
  );
}
