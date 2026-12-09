import { ACCENTS, MODES, useTheme } from "./theme";

export default function ThemePicker() {
  const { mode, accent, setMode, setAccent } = useTheme();
  return (
    <div className="mt-3 w-full border-t border-line pt-3">
      <div className="label">Color scheme</div>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <div role="radiogroup" aria-label="Color scheme" className="flex gap-2">
          {MODES.map(([v, label]) => (
            <button key={v} type="button" role="radio" aria-checked={mode === v} onClick={() => setMode(v)}
              className={`rounded-full border px-3 py-1 text-sm ${mode === v
                ? "border-accent bg-accent-soft text-ink" : "border-line text-muted hover:text-ink"}`}>{label}</button>
          ))}
        </div>
        <div role="radiogroup" aria-label="Accent color" className="flex items-center gap-2">
          {ACCENTS.map(([v, label, hex]) => (
            <button key={v} type="button" role="radio" aria-checked={accent === v} aria-label={label} title={label}
              onClick={() => setAccent(v)} style={{ background: hex }}
              className={`h-7 w-7 rounded-full border-2 ${accent === v ? "border-ink" : "border-card ring-1 ring-line"}`} />
          ))}
        </div>
      </div>
    </div>
  );
}
