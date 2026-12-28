"use client";

// Export control (M16): a format selector and a button that downloads the file from the real endpoint and
// shows any error, or a truncation warning, next to it.
import { useId, useState } from "react";
import { api } from "../lib/api";
import { downloadExport, saveBlob } from "../lib/exporting";

export default function ExportButton<F extends string>({
  formats,
  pathFor,
  fallbackName,
  label,
  disabled = false,
}: {
  formats: Array<{ format: F; label: string }>;
  pathFor: (format: F) => string;
  fallbackName: (format: F) => string;
  label: string;
  disabled?: boolean;
}) {
  const selectId = useId();
  const [format, setFormat] = useState<F>(formats[0].format);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    setWarning(null);
    try {
      const result = await downloadExport((path) => api(path), pathFor(format), fallbackName(format), saveBlob);
      if (result.truncated) {
        setWarning(
          `La exportación se cortó en ${result.rows ?? "el máximo de"} filas; acota los filtros para obtener el resto.`,
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo exportar.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="export-control" style={{ display: "flex", gap: 8, alignItems: "flex-end", flexWrap: "wrap" }}>
      <label htmlFor={selectId} style={{ minWidth: 150 }}>
        {label}
        <select id={selectId} value={format} onChange={(e) => setFormat(e.target.value as F)} disabled={busy}>
          {formats.map((f) => (
            <option key={f.format} value={f.format}>
              {f.label}
            </option>
          ))}
        </select>
      </label>
      <button type="button" className="btn btn-secondary" onClick={() => void run()} disabled={busy || disabled}>
        {busy ? "Exportando..." : "Exportar"}
      </button>
      {error && (
        <p role="alert" style={{ color: "var(--danger, #b42318)", fontSize: 12.5, margin: 0, flexBasis: "100%" }}>
          {error}
        </p>
      )}
      {warning && (
        <p role="status" style={{ color: "var(--warn, #b54708)", fontSize: 12.5, margin: 0, flexBasis: "100%" }}>
          {warning}
        </p>
      )}
    </div>
  );
}
