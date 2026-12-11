/** Shown instead of a pharmacy's website or workspace when it is suspended (or its subscription is unpaid) or has been deleted. Never shows reasons or finances. */
import { Mail, Phone, ShieldOff, Store } from "lucide-react";
import type { CSSProperties } from "react";

export interface UnavailableInfo { name?: string; primary_color?: string; contact_email?: string; contact_phone?: string }

const COPY = {
  suspended: { title: "This Pharmacy Is Temporarily Unavailable", body: "We're sorry, but this pharmacy's online system is currently unavailable. Please contact the business administrator for further information.", Icon: Store, tone: "#b45309", bg: "#fffbeb" },
  deleted: { title: "This Pharmacy Website Is No Longer Available", body: "The website or service you are trying to access is no longer available. Please contact the business directly if you need further assistance.", Icon: ShieldOff, tone: "#475569", bg: "#f1f5f9" },
} as const;

export default function Unavailable({ kind, info }: { kind: keyof typeof COPY; info?: UnavailableInfo }) {
  const c = COPY[kind];
  const accent = kind === "suspended" && info?.primary_color ? info.primary_color : c.tone;
  return (
    <main className="grid min-h-screen place-items-center p-6" style={{ background: c.bg } as CSSProperties}>
      <section className="w-full max-w-lg rounded-3xl border border-black/5 bg-white p-8 text-center shadow-xl sm:p-12" role="alert">
        <span className="mx-auto grid h-24 w-24 place-items-center rounded-full" style={{ background: `${accent}1a`, color: accent }}><c.Icon size={44} aria-hidden /></span>
        {info?.name && <p className="mt-5 text-sm font-semibold uppercase tracking-wide text-slate-500">{info.name}</p>}
        <h1 className="mt-2 text-2xl font-extrabold text-slate-900 sm:text-3xl">{c.title}</h1>
        <p className="mt-4 text-base leading-relaxed text-slate-600">{c.body}</p>
        {(info?.contact_email || info?.contact_phone) && (
          <div className="mt-6 flex flex-wrap justify-center gap-3 text-sm font-semibold">
            {info.contact_email && <a className="inline-flex items-center gap-2 rounded-full border border-slate-200 px-4 py-2 text-slate-700" href={`mailto:${info.contact_email}`}><Mail size={15} aria-hidden />{info.contact_email}</a>}
            {info.contact_phone && <a className="inline-flex items-center gap-2 rounded-full border border-slate-200 px-4 py-2 text-slate-700" href={`tel:${info.contact_phone}`}><Phone size={15} aria-hidden />{info.contact_phone}</a>}
          </div>)}
      </section>
    </main>
  );
}
