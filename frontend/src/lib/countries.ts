/** [ISO code, name, calling code]. Sierra Leone first: it is the default everywhere. */
export const COUNTRIES: [string, string, string][] = [
  ["SL", "Sierra Leone", "232"], ["LR", "Liberia", "231"], ["GN", "Guinea", "224"], ["GM", "Gambia", "220"], ["GH", "Ghana", "233"], ["NG", "Nigeria", "234"], ["SN", "Senegal", "221"],
  ["CI", "Côte d'Ivoire", "225"], ["ML", "Mali", "223"], ["BF", "Burkina Faso", "226"], ["TG", "Togo", "228"], ["BJ", "Benin", "229"], ["NE", "Niger", "227"], ["CM", "Cameroon", "237"],
  ["KE", "Kenya", "254"], ["UG", "Uganda", "256"], ["TZ", "Tanzania", "255"], ["RW", "Rwanda", "250"], ["ET", "Ethiopia", "251"], ["ZA", "South Africa", "27"], ["ZW", "Zimbabwe", "263"],
  ["ZM", "Zambia", "260"], ["MW", "Malawi", "265"], ["MZ", "Mozambique", "258"], ["AO", "Angola", "244"], ["CD", "DR Congo", "243"], ["EG", "Egypt", "20"], ["MA", "Morocco", "212"],
  ["DZ", "Algeria", "213"], ["TN", "Tunisia", "216"], ["SD", "Sudan", "249"], ["SO", "Somalia", "252"], ["BW", "Botswana", "267"], ["NA", "Namibia", "264"], ["MU", "Mauritius", "230"],
  ["GB", "United Kingdom", "44"], ["IE", "Ireland", "353"], ["FR", "France", "33"], ["DE", "Germany", "49"], ["ES", "Spain", "34"], ["IT", "Italy", "39"], ["NL", "Netherlands", "31"],
  ["BE", "Belgium", "32"], ["CH", "Switzerland", "41"], ["SE", "Sweden", "46"], ["NO", "Norway", "47"], ["DK", "Denmark", "45"], ["PT", "Portugal", "351"], ["TR", "Turkey", "90"],
  ["US", "United States", "1"], ["CA", "Canada", "1"], ["MX", "Mexico", "52"], ["BR", "Brazil", "55"], ["AR", "Argentina", "54"], ["JM", "Jamaica", "1876"],
  ["AE", "United Arab Emirates", "971"], ["SA", "Saudi Arabia", "966"], ["QA", "Qatar", "974"], ["LB", "Lebanon", "961"], ["IL", "Israel", "972"], ["IN", "India", "91"], ["PK", "Pakistan", "92"],
  ["BD", "Bangladesh", "880"], ["CN", "China", "86"], ["JP", "Japan", "81"], ["KR", "South Korea", "82"], ["SG", "Singapore", "65"], ["MY", "Malaysia", "60"], ["PH", "Philippines", "63"],
  ["ID", "Indonesia", "62"], ["AU", "Australia", "61"], ["NZ", "New Zealand", "64"],
];
export const DEFAULT_COUNTRY = "SL";
export const flag = (iso: string) => String.fromCodePoint(...[...iso].map((c) => 0x1f1a5 + c.charCodeAt(0)));

/** Split a stored number into country and local digits. Numbers saved without a "+" before are treated as Sierra Leone numbers. */
export function parsePhone(value: string): { iso: string; local: string } {
  const v = (value ?? "").replace(/[\s()-]/g, "");
  if (!v.startsWith("+")) return { iso: DEFAULT_COUNTRY, local: v.replace(/^0+/, "") };
  const digits = v.slice(1);
  const hit = [...COUNTRIES].sort((a, b) => b[2].length - a[2].length).find(([, , code]) => digits.startsWith(code));
  return hit ? { iso: hit[0], local: digits.slice(hit[2].length) } : { iso: DEFAULT_COUNTRY, local: digits };
}
export const dialOf = (iso: string) => COUNTRIES.find((c) => c[0] === iso)?.[2] ?? "232";
export const buildPhone = (iso: string, local: string) => { const d = local.replace(/\D/g, "").replace(/^0+/, ""); return d ? `+${dialOf(iso)}${d}` : ""; };
export const phoneError = (value: string): string | null => { if (!value) return null; const n = value.replace(/\D/g, ""); return n.length < 8 || n.length > 15 ? "Enter a valid phone number." : null; };
