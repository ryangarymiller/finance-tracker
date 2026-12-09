import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { type Account, errText, fmtMoney, todayStr } from "./moneyData";
import { type NwPoint, type Snap, fetchSnapshots, netWorthSeries } from "./moneyExtras";
import { dayLabel } from "./localDay";
import { niceMax } from "./chartUtils";

const RANGES = [30, 90, 365, 0] as const; // 0 = all
const rangeText = (r: number) => (r ? `${r}d` : "All");
const compact = (v: number) => (Math.abs(v) >= 1000 ? `${v < 0 ? "−" : ""}$${Math.round(Math.abs(v) / 100) / 10}k` : `${v < 0 ? "−" : ""}$${Math.round(Math.abs(v))}`);

export default function MoneyNetWorth(props: { accounts: Account[] }) {
  const [snaps, setSnaps] = useState<Snap[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [range, setRange] = useState<(typeof RANGES)[number]>(90);
  const [view, setView] = useState<"net" | "split">("net");
  const [sel, setSel] = useState<number | null>(null);
  useEffect(() => { fetchSnapshots().then(setSnaps).catch((e) => setErr(errText(e))); }, []);

  if (err) return <p role="alert" className="text-sm text-danger">{err}</p>;
  if (!snaps) return null;
  const all = netWorthSeries(props.accounts, snaps, todayStr());
  const series = range ? all.slice(-range) : all;
  const cur = series[series.length - 1];
  if (!cur) return null;
  const at = sel != null && series[sel] ? series[sel] : cur;
  const first = series[0];
  const delta = cur.net - first.net;

  return (
    <section className="rounded-2xl border border-line bg-card p-4">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold">Net worth</h2>
          <p className="mt-1 text-2xl font-semibold tabular-nums">{fmtMoney(cur.net)}</p>
          {series.length > 1 && (
            <p className={`text-xs tabular-nums ${delta === 0 ? "text-muted" : delta > 0 ? "text-accent" : "text-danger"}`}>
              {delta === 0 ? "unchanged" : `${delta > 0 ? "+" : "−"}${fmtMoney(Math.abs(delta))}`} since {dayLabel(first.day, { month: "short", day: "numeric" })}
            </p>
          )}
        </div>
        <div role="group" aria-label="Range" className="flex shrink-0 gap-1">
          {RANGES.map((r) => (
            <button key={r} aria-pressed={range === r} onClick={() => { setRange(r); setSel(null); }}
              className={`rounded-lg px-2 py-1 text-xs ${range === r ? "bg-accent-soft font-medium text-accent" : "text-muted hover:text-ink"}`}>{rangeText(r)}</button>
          ))}
        </div>
      </div>

      <div role="group" aria-label="Chart" className="mt-3 flex gap-1">
        {([["net", "Net worth"], ["split", "Assets & debts"]] as const).map(([k, label]) => (
          <button key={k} aria-pressed={view === k} onClick={() => setView(k)}
            className={`rounded-lg px-2 py-1 text-xs ${view === k ? "bg-accent-soft font-medium text-accent" : "text-muted hover:text-ink"}`}>{label}</button>
        ))}
      </div>

      {series.length < 3
        ? <p className="mt-3 rounded-xl bg-paper p-3 text-xs text-muted">
            {series.length < 2 ? "Balance history starts today" : "Balance history is only a couple of days old"}. The chart fills in as the bank sync records one snapshot a day.
          </p>
        : <Chart series={series} sel={sel} onSel={setSel} view={view} />}
      {series.some((p) => p.est) && (
        <p className="mt-2 text-xs text-muted">
          Dashed = estimated. Before {dayLabel(series.find((p) => !p.est)?.day ?? cur.day, { month: "short", day: "numeric" })} cash and cards are rebuilt from transactions; investments and loans are held at their earliest known balance, so real market moves are not shown.
        </p>
      )}

      <div className="mt-3 flex items-baseline justify-between text-xs text-muted">
        <span>{sel == null ? "Today" : dayLabel(at.day)}{at.est ? " (est.)" : ""}{sel != null && <button className="ml-2 text-accent" onClick={() => setSel(null)}>today</button>}</span>
        <span>tap the chart to see another day</span>
      </div>
      <dl className="mt-1 grid grid-cols-2 gap-2">
        {([["Assets", at.assets, false], ["Debts", at.debts, true]] as const).map(([k, v, debt]) => (
          <div key={k} className="rounded-xl bg-paper px-3 py-2">
            <dt className="text-xs font-medium text-muted">{k}</dt>
            <dd className={`font-semibold tabular-nums ${debt && v ? "text-danger" : ""}`}>{debt && v ? "−" : ""}{fmtMoney(v)}</dd>
          </div>
        ))}
        {([["Cash", at.cash, false], ["Investments", at.investments, false], ["Credit cards", at.cards, true], ["Loans", at.loans, true]] as const).map(([k, v, debt]) => (
          <div key={k} className="rounded-xl bg-paper px-3 py-2">
            <dt className="text-xs text-muted">{k}</dt>
            <dd className={`font-semibold tabular-nums ${debt && v ? "text-danger" : ""}`}>{debt && v ? "−" : ""}{fmtMoney(v)}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function Chart(props: { series: NwPoint[]; sel: number | null; onSel: (i: number | null) => void; view: "net" | "split" }) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current; if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.floor(e.contentRect.width)));
    ro.observe(el); return () => ro.disconnect();
  }, []);
  const { series, sel } = props;
  const n = series.length, H = 150, L = 44, R = 8, T = 8, B = 20;
  const split = props.view === "split";
  const lines: { key: "net" | "assets" | "debts"; color: string; label: string }[] = split
    ? [{ key: "assets", color: "var(--color-accent)", label: "Assets" }, { key: "debts", color: "var(--color-danger)", label: "Debts" }]
    : [{ key: "net", color: "var(--color-accent)", label: "Net worth" }];
  const vals = lines.flatMap((l) => series.map((p) => p[l.key]));
  let lo = split ? Math.min(0, ...vals) : Math.min(...vals), hi = Math.max(...vals);
  if (hi - lo < 1) { hi += 50; lo -= 50; }
  const pad = (hi - lo) * 0.1; lo -= pad; hi += pad;
  const step = niceMax((hi - lo) / 3);
  const gridLo = Math.ceil(lo / step) * step;
  const grid: number[] = [];
  for (let g = gridLo; g <= hi; g += step) grid.push(g);
  const pw = Math.max(w - L - R, 10);
  const x = (i: number) => L + (i * pw) / (n - 1);
  const y = (v: number) => T + ((hi - v) * (H - T - B)) / (hi - lo);
  // A segment is dashed when either end is estimated.
  const path = (key: "net" | "assets" | "debts", est: boolean) => series.map((p, i) => {
    if (i === 0 || (series[i - 1].est || p.est) !== est) return "";
    return `M${x(i - 1).toFixed(1)},${y(series[i - 1][key]).toFixed(1)}L${x(i).toFixed(1)},${y(p[key]).toFixed(1)}`;
  }).join("");
  const ticks = [0, Math.round((n - 1) / 2), n - 1];

  function move(e: PointerEvent<SVGSVGElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    props.onSel(Math.min(Math.max(Math.round(((e.clientX - r.left - L) / pw) * (n - 1)), 0), n - 1));
  }
  function key(e: KeyboardEvent<SVGSVGElement>) {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    props.onSel(Math.min(Math.max((sel ?? n - 1) + (e.key === "ArrowLeft" ? -1 : 1), 0), n - 1));
  }
  return (
    <div ref={ref} className="mt-3">
      {split && (
        <div className="mb-1 flex gap-3 text-xs text-muted">
          {lines.map((l) => <span key={l.key} className="flex items-center gap-1"><span className="inline-block h-0.5 w-3" style={{ background: l.color }} />{l.label}</span>)}
        </div>
      )}
      {w > 0 && (
        <svg width={w} height={H} role="img" tabIndex={0} className="block touch-pan-y outline-none"
          aria-label={`${split ? "Assets and debts" : "Net worth"} by day. Use arrow keys to read values.`} onPointerDown={move} onPointerMove={(e) => { if (e.buttons || e.pointerType === "mouse") move(e); }} onKeyDown={key}>
          {grid.map((g) => (
            <g key={g}>
              <line x1={L} x2={w - R} y1={y(g)} y2={y(g)} stroke="var(--color-line)" />
              <text x={L - 6} y={y(g)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--color-muted)" className="tabular-nums">{compact(g)}</text>
            </g>
          ))}
          {ticks.map((i, k) => (
            <text key={i} x={x(i)} y={H - 5} fontSize={11} fill="var(--color-muted)" textAnchor={k === 0 ? "start" : k === 2 ? "end" : "middle"}>
              {dayLabel(series[i].day, { month: "short", day: "numeric" })}
            </text>
          ))}
          {sel != null && <line x1={x(sel)} x2={x(sel)} y1={T} y2={H - B} stroke="var(--color-muted)" />}
          {lines.map((l) => (
            <g key={l.key} fill="none" stroke={l.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round">
              <path d={path(l.key, true)} strokeDasharray="4 4" />
              <path d={path(l.key, false)} />
            </g>
          ))}
          {lines.map((l) => (n <= 14 || sel != null) && series.map((p, i) => (n <= 14 || i === sel) && (
            <circle key={l.key + p.day} cx={x(i)} cy={y(p[l.key])} r={4} fill={l.color} stroke="var(--color-card)" strokeWidth={2} />
          )))}
        </svg>
      )}
    </div>
  );
}
