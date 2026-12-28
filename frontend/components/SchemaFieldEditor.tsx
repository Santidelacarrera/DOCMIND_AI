"use client";

import {
  KIND_LABELS,
  NORMALIZER_LABELS,
  NORMALIZERS_BY_KIND,
  changeKind,
  moveField,
  newField,
  type EditorField,
  type FieldKind,
  type Normalizer,
} from "../lib/schemaEditor";

const TOP_KINDS: FieldKind[] = ["text", "number", "amount", "date", "rut", "boolean", "choice", "list"];
const SUB_KINDS: FieldKind[] = ["text", "number", "amount", "date", "rut", "boolean", "choice"];

const small = { fontSize: 12, color: "var(--ink-tertiary)" } as const;
const row = { display: "grid", gap: 8, gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))" } as const;

/** Editor visual de una lista de campos. `prefix` arma la ruta de cada campo para ubicar sus errores. */
export default function SchemaFieldEditor({
  fields,
  onChange,
  errorsFor,
  prefix = "",
  topLevel = true,
}: {
  fields: EditorField[];
  onChange: (fields: EditorField[]) => void;
  errorsFor: (path: string) => string[];
  prefix?: string;
  topLevel?: boolean;
}) {
  const update = (index: number, patch: Partial<EditorField>) =>
    onChange(fields.map((f, i) => (i === index ? { ...f, ...patch } : f)));
  const kinds = topLevel ? TOP_KINDS : SUB_KINDS;

  return (
    <div className="stack" style={{ gap: 10 }}>
      {fields.map((field, index) => {
        const path = prefix ? `${prefix}.${field.name || "?"}` : field.name;
        const errors = errorsFor(path);
        const id = `campo-${field.key}`;
        return (
          <fieldset
            key={field.key}
            className="card"
            aria-describedby={errors.length ? `${id}-errores` : undefined}
            style={{
              padding: 12,
              minWidth: 0, // un fieldset mide min-content por defecto y desborda en pantallas angostas
              display: "grid",
              gap: 8,
              borderColor: errors.length ? "var(--danger-border)" : undefined,
            }}
          >
            <legend style={{ fontWeight: 600, fontSize: 13 }}>
              {topLevel ? `Campo ${index + 1}` : `Subcampo ${index + 1}`}
              {field.name ? `: ${field.name}` : ""}
            </legend>
            <div className="toolbar" style={{ justifyContent: "space-between" }}>
              <div className="toolbar">
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  onClick={() => onChange(moveField(fields, index, -1))}
                  disabled={index === 0}
                  aria-label={`Subir ${field.name || "campo"}`}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  onClick={() => onChange(moveField(fields, index, 1))}
                  disabled={index === fields.length - 1}
                  aria-label={`Bajar ${field.name || "campo"}`}
                >
                  ↓
                </button>
              </div>
              <button
                type="button"
                className="btn-danger btn-sm"
                onClick={() => onChange(fields.filter((_, i) => i !== index))}
              >
                Quitar
              </button>
            </div>

            <div style={row}>
              <label>
                Nombre (identificador)
                <input
                  type="text"
                  value={field.name}
                  onChange={(e) => update(index, { name: e.target.value })}
                  placeholder="ej. monto_total"
                  spellCheck={false}
                  autoComplete="off"
                  maxLength={64}
                />
              </label>
              {field.kind === "custom" ? (
                <div style={small}>Campo avanzado: se conserva tal como está en el JSON.</div>
              ) : (
                <>
                  <label>
                    Etiqueta
                    <input
                      type="text"
                      value={field.label}
                      onChange={(e) => update(index, { label: e.target.value })}
                      placeholder="ej. Monto total"
                      maxLength={160}
                    />
                  </label>
                  <label>
                    Tipo
                    <select
                      value={field.kind}
                      onChange={(e) => onChange(fields.map((f, i) => (i === index ? changeKind(f, e.target.value as FieldKind) : f)))}
                    >
                      {kinds.map((k) => (
                        <option key={k} value={k}>
                          {KIND_LABELS[k]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label style={{ display: "flex", alignItems: "center", gap: 6, alignSelf: "end" }}>
                    <input
                      type="checkbox"
                      checked={field.required}
                      onChange={(e) => update(index, { required: e.target.checked })}
                      style={{ width: "auto" }}
                    />
                    Obligatorio
                  </label>
                </>
              )}
            </div>

            {field.kind === "custom" ? (
              <pre style={{ ...small, whiteSpace: "pre-wrap", overflowWrap: "anywhere", margin: 0 }}>{JSON.stringify(field.raw, null, 2)}</pre>
            ) : (
              <>
                <label>
                  Descripción para el extractor
                  <textarea
                    rows={2}
                    value={field.description}
                    onChange={(e) => update(index, { description: e.target.value })}
                    placeholder="Qué dato es y dónde suele aparecer. El modelo la lee; no pongas datos reales."
                    maxLength={1000}
                  />
                </label>

                <div style={row}>
                  {field.kind === "text" && (
                    <label>
                      Patrón (regex, Python)
                      <input
                        type="text"
                        value={field.pattern}
                        onChange={(e) => update(index, { pattern: e.target.value })}
                        placeholder="ej. ^F-\d+(?!\n)$"
                        spellCheck={false}
                      />
                    </label>
                  )}
                  {(field.kind === "text" || field.kind === "choice") && (
                    <label>
                      Largo máximo
                      <input
                        type="text"
                        inputMode="numeric"
                        value={field.maxLength}
                        onChange={(e) => update(index, { maxLength: e.target.value })}
                      />
                    </label>
                  )}
                  {(field.kind === "number" || field.kind === "amount") && (
                    <>
                      <label>
                        Mínimo
                        <input
                          type="text"
                          inputMode="decimal"
                          value={field.minimum}
                          onChange={(e) => update(index, { minimum: e.target.value })}
                        />
                      </label>
                      <label>
                        Máximo
                        <input
                          type="text"
                          inputMode="decimal"
                          value={field.maximum}
                          onChange={(e) => update(index, { maximum: e.target.value })}
                        />
                      </label>
                    </>
                  )}
                  {field.kind === "number" && (
                    <label style={{ display: "flex", alignItems: "center", gap: 6, alignSelf: "end" }}>
                      <input
                        type="checkbox"
                        checked={field.integer}
                        onChange={(e) => update(index, { integer: e.target.checked })}
                        style={{ width: "auto" }}
                      />
                      Solo enteros
                    </label>
                  )}
                  {field.kind === "list" && (
                    <label>
                      Máximo de elementos
                      <input
                        type="text"
                        inputMode="numeric"
                        value={field.maxItems}
                        onChange={(e) => update(index, { maxItems: e.target.value })}
                      />
                    </label>
                  )}
                  {topLevel && (
                    <>
                      <label>
                        Confianza mínima (0 a 1)
                        <input
                          type="text"
                          inputMode="decimal"
                          value={field.minConfidence}
                          onChange={(e) => update(index, { minConfidence: e.target.value })}
                          placeholder="vacío = la de la organización"
                        />
                      </label>
                      {NORMALIZERS_BY_KIND[field.kind].length > 1 || NORMALIZERS_BY_KIND[field.kind][0] ? (
                        <label>
                          Normalización
                          <select
                            value={field.normalize}
                            onChange={(e) => update(index, { normalize: e.target.value as Normalizer })}
                          >
                            {NORMALIZERS_BY_KIND[field.kind].map((n) => (
                              <option key={n || "none"} value={n}>
                                {NORMALIZER_LABELS[n]}
                              </option>
                            ))}
                          </select>
                        </label>
                      ) : null}
                    </>
                  )}
                </div>

                {field.kind === "choice" && (
                  <div className="stack" style={{ gap: 6 }}>
                    <span style={{ fontSize: 13 }}>Opciones</span>
                    {field.options.map((option, oi) => (
                      <div key={oi} className="toolbar">
                        <input
                          type="text"
                          aria-label={`Opción ${oi + 1} de ${field.name || "campo"}`}
                          value={option}
                          style={{ flex: 1, minWidth: 0 }}
                          onChange={(e) =>
                            update(index, { options: field.options.map((o, j) => (j === oi ? e.target.value : o)) })
                          }
                          maxLength={200}
                        />
                        <button
                          type="button"
                          className="btn-secondary btn-sm"
                          onClick={() => update(index, { options: field.options.filter((_, j) => j !== oi) })}
                        >
                          Quitar opción
                        </button>
                      </div>
                    ))}
                    <div>
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        onClick={() => update(index, { options: [...field.options, ""] })}
                      >
                        Agregar opción
                      </button>
                    </div>
                  </div>
                )}

                {field.kind === "list" && (
                  <div className="stack" style={{ gap: 6, paddingLeft: 12, borderLeft: "2px solid var(--border-subtle)" }}>
                    <span style={{ fontSize: 13 }}>Subcampos de cada elemento</span>
                    <SchemaFieldEditor
                      fields={field.items}
                      onChange={(items) => update(index, { items })}
                      errorsFor={errorsFor}
                      prefix={path}
                      topLevel={false}
                    />
                  </div>
                )}
              </>
            )}

            {errors.length > 0 && (
              <ul id={`${id}-errores`} className="error" role="alert" style={{ margin: 0, padding: "8px 12px 8px 26px", borderRadius: 6 }}>
                {errors.map((message, i) => (
                  <li key={i}>{message}</li>
                ))}
              </ul>
            )}
          </fieldset>
        );
      })}
      <div>
        <button
          type="button"
          className="btn-secondary btn-sm"
          onClick={() => onChange([...fields, newField("text")])}
        >
          {topLevel ? "Agregar campo" : "Agregar subcampo"}
        </button>
      </div>
    </div>
  );
}
