import { useEffect, useState } from "react";

/** Hash URL builders for the things that have a deep link. */
export const to = {
  txn: (id: number) => `#/txn/${id}`,
  account: (id: number) => `#/account/${id}`,
  merchant: (m: string) => `#/merchant/${encodeURIComponent(m)}`,
  category: (c: string) => `#/category/${encodeURIComponent(c)}`,
};

/** The hash split into path segments: "#/txn/5" -> ["txn", "5"]. Re-renders on navigation. */
export function useHashParts(): string[] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("?")[0].split("/").filter(Boolean).map(decodeURIComponent);
  const [parts, setParts] = useState(read);
  useEffect(() => {
    const on = () => setParts(read());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return parts;
}

/** Scroll an element (by DOM id) into view once it exists; used after a deep link loads its list. */
export function useScrollTo(domId: string | null, ready: boolean) {
  useEffect(() => {
    if (!domId || !ready) return;
    const t = setTimeout(() => document.getElementById(domId)?.scrollIntoView({ block: "center", behavior: "smooth" }), 60);
    return () => clearTimeout(t);
  }, [domId, ready]);
}
