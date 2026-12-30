"use client";

import { useEffect, useRef, useState } from "react";
import "./confirm.css";

/**
 * Asks before taking something away, in the same row and not in a window. `onConfirm` answers null when it
 * worked (the row goes away by itself) or what went wrong, which stays here beside the question.
 */
export default function ConfirmInRow({
  question,
  action,
  onConfirm,
  onCancel,
}: {
  question: string;
  action: string;
  onConfirm: () => Promise<string | null>;
  onCancel: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    ref.current?.scrollIntoView({ block: "nearest" });
    ref.current?.querySelector<HTMLButtonElement>("[data-cancel]")?.focus({ preventScroll: true });
  }, []);

  function cancel() {
    // Back to the menu it was opened from.
    ref.current?.closest("li")?.querySelector<HTMLElement>(".row-menu summary")?.focus();
    onCancel();
  }

  async function confirm() {
    setBusy(true);
    setError(null);
    const problem = await onConfirm().catch(() => "No hay conexión. Prueba de nuevo en un momento.");
    setBusy(false);
    setError(problem);
  }

  return (
    <div
      ref={ref}
      className="confirm-row"
      role="group"
      aria-label={question}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !busy) cancel();
      }}
    >
      <p>{question}</p>
      <div className="toolbar">
        <button type="button" className="btn-danger btn-sm" disabled={busy} onClick={() => void confirm()}>
          {action}
        </button>
        <button type="button" className="btn-ghost btn-sm" data-cancel disabled={busy} onClick={cancel}>
          Cancelar
        </button>
      </div>
      {error && (
        <p className="confirm-row-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
