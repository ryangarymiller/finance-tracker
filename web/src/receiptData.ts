// Receipts: reading is done by the server (/api/receipts/*); lists are read straight from Supabase.
import { supabase } from "./supabase";

export type ReceiptSource = "photo" | "text" | "manual" | "email";
export type ReceiptKind = "restaurant" | "delivery" | "grocery" | "rideshare" | "subscription" | "travel" | "retail" | "other";
export const KINDS: ReceiptKind[] = ["restaurant", "delivery", "grocery", "rideshare", "subscription", "travel", "retail", "other"];
export const SOURCE_LABEL: Record<ReceiptSource, string> = { photo: "Photo", text: "Pasted text", manual: "Typed", email: "Email" };

export type Receipt = {
  id: number; store: string; ts: string; day: string; subtotal: number | null; tax: number | null; tip: number | null;
  total: number; item_count: number | null; currency: string; kind: ReceiptKind | null; source: ReceiptSource;
  payment: string | null; notes: string | null; txn_id: number | null;
};
export type ReceiptLine = {
  id: number; receipt_id: number; position: number; name: string; display_name: string | null; department: string | null;
  qty: number; unit: string | null; unit_price: number | null; price: number; taxable: boolean;
};
const RCOLS = "id,store,ts,day,subtotal,tax,tip,total,item_count,currency,kind,source,payment,notes,txn_id";
const LCOLS = "id,receipt_id,position,name,display_name,department,qty,unit,unit_price,price,taxable";

function ok<T>(r: { data: T | null; error: { message: string } | null }): T {
  if (r.error) throw new Error(r.error.message);
  return r.data as T;
}
const num = (v: unknown) => (v == null ? null : Number(v));
const norm = (r: Receipt): Receipt => ({ ...r, subtotal: num(r.subtotal), tax: num(r.tax), tip: num(r.tip), total: Number(r.total) });

export async function loadReceipts(from?: string, toExclusive?: string): Promise<Receipt[]> {
  let q = supabase.from("receipt").select(RCOLS);
  if (from) q = q.gte("day", from);
  if (toExclusive) q = q.lt("day", toExclusive);
  return (ok(await q.order("ts", { ascending: false }).limit(1000)) as Receipt[]).map(norm);
}
export async function loadReceipt(id: number): Promise<{ receipt: Receipt; lines: ReceiptLine[] } | null> {
  const r = ok(await supabase.from("receipt").select(RCOLS).eq("id", id).maybeSingle()) as Receipt | null;
  if (!r) return null;
  const lines = ok(await supabase.from("receipt_line").select(LCOLS).eq("receipt_id", id).order("position").order("id")) as ReceiptLine[];
  return { receipt: norm(r), lines: lines.map((l) => ({ ...l, qty: Number(l.qty), price: Number(l.price), unit_price: num(l.unit_price) })) };
}
/** bank transaction id -> receipt id, for the "Receipt" link on a transaction row. */
export async function fetchReceiptLinks(): Promise<Map<number, number>> {
  const rows = ok(await supabase.from("receipt").select("id,txn_id").not("txn_id", "is", null).limit(5000)) as { id: number; txn_id: number }[];
  return new Map(rows.map((r) => [r.txn_id, r.id]));
}
/** The optional Gmail scanner, as far as the database shows: connected, and when it last judged a mail. */
export async function gmailStatus(): Promise<{ connected: boolean; lastScan: string | null }> {
  const t = await supabase.from("gmail_token").select("id").limit(1);
  if (t.error || !t.data?.length) return { connected: false, lastScan: null };
  const s = await supabase.from("email_scan").select("scanned_at").order("scanned_at", { ascending: false }).limit(1);
  return { connected: true, lastScan: (s.data?.[0] as { scanned_at: string } | undefined)?.scanned_at ?? null };
}

async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) throw new Error("Signed out. Sign in again.");
  let resp: Response;
  try {
    resp = await fetch(path, {
      method, headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch { throw new Error("Couldn't reach the Finance Tracker server."); }
  const out = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(out.error || `Request failed (${resp.status}).`);
  return out as T;
}

/** What the server sends/accepts for a receipt (day = yyyy-mm-dd, at = HH:MM, both in the configured zone). */
export type ReceiptPayload = {
  store: string; day: string; at?: string | null; total: number | null; subtotal?: number | null; tax?: number | null; tip?: number | null;
  currency?: string; kind?: ReceiptKind | null; source?: ReceiptSource; payment?: string | null; notes?: string | null; item_count?: number | null;
  lines: { name: string; display_name?: string | null; department?: string | null; qty?: number; unit?: string | null; unit_price?: number | null; price: number | null; taxable?: boolean }[];
};
export type Draft = ReceiptPayload & { warning?: string };
export type SaveResult = { receipt_id: number; lines: number; warning?: string | null; txn_id: number | null };

export const readReceipt = (body: { text: string } | { image: string; media_type: string }) =>
  api<{ draft: Draft }>("POST", "/api/receipts/read", body).then((r) => r.draft);
export const saveReceipt = (p: ReceiptPayload) => api<SaveResult>("POST", "/api/receipts", p);
export const updateReceipt = (id: number, p: ReceiptPayload) => api<SaveResult>("PUT", `/api/receipts/${id}`, p);
export const deleteReceipt = (id: number) => api<{ ok: boolean }>("DELETE", `/api/receipts/${id}`);

// ---- turning a chosen file into the request body ----
const MAX_SIDE = 2000;
function toBase64(buf: ArrayBuffer): string {
  let s = "";
  const b = new Uint8Array(buf);
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000));
  return btoa(s);
}
/** A photo or PDF -> {image, media_type}. Large photos are scaled down in the browser first (phone cameras make 5-10 MB files). */
export async function fileBody(file: File): Promise<{ image: string; media_type: string }> {
  if (file.type === "application/pdf") {
    if (file.size > 10 * 1024 * 1024) throw new Error("That PDF is over 10 MB.");
    return { image: toBase64(await file.arrayBuffer()), media_type: "application/pdf" };
  }
  try {
    const bmp = await createImageBitmap(file);
    const scale = Math.min(1, MAX_SIDE / Math.max(bmp.width, bmp.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bmp.width * scale); canvas.height = Math.round(bmp.height * scale);
    canvas.getContext("2d")!.drawImage(bmp, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((res) => canvas.toBlob(res, "image/jpeg", 0.85));
    if (blob) return { image: toBase64(await blob.arrayBuffer()), media_type: "image/jpeg" };
  } catch { /* fall through to the original bytes */ }
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) throw new Error("Use a JPEG, PNG, WebP or PDF file.");
  if (file.size > 5 * 1024 * 1024) throw new Error("That image is over 5 MB and couldn't be shrunk.");
  return { image: toBase64(await file.arrayBuffer()), media_type: file.type };
}

export function parseNum(s: string): number | null | undefined {
  const t = s.replace(/[$,]/g, "").trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : undefined;
}
