import { useQuery } from "@tanstack/react-query";
import { BadgeCheck, CalendarClock, Hourglass, Percent, TriangleAlert, Wallet } from "lucide-react";
import { ChartCard, DonutChart, NoData, RankBars, itemsTable, type Item } from "../../components/charts";
import { DataTable, StatCard } from "../../components/ui";
import { api } from "../../lib/api";
import { day, money } from "../../lib/format";

interface Billing {
  companies: { total: number; active: number; suspended: number; deleted: number };
  subscriptions: { by_status: Record<string, number>; trialing: number; trial_conversion_percent: number | null };
  recurring_revenue: { monthly: Record<string, number>; annual: Record<string, number> };
  payments: { paid: number; pending: number; void: number; in_range: number };
  withdrawals: { platform_total: number; platform_pending: number };
  by_plan: { label: string; subscribers: number }[]; revenue_by_plan: { label: string; value: number }[];
  near_limits: { pharmacy: string; resource: string; used: number; limit: number }[];
  upcoming_renewals: { pharmacy: string; date: string }[]; overdue: { pharmacy: string; status: string }[];
}
const cur = (m: Record<string, number>) => Object.entries(m).map(([c, v]) => money(v, c)).join(" · ") || "—";

/** Platform subscription revenue and subscriber health. Pharmacies' own sales are never included here. */
export default function PlatformBilling({ days }: { days: number }) {
  const q = useQuery({ queryKey: ["analytics", "platform", days], queryFn: () => api<{ billing: Billing }>(`/analytics/platform/?days=${days}`), placeholderData: (p) => p });
  const b = q.data?.billing;
  if (!b) return null;
  const plans: Item[] = b.by_plan.map((p) => ({ label: p.label, value: p.subscribers }));
  return (
    <section className="space-y-4" aria-label="Subscriptions and platform revenue">
      <h2 className="section-title">Subscriptions and platform revenue</h2>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Monthly recurring revenue" value={cur(b.recurring_revenue.monthly)} icon={Wallet} />
        <StatCard label="Annual recurring revenue" value={cur(b.recurring_revenue.annual)} icon={Wallet} tone="navy" />
        <StatCard label="On free trial" value={b.subscriptions.trialing} icon={Hourglass} tone="info" />
        <StatCard label="Trial conversion" value={b.subscriptions.trial_conversion_percent === null ? "—" : `${b.subscriptions.trial_conversion_percent}%`} icon={Percent} />
        <StatCard label="Active subscriptions" value={b.subscriptions.by_status.active ?? 0} icon={BadgeCheck} />
        <StatCard label="Past due or expired" value={(b.subscriptions.by_status.past_due ?? 0) + (b.subscriptions.by_status.expired ?? 0)} icon={TriangleAlert} tone="warning" />
        <StatCard label="Paid / pending invoices" value={`${b.payments.paid} / ${b.payments.pending}`} icon={CalendarClock} />
        <StatCard label="Withdrawn (platform)" value={b.withdrawals.platform_total.toLocaleString()} icon={Wallet} tone="info" hint={`${b.withdrawals.platform_pending} pending`} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartCard title="Subscribers by plan" table={itemsTable("Plan", "Subscribers", plans)}>{plans.length ? <DonutChart items={plans} centerLabel="Subscribers" /> : <NoData>No subscribers yet.</NoData>}</ChartCard>
        <ChartCard title="Revenue by plan" table={itemsTable("Plan", "Revenue", b.revenue_by_plan)}><RankBars items={b.revenue_by_plan} empty="No payments yet." /></ChartCard>
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-2"><h3 className="font-semibold">Upcoming renewals</h3><DataTable rows={b.upcoming_renewals} rowKey={(r) => r.pharmacy} empty="None in the next 14 days." columns={[{ key: "p", header: "Pharmacy", render: (r) => r.pharmacy }, { key: "d", header: "Renews", render: (r) => day(r.date) }]} /></div>
        <div className="space-y-2"><h3 className="font-semibold">Overdue</h3><DataTable rows={b.overdue} rowKey={(r) => r.pharmacy} empty="Nobody is overdue." columns={[{ key: "p", header: "Pharmacy", render: (r) => r.pharmacy }, { key: "s", header: "Status", render: (r) => r.status.replace("_", " ") }]} /></div>
        <div className="space-y-2"><h3 className="font-semibold">Near plan limits</h3><DataTable rows={b.near_limits} rowKey={(r) => r.pharmacy + r.resource} empty="Nobody is close to a limit." columns={[{ key: "p", header: "Pharmacy", render: (r) => r.pharmacy }, { key: "u", header: "Usage", render: (r) => `${r.used}/${r.limit} ${r.resource}` }]} /></div>
      </div>
    </section>
  );
}
