import { ChevronDown } from "lucide-react";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { COUNTRIES, buildPhone, dialOf, flag, parsePhone } from "../../lib/countries";

/** One phone field for the whole app: searchable country list (Sierra Leone +232 by default) and the number. The value is kept as +<country><number>. */
export function PhoneInput({ value, onChange, required, id, placeholder = "Enter your phone number", ariaLabel = "Phone number" }: { value: string; onChange: (v: string) => void; required?: boolean; id?: string; placeholder?: string; ariaLabel?: string }) {
  const parsed = useMemo(() => parsePhone(value), [value]);
  const [iso, setIso] = useState(parsed.iso);
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const listId = useId();
  useEffect(() => { if (value) setIso(parsed.iso); }, [value]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!open) return;
    const off = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", off); return () => document.removeEventListener("mousedown", off);
  }, [open]);
  const shown = COUNTRIES.filter(([c, n, d]) => `${n} ${d} ${c}`.toLowerCase().includes(q.trim().toLowerCase().replace(/^\+/, "")));
  return (
    <div ref={box} className="relative mt-1 flex gap-2">
      <button type="button" className="flex h-[var(--control-h,2.75rem)] shrink-0 items-center gap-1.5 rounded-xl border border-line bg-[var(--color-surface)] px-3 text-sm" aria-haspopup="listbox" aria-expanded={open} aria-controls={listId}
        aria-label={`Country code, currently +${dialOf(iso)}`} onClick={() => { setOpen(!open); setQ(""); }}><span aria-hidden>{flag(iso)}</span>+{dialOf(iso)}<ChevronDown size={14} aria-hidden /></button>
      <input id={id} type="tel" inputMode="tel" autoComplete="tel-national" aria-label={ariaLabel} required={required} placeholder={placeholder} className="min-w-0 flex-1" value={parsed.local}
        onChange={(e) => onChange(buildPhone(iso, e.target.value))} />
      {open && (
        <div className="absolute left-0 top-full z-50 mt-1 w-72 max-w-[85vw] rounded-xl border border-line bg-[var(--color-surface)] p-2 shadow-xl">
          <input autoFocus aria-label="Search countries" placeholder="Search country or code" value={q} onChange={(e) => setQ(e.target.value)} className="mb-2 w-full" />
          <ul id={listId} role="listbox" className="max-h-60 overflow-auto">{shown.map(([c, n, d]) => (
            <li key={c} role="option" aria-selected={c === iso}><button type="button" className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-slate-100"
              onClick={() => { setIso(c); setOpen(false); onChange(buildPhone(c, parsed.local)); }}><span aria-hidden>{flag(c)}</span><span className="flex-1">{n}</span><span className="text-muted">+{d}</span></button></li>))}
            {!shown.length && <li className="px-2 py-3 text-sm text-muted">No country matches.</li>}</ul>
        </div>)}
    </div>
  );
}
