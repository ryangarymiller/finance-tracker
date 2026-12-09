import { useEffect, useState } from "react";

export const MODES = [["system", "System"], ["light", "Light"], ["dark", "Dark"]] as const;
export const ACCENTS = [
  ["default", "Teal", "#2f6f5e"], ["blue", "Blue", "#2563a8"], ["green", "Green", "#3f7d2e"],
  ["purple", "Purple", "#7048a8"], ["orange", "Orange", "#b8560f"], ["rose", "Rose", "#b83b5e"],
] as const;
export type Mode = (typeof MODES)[number][0];
export type Accent = (typeof ACCENTS)[number][0];

const MODE_KEY = "fintrack.theme.mode";
const ACCENT_KEY = "fintrack.theme.accent";

function read(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}
function write(key: string, v: string): void {
  try { localStorage.setItem(key, v); } catch { /* private mode: applies for this session only */ }
}

export function getMode(): Mode {
  const v = read(MODE_KEY);
  return MODES.some((m) => m[0] === v) ? (v as Mode) : "system";
}
export function getAccent(): Accent {
  const v = read(ACCENT_KEY);
  return ACCENTS.some((a) => a[0] === v) ? (v as Accent) : "default";
}

/** Resolve the mode, set the html attributes and the browser/status-bar colour. */
export function applyTheme(mode: Mode, accent: Accent): void {
  const dark = mode === "dark" || (mode === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  const el = document.documentElement;
  el.setAttribute("data-mode", dark ? "dark" : "light");
  if (accent === "default") el.removeAttribute("data-accent"); else el.setAttribute("data-accent", accent);
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", dark ? "#15181c" : "#f6f7f9");
}

export function useTheme() {
  const [mode, setModeState] = useState<Mode>(getMode);
  const [accent, setAccentState] = useState<Accent>(getAccent);
  useEffect(() => {
    applyTheme(mode, accent);
    if (mode !== "system") return;
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const on = () => applyTheme(mode, accent);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [mode, accent]);
  return {
    mode, accent,
    setMode: (m: Mode) => { write(MODE_KEY, m); setModeState(m); },
    setAccent: (a: Accent) => { write(ACCENT_KEY, a); setAccentState(a); },
  };
}

/** The live accent colour, for canvas/SVG code that can't use CSS variables. */
export function accentColor(): string {
  return getComputedStyle(document.documentElement).getPropertyValue("--color-accent").trim() || "#2f6f5e";
}
