/** The pharmacy's own subscription invoices, payable with mobile money. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, CalendarDays, Check, RefreshCw, Wallet } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { DataTable, ErrorState, Loading, PageHeader, StatCard, StatusBadge, errorMessage, useConfirm, useToast } from "../../components/ui";
import { api } from "../../lib/api";
import { day, money } from "../../lib/format";

interface Invoice { id: number; number: string; plan: string | null; amount: string; currency: string; status: string; due_date: string; paid_at: string | null; payment_method: string; payable_online: boolean; checkout_open: boolean }
interface PlanRow { id: number; name: string; description: string; price: string; currency: string; interval: string; max_branches: number; max_users: number; features: string[]; current: boolean; blockers: string[] }
interface Data { usage: { branches: number; users: number; max_branches: number | null; max_users: number | null }; subscription: { trial_ends_at: string | null; scheduled_plan: string | null; locked: boolean; plan: string; price: string; currency: string; interval: string; status: string; current_period_end: string | null; features: string[] } | null; invoices: Invoice[] }

export default function SubscriptionPage() {
  const qc = useQueryClient(); const toast = useToast(); const [sp] = useSearchParams(); const [busy, setBusy] = useState<number | null>(null);
  const q = useQuery({ queryKey: ["subscription"], queryFn: () => api<Data>("/subscription/") });
  const plans = useQuery({ queryKey: ["subscription-plans"], queryFn: () => api<PlanRow[]>("/subscription/plans/") });
  const confirm = useConfirm();
  const change = async (p: PlanRow) => {
    const cur = plans.data?.find((x) => x.current); const up = !cur || Number(p.price) > Number(cur.price);
    if (!(await confirm({ title: `${up ? "Upgrade" : "Switch"} to ${p.name}?`, message: up ? "You pay the prorated difference for the rest of this period, and the new limits apply once it is paid." : "The change starts at your next renewal. Nothing is removed.", confirmLabel: up ? "Continue" : "Schedule change" }))) return;
    try { const r = await api<{ mode: string; invoice?: number }>("/subscription/change-plan/", { method: "POST", body: { plan: p.id } }); toast(r.mode === "upgrade" ? "Upgrade invoice created. Pay it to switch plans." : r.mode === "scheduled" ? "Plan change scheduled for your next renewal." : "Plan changed."); qc.invalidateQueries({ queryKey: ["subscription"] }); qc.invalidateQueries({ queryKey: ["subscription-plans"] }); } catch (e) { toast(errorMessage(e), "error"); }
  };
  const check = async (i: Invoice) => { await api(`/subscription/invoices/${i.id}/refresh/`, { method: "POST" }).catch((e) => toast(errorMessage(e), "error")); qc.invalidateQueries({ queryKey: ["subscription"] }); };
  const returned = sp.get("payment") === "return";
  const open = q.data?.invoices.find((i) => i.checkout_open);
  useEffect(() => { // back from checkout: ask the server to verify with the provider
    if (!returned || !open) return;
    check(open);
    const t = window.setInterval(() => check(open), 6000);
    return () => window.clearInterval(t);
  }, [returned, open?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const pay = async (i: Invoice) => {
    setBusy(i.id);
    try { const r = await api<{ paid: boolean; redirect_url: string | null }>(`/subscription/invoices/${i.id}/pay/`, { method: "POST" }); if (r.redirect_url?.startsWith("https://")) window.location.href = r.redirect_url; else qc.invalidateQueries({ queryKey: ["subscription"] }); }
    catch (e) { toast(errorMessage(e), "error"); }
    setBusy(null);
  };
  if (q.isLoading) return <Loading />;
  if (!q.data) return <ErrorState onRetry={() => q.refetch()}>{errorMessage(q.error)}</ErrorState>;
  const s = q.data.subscription;
  const due = q.data.invoices.filter((i) => i.status === "issued");
  return (
    <div className="space-y-5">
      <PageHeader title="Subscription" subtitle="Your plan and invoices." />
      {returned && open && <p className="alert alert-info"><RefreshCw size={16} aria-hidden className="animate-spin" />We are confirming your payment with the provider.</p>}
      <div className="grid gap-4 sm:grid-cols-3">
        <StatCard label="Plan" value={s?.plan ?? "Not assigned"} icon={BadgeCheck} hint={s ? `${money(s.price, s.currency)} per ${s.interval === "yearly" ? "year" : "month"}` : undefined} />
        <StatCard label="Status" value={<span className="capitalize">{s?.status.replace("_", " ") ?? "—"}</span>} icon={CalendarDays} tone="info" hint={s?.current_period_end ? `Current period ends ${day(s.current_period_end)}` : undefined} />
        <StatCard label="Amount due" value={due.length ? money(due.reduce((t, i) => t + Number(i.amount), 0), due[0].currency) : "Nothing due"} icon={Wallet} tone={due.length ? "warning" : "primary"} />
      </div>
      {!!s?.features.length && <ul className="card flex flex-wrap gap-x-6 gap-y-2 p-5 text-sm">{s.features.map((f) => <li key={f} className="flex items-center gap-2"><Check size={15} aria-hidden className="text-primary" />{f}</li>)}</ul>}
      {q.data.usage.max_branches !== null && <div className="card grid gap-4 p-5 sm:grid-cols-2">{([["Branches", q.data.usage.branches, q.data.usage.max_branches], ["Users", q.data.usage.users, q.data.usage.max_users]] as [string, number, number][]).map(([label, used, max]) => (
        <div key={label}><div className="mb-1 flex justify-between text-sm"><b>{label}</b><span>{used} / {max}</span></div><div className="h-2 overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-label={`${label} used`} aria-valuenow={used} aria-valuemax={max}><div className={`h-full ${used >= max ? "bg-red-500" : used / max > 0.8 ? "bg-amber-500" : "bg-emerald-500"}`} style={{ width: `${Math.min(100, (used / Math.max(max, 1)) * 100)}%` }} /></div>{used / max > 0.8 && <p className="mt-1 text-xs text-muted">{used >= max ? "Limit reached. Upgrade to add more." : "Approaching your plan limit."}</p>}</div>))}</div>}
      {s?.trial_ends_at && s.status === "trial" && <p className="alert alert-info">Free trial ends {day(s.trial_ends_at)}. Pay before then to keep working without a break.</p>}
      {s?.scheduled_plan && <p className="alert alert-info">Your plan changes to {s.scheduled_plan} at your next renewal.</p>}
      {!!plans.data?.length && <section className="space-y-3"><h2 className="text-lg font-bold">Change plan</h2><div className="grid gap-4 md:grid-cols-3">{plans.data.map((p) => (
        <article key={p.id} className={`card flex flex-col gap-2 p-5 ${p.current ? "ring-2 ring-primary" : ""}`}><h3 className="font-bold">{p.name}{p.current && <span className="badge badge-info ml-2">Current</span>}</h3><p className="text-xl font-extrabold">{money(p.price, p.currency)}<span className="text-sm font-normal text-muted"> / {p.interval === "yearly" ? "year" : "month"}</span></p>
          <p className="text-sm text-muted">{p.max_branches} branches · {p.max_users} users</p>{p.features.length > 0 && <ul className="text-sm">{p.features.map((f) => <li key={f}>✓ {f}</li>)}</ul>}
          {p.blockers.map((b) => <p key={b} className="text-xs text-danger">{b}</p>)}
          {!p.current && <button className="btn btn-primary btn-sm mt-auto" disabled={p.blockers.length > 0} onClick={() => change(p)}>{Number(p.price) > Number(plans.data?.find((x) => x.current)?.price ?? 0) ? "Upgrade" : "Switch"}</button>}</article>))}</div></section>}
      <DataTable<Invoice> rows={q.data.invoices} rowKey={(i) => i.id} search={(i) => `${i.number} ${i.status}`} empty="No invoices yet."
        columns={[{ key: "number", header: "Invoice", render: (i) => <b>{i.number}</b> }, { key: "plan", header: "Plan", render: (i) => i.plan ?? "—" }, { key: "due", header: "Due", render: (i) => day(i.due_date) }, { key: "status", header: "Status", render: (i) => <StatusBadge status={i.status} /> }, { key: "paid", header: "Paid on", render: (i) => day(i.paid_at) }, { key: "amount", header: "Amount", align: "right", render: (i) => <b>{money(i.amount, i.currency)}</b> },
          { key: "actions", header: "Actions", align: "right", render: (i) => i.status === "issued" && <span className="inline-flex gap-1.5">{i.payable_online ? <button className="btn btn-primary btn-sm" disabled={busy === i.id} onClick={() => pay(i)}><Wallet size={14} aria-hidden />{busy === i.id ? "Opening…" : "Pay with mobile money"}</button> : <span className="text-xs text-muted">Pay the platform team directly</span>}{i.checkout_open && <button className="btn-link" onClick={() => check(i)}>Check status</button>}</span> }]} />
    </div>
  );
}
