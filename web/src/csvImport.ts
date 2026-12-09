// Client-side CSV parsing + bank-statement column detection. No deps.

export function parseCsv(text: string): string[][] {
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const rows: string[][] = [];
  let row: string[] = [], f = "", q = false, i = 0;
  const endRow = () => { row.push(f); f = ""; if (row.length > 1 || row[0].trim() !== "") rows.push(row); row = []; };
  while (i < text.length) {
    const c = text[i];
    if (q) {
      if (c === '"') { if (text[i + 1] === '"') { f += '"'; i += 2; continue; } q = false; i++; continue; }
      f += c; i++; continue;
    }
    if (c === '"' && f === "") { q = true; i++; continue; }
    if (c === ",") { row.push(f); f = ""; i++; continue; }
    if (c === "\r") { endRow(); i += text[i + 1] === "\n" ? 2 : 1; continue; }
    if (c === "\n") { endRow(); i++; continue; }
    f += c; i++;
  }
  if (f !== "" || row.length) endRow();
  return rows;
}

export type Mapping = { date: number; desc: number; amount: number; debit: number; credit: number; category: number };
export type DateFmt = "mdy" | "dmy" | "iso";

const norm = (s: string) => s.toLowerCase().replace(/[^a-z]/g, "");
const find = (hs: string[], names: string[]) => {
  for (const n of names) { const i = hs.findIndex((h) => h === n); if (i >= 0) return i; }
  for (const n of names) { const i = hs.findIndex((h) => h.includes(n)); if (i >= 0) return i; }
  return -1;
};

export function detectColumns(header: string[]): Mapping {
  const hs = header.map(norm);
  const date = find(hs, ["transactiondate", "postingdate", "posteddate", "posted", "date", "transdate"]);
  const desc = find(hs, ["description", "payee", "merchant", "name", "memo", "details", "narrative"]);
  const amount = find(hs, ["amount", "amt"]);
  const debit = find(hs, ["debit", "withdrawal", "withdrawals", "moneyout", "paidout"]);
  const credit = find(hs, ["credit", "deposit", "deposits", "moneyin", "paidin"]);
  const category = find(hs, ["category"]);
  return { date, desc, amount, debit: amount >= 0 ? -1 : debit, credit: amount >= 0 ? -1 : credit, category };
}

export function detectDateFmt(samples: string[]): DateFmt {
  let dmy = false;
  for (const s of samples) {
    const t = s.trim();
    if (/^\d{4}-\d{1,2}-\d{1,2}/.test(t)) return "iso";
    const m = t.match(/^(\d{1,2})[/.-](\d{1,2})[/.-]\d{2,4}/);
    if (m && Number(m[1]) > 12) dmy = true;
  }
  return dmy ? "dmy" : "mdy";
}

export function parseDate(s: string, fmt: DateFmt): string | null {
  const t = s.trim();
  let y: number, mo: number, d: number, m: RegExpMatchArray | null;
  if (fmt === "iso") {
    m = t.match(/^(\d{4})-(\d{1,2})-(\d{1,2})/);
    if (!m) return null;
    [y, mo, d] = [+m[1], +m[2], +m[3]];
  } else {
    m = t.match(/^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})/);
    if (!m) return null;
    const yy = +m[3];
    y = m[3].length === 2 ? (yy >= 70 ? 1900 + yy : 2000 + yy) : yy;
    [mo, d] = fmt === "mdy" ? [+m[1], +m[2]] : [+m[2], +m[1]];
  }
  const dt = new Date(Date.UTC(y, mo - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null;
  return `${String(y).padStart(4, "0")}-${String(mo).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

// "$1,234.56", "(12.00)", "-12.00", "12.00-" -> number; null if not a number.
export function parseAmount(s: string): number | null {
  let t = s.trim().replace(/[$€£\s]/g, "");
  if (!t) return null;
  let neg = false;
  if (/^\(.*\)$/.test(t)) { neg = true; t = t.slice(1, -1); }
  if (t.endsWith("-")) { neg = true; t = t.slice(0, -1); }
  t = t.replace(/,/g, "");
  if (!/^[-+]?\d*\.?\d+$/.test(t)) return null;
  const n = Number(t);
  return Number.isFinite(n) ? (neg ? -Math.abs(n) : n) : null;
}

export const normDesc = (s: string) => s.toLowerCase().replace(/\s+/g, " ").trim();

// Deterministic merchant guess: drop processor prefixes, cut at the first token with digits
// (store #, ids, dates), title-case.
export function cleanMerchant(desc: string): string {
  const toks = desc.replace(/\*/g, " ").replace(/\s+/g, " ").trim().split(" ")
    .filter((t, i) => !(i === 0 && /^(sq|tst|sp|pp|pos|dd)$/i.test(t)));
  const out: string[] = [];
  for (let i = 0; i < toks.length; i++) {
    if (i > 0 && /\d/.test(toks[i])) break;
    out.push(toks[i]);
  }
  const s = (out.length ? out : toks).join(" ").replace(/[#\-.,]+$/, "").trim();
  const t = s.toLowerCase().replace(/(^|[\s&/-])([a-z])/g, (_, a, b) => a + b.toUpperCase());
  return t || desc.trim();
}

export type ParsedTxn = { line: number; posted: string; amount: number; description: string; merchant: string; category: string | null };
export type BadRow = { line: number; reason: string };

export function parseRows(
  rows: string[][], hasHeader: boolean, m: Mapping, fmt: DateFmt, flip: boolean,
): { good: ParsedTxn[]; bad: BadRow[] } {
  const good: ParsedTxn[] = [], bad: BadRow[] = [];
  const start = hasHeader ? 1 : 0;
  for (let i = start; i < rows.length; i++) {
    const r = rows[i], line = i + 1;
    const cell = (c: number) => (c >= 0 ? (r[c] ?? "").trim() : "");
    const posted = parseDate(cell(m.date), fmt);
    if (!posted) { bad.push({ line, reason: `Unreadable date "${cell(m.date).slice(0, 20)}"` }); continue; }
    let amount: number | null;
    if (m.amount >= 0) {
      amount = parseAmount(cell(m.amount));
      if (amount != null && flip) amount = -amount;
    } else {
      const d = parseAmount(cell(m.debit)), c = parseAmount(cell(m.credit));
      amount = d == null && c == null ? null : (c != null ? Math.abs(c) : 0) - (d != null ? Math.abs(d) : 0);
    }
    if (amount == null) { bad.push({ line, reason: "Missing or unreadable amount" }); continue; }
    const description = cell(m.desc).replace(/\s+/g, " ");
    if (!description) { bad.push({ line, reason: "Empty description" }); continue; }
    good.push({ line, posted, amount: Math.round(amount * 100) / 100, description, merchant: cleanMerchant(description), category: cell(m.category) || null });
  }
  return { good, bad };
}

async function sha256(s: string): Promise<string> {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// n = occurrence index of identical rows in this file, so two same-day coffees both import
// while re-importing the same file reproduces the same hashes.
export async function withHashes(accountId: number, txns: ParsedTxn[]) {
  const seen = new Map<string, number>();
  const out: (ParsedTxn & { import_hash: string })[] = [];
  for (const t of txns) {
    const key = `${t.posted}|${t.amount.toFixed(2)}|${normDesc(t.description)}`;
    const n = seen.get(key) ?? 0;
    seen.set(key, n + 1);
    out.push({ ...t, import_hash: await sha256(`${accountId}|${key}|${n}`) });
  }
  return out;
}
