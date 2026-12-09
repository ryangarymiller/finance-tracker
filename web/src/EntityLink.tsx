import type { ReactNode } from "react";

/**
 * One consistent link to an entity's view (person, place, book, day, merchant...).
 * Inherits the surrounding text colour, turns accent and underlines on hover/focus.
 * Never put it inside a <button> or another <a>; beside a clickable row is fine.
 */
export default function EntityLink(props: { to: string | null | undefined; children: ReactNode; className?: string; title?: string; accent?: boolean }) {
  if (!props.to) return <>{props.children}</>;
  return (
    <a href={props.to} title={props.title}
      className={`underline-offset-2 hover:text-accent hover:underline focus-visible:text-accent focus-visible:underline ${props.accent ? "text-accent" : ""} ${props.className ?? ""}`}>
      {props.children}
    </a>
  );
}
