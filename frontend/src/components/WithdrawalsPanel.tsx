import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { DataTable, ErrorState, FormModal, Loading, StatusBadge, errorMessage, useToast } from "./ui";
import { api } from "../lib/api";
import { day, money } from "../lib/format";

interface Row { id: number; reference: string; amount: string; currency: string; status: string; detail: string; destination: { phone_number: string }; created_at: string }
interface Data { balance: Record<string, { received: string; withdrawn: string; reserved: string; available: string }>; withdrawals: Row[] }

/** Balance and withdrawals for one pool of money: `path` is the platform's subscription revenue or a pharmacy's own business funds (the server decides which, never this page). */
export default function WithdrawalsPanel({ path, canWithdraw = true }: { path: string; canWithdraw?: boolean }) {
  const qc = useQueryClient(); const toast = useToast(); const [open, setOpen] = useState(false);
  const q = useQuery({ queryKey: ["withdrawals", path], queryFn: () => api<Data>(path) });
  if (q.isLoading) return <Loading />;
  if (!q.data) return <ErrorState onRetry={() => q.refetch()}>{errorMessage(q.error)}</ErrorState>;
  return (
    <div className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">{Object.entries(q.data.balance).map(([cur, b]) => (
        <div key={cur} className="card space-y-1 p-5"><p className="text-sm text-muted">Available · {cur}</p><p className="text-2xl font-extrabold">{money(b.available, cur)}</p>
          <p className="text-xs text-muted">Received {money(b.received, cur)} · Withdrawn {money(b.withdrawn, cur)} · Pending {money(b.reserved, cur)}</p></div>))}</div>
      {canWithdraw && <button className="btn btn-primary" onClick={() => setOpen(true)}><Plus size={16} aria-hidden />New withdrawal</button>}
      <DataTable<Row> rows={q.data.withdrawals} rowKey={(w) => w.id} empty="No withdrawals yet."
        columns={[{ key: "ref", header: "Reference", render: (w) => <b>{w.reference}</b> }, { key: "amount", header: "Amount", align: "right", render: (w) => money(w.amount, w.currency) }, { key: "to", header: "To", render: (w) => w.destination.phone_number },
          { key: "status", header: "Status", render: (w) => <><StatusBadge status={w.status} />{w.detail && <span className="block text-xs text-muted">{w.detail}</span>}</> }, { key: "at", header: "Requested", render: (w) => day(w.created_at) }]} />
      {open && <FormModal title="New withdrawal" submitLabel="Request withdrawal" onClose={() => setOpen(false)}
        description="The amount is set aside immediately. It is only marked paid when the payment provider confirms it."
        fields={[{ name: "amount", label: "Amount", type: "number", min: 0.01, step: "0.01" }, { name: "currency", label: "Currency", type: "select", defaultValue: "SLE", options: [["SLE", "SLE (Leone)"], ["USD", "USD"]] },
          { name: "phone_number", label: "Mobile money number (with country code)", type: "tel", placeholder: "+23276123456", wide: true }]}
        onSubmit={async (v) => { await api(path, { method: "POST", body: { ...v, idempotency_key: crypto.randomUUID() } }); qc.invalidateQueries({ queryKey: ["withdrawals", path] }); toast("Withdrawal requested."); }} />}
    </div>
  );
}
