import { DatabaseBackup, Globe, ShieldCheck, Inbox, LayoutDashboard, Receipt, ScrollText, Store } from "lucide-react";
import { Navigate, Outlet, useParams } from "react-router-dom";
import { PLATFORM_BRAND, PageLoader } from "../../components/brand/Brand";
import { AppShell, type NavGroup } from "../../components/layout/AppShell";
import { SystemNotFound } from "../../components/NotFound";
import { useAuth } from "../../lib/auth";

const groups: NavGroup[] = [
  { label: "Overview", items: [{ to: "/platform/dashboard", label: "Dashboard", icon: LayoutDashboard }] },
  { label: "Tenants", items: [
    { to: "/platform/pharmacies", label: "Pharmacies", icon: Store, keywords: "register tenants" },
    { to: "/platform/billing", label: "Billing", icon: Receipt, keywords: "invoices plans revenue" },
    { to: "/platform/data", label: "Data management", icon: DatabaseBackup, keywords: "records edit delete restore" }] },
  { label: "Website", items: [
    { to: "/platform/website", label: "Website content", icon: Globe, keywords: "website builder pages hero footer" },
    { to: "/platform/website-contact", label: "Website contact", icon: Inbox, keywords: "contact form messages enquiries" }] },
  { label: "System", items: [
    { to: "/platform/staff", label: "Platform staff", icon: ShieldCheck, keywords: "roles administrators team" },
    { to: "/platform/audit", label: "Audit log", icon: ScrollText },
    { to: "/platform/backups", label: "Backups", icon: DatabaseBackup, keywords: "restore" }] },
];

/** Which platform permission each menu entry needs. Hiding is a courtesy: the API refuses the rest. */
const NEEDS: Record<string, string> = { "/platform/dashboard": "analytics.view", "/platform/pharmacies": "companies.view", "/platform/billing": "finance.view", "/platform/data": "records.view", "/platform/staff": "platform.staff", "/platform/audit": "audit.view", "/platform/backups": "backups.manage" };

/** UI guard only. Every API call is independently authorised by the backend. */
export default function AdminLayout() {
  const { user, loading, can } = useAuth();
  const unknown = useParams()["*"] !== undefined; // only the catch-all route sets this
  if (loading) return <PageLoader label="Opening platform administration…" />;
  if (unknown && (!user || !user.is_platform_admin)) return <SystemNotFound />;
  if (!user || !user.is_platform_admin) return <Navigate to="/platform/login" replace />;
  if (user.must_change_password) return <Navigate to="/change-password" replace />;
  return (
    <AppShell groups={groups.map((g) => ({ ...g, items: g.items.filter((i) => { const need = NEEDS[i.to]; return !need || can(need); }) })).filter((g) => g.items.length)} navLabel="Platform" brand={PLATFORM_BRAND} brandCaption="Platform administration" base="/platform" roleLabel="Platform admin">
      <Outlet />
    </AppShell>
  );
}
