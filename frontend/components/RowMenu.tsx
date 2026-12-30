"use client";

import { useEffect, useRef, type ReactNode } from "react";

/** What can be done with one row, kept out of sight until someone asks. `label` says whose menu it is. */
export default function RowMenu({ label, children }: { label: string; children: ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    const close = (e: Event) => {
      const menu = ref.current;
      if (!menu?.open) return;
      if (e instanceof KeyboardEvent) {
        if (e.key !== "Escape") return;
        menu.open = false;
        menu.querySelector("summary")?.focus();
      } else if (!menu.contains(e.target as Node)) {
        menu.open = false;
      }
    };
    const events = ["pointerdown", "focusin", "keydown"];
    events.forEach((name) => document.addEventListener(name, close));
    return () => events.forEach((name) => document.removeEventListener(name, close));
  }, []);

  return (
    <details className="row-menu" ref={ref}>
      <summary aria-label={label}>
        <span aria-hidden="true" />
      </summary>
      <div
        onClick={() => {
          if (ref.current) ref.current.open = false;
        }}
      >
        {children}
      </div>
    </details>
  );
}
