import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { FormModal, StatusBadge, errorMessage, useToast } from "../../components/ui";
import { api } from "../../lib/api";
import { day } from "../../lib/format";

interface State { configured: boolean; enabled: boolean; space_id: string; has_token: boolean; has_webhook_secret: boolean; verified_at: string | null; last_error: string }

/** The pharmacy's own Monime space. Secrets can be typed in or replaced here but are never shown again. */
export default function MonimeSetup({ pharmacyId }: { pharmacyId: string }) {
  const qc = useQueryClient(); const toast = useToast(); const [open, setOpen] = useState(false); const [busy, setBusy] = useState(false);
  const path = `/platform/pharmacies/${pharmacyId}/monime/`;
  const q = useQuery({ queryKey: ["pharmacy-monime", pharmacyId], queryFn: () => api<State>(path) });
  const s = q.data;
  const refresh = () => qc.invalidateQueries({ queryKey: ["pharmacy-monime", pharmacyId] });
  const run = async (fn: () => Promise<unknown>, ok: string) => { setBusy(true); try { await fn(); refresh(); toast(ok); } catch (e) { toast(errorMessage(e), "error"); } setBusy(false); };
  return (
    <section className="card space-y-3 p-5 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="section-title">Payment account (Monime)</h2>{s && <StatusBadge status={!s.configured ? "not set up" : s.enabled ? (s.verified_at ? "connected" : "unchecked") : "off"} />}</div>
      <p className="text-muted">This pharmacy's customers pay into its own Monime space. Subscription payments always go to the platform's space instead.</p>
      {s && <dl className="space-y-1.5"><div className="flex justify-between"><dt className="text-muted">Space id</dt><dd>{s.space_id || "—"}</dd></div><div className="flex justify-between"><dt className="text-muted">Access token</dt><dd>{s.has_token ? "Saved (hidden)" : "Not set"}</dd></div>
        <div className="flex justify-between"><dt className="text-muted">Webhook secret</dt><dd>{s.has_webhook_secret ? "Saved (hidden)" : "Not set"}</dd></div>
        <div className="flex justify-between"><dt className="text-muted">Last checked</dt><dd>{s.verified_at ? day(s.verified_at) : "Never"}</dd></div></dl>}
      {s?.last_error && <p role="alert" className="alert alert-error">{s.last_error}</p>}
      <div className="flex flex-wrap gap-2"><button className="btn btn-outline btn-sm" onClick={() => setOpen(true)}>{s?.configured ? "Update or rotate credentials" : "Add credentials"}</button>
        {s?.configured && <button className="btn btn-outline btn-sm" disabled={busy} onClick={() => run(() => api(path, { method: "POST", body: {} }), "Check finished.")}>Check connection</button>}
        {s?.configured && <button className="btn btn-outline btn-sm" disabled={busy} onClick={() => run(() => api(path, { method: "PUT", body: { enabled: !s.enabled } }), s.enabled ? "Payments switched off for this pharmacy's own account." : "Payments switched on.")}>{s.enabled ? "Turn off" : "Turn on"}</button>}</div>
      {open && <FormModal title="Monime credentials" submitLabel="Save" onClose={() => setOpen(false)} description="Leave a secret empty to keep the one already saved."
        fields={[{ name: "space_id", label: "Space id", defaultValue: s?.space_id ?? "", wide: true }, { name: "access_token", label: "Access token", type: "password", required: false, wide: true, autoComplete: "off" }, { name: "webhook_secret", label: "Webhook secret", type: "password", required: false, wide: true, autoComplete: "off" }]}
        onSubmit={async (v) => { const body: Record<string, string> = { space_id: v.space_id }; if (v.access_token) body.access_token = v.access_token; if (v.webhook_secret) body.webhook_secret = v.webhook_secret; await api(path, { method: "PUT", body }); refresh(); toast("Credentials saved. Check the connection, then turn it on."); }} />}
    </section>
  );
}
