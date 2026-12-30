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

/**
 * Editor visual de una lista de datos: un renglón por dato, con lo menos usado plegado. `prefix` arma la
 * ruta de cada campo para ubicar sus errores. Los estilos (`schemas-*`) viven en app/schemas/schemas.css.
 */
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
  const thing = topLevel ? "Dato" : "Columna";

  return (
    <div className="schemas-fields">
      {fields.map((field, index) => {
        const path = prefix ? `${prefix}.${field.name || "?"}` : field.name;
        const errors = errorsFor(path);
        const id = `campo-${field.key}`;
        const called = field.label || field.name || `${thing.toLowerCase()} ${index + 1}`;
        const normalizers = NORMALIZERS_BY_KIND[field.kind];
        return (
          <fieldset
            key={field.key}
            className={errors.length ? "schemas-field wrong" : "schemas-field"}
            aria-describedby={errors.length ? `${id}-errores` : undefined}
          >
            <legend className="sr-only">
              {thing} {index + 1}: {called}
            </legend>

            {errors.length > 0 && (
              <div id={`${id}-errores`} className="error schemas-problems" role="alert">
                {errors.map((message, i) => (
                  <p key={i}>{message}</p>
                ))}
              </div>
            )}

            <div className="schemas-field-main">
              {field.kind !== "custom" && (
                <label>
                  {thing}
                  <input
                    type="text"
                    value={field.label}
                    onChange={(e) => update(index, { label: e.target.value })}
                    placeholder={topLevel ? "Monto total" : "Precio unitario"}
                    maxLength={160}
                  />
                </label>
              )}
              <label>
                Nombre interno
                <input
                  type="text"
                  value={field.name}
                  onChange={(e) => update(index, { name: e.target.value })}
                  placeholder={topLevel ? "monto_total" : "precio_unitario"}
                  spellCheck={false}
                  autoComplete="off"
                  maxLength={64}
                />
              </label>
              {field.kind === "custom" ? (
                <p>Definido en JSON. Se conserva tal como está.</p>
              ) : (
                <>
                  <label>
                    Qué es
                    <select
                      value={field.kind}
                      onChange={(e) =>
                        onChange(fields.map((f, i) => (i === index ? changeKind(f, e.target.value as FieldKind) : f)))
                      }
                    >
                      {kinds.map((k) => (
                        <option key={k} value={k}>
                          {KIND_LABELS[k]}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="inline-check">
                    <input
                      type="checkbox"
                      checked={field.required}
                      onChange={(e) => update(index, { required: e.target.checked })}
                    />
                    Obligatorio
                  </label>
                </>
              )}
              <div className="toolbar">
                {fields.length > 1 && (
                  <>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      onClick={() => onChange(moveField(fields, index, -1))}
                      disabled={index === 0}
                      aria-label={`Subir ${called}`}
                    >
                      Subir
                    </button>
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      onClick={() => onChange(moveField(fields, index, 1))}
                      disabled={index === fields.length - 1}
                      aria-label={`Bajar ${called}`}
                    >
                      Bajar
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="btn-ghost btn-sm danger"
                  aria-label={`Quitar ${called}`}
                  onClick={() => onChange(fields.filter((_, i) => i !== index))}
                >
                  Quitar
                </button>
              </div>
            </div>

            {field.kind === "custom" ? (
              <pre>{JSON.stringify(field.raw, null, 2)}</pre>
            ) : (
              <>
                {field.kind === "choice" && (
                  <div className="schemas-choice">
                    <span>Opciones posibles</span>
                    {field.options.map((option, oi) => (
                      <div key={oi} className="toolbar">
                        <input
                          type="text"
                          aria-label={`Opción ${oi + 1} de ${called}`}
                          value={option}
                          onChange={(e) =>
                            update(index, { options: field.options.map((o, j) => (j === oi ? e.target.value : o)) })
                          }
                          maxLength={200}
                        />
                        <button
                          type="button"
                          className="btn-ghost btn-sm danger"
                          aria-label={`Quitar la opción ${oi + 1} de ${called}`}
                          onClick={() => update(index, { options: field.options.filter((_, j) => j !== oi) })}
                        >
                          Quitar
                        </button>
                      </div>
                    ))}
                    <button
                      type="button"
                      className="btn-ghost btn-sm"
                      onClick={() => update(index, { options: [...field.options, ""] })}
                    >
                      Agregar opción
                    </button>
                  </div>
                )}

                {field.kind === "list" && (
                  <div className="schemas-columns">
                    <p>Columnas de la tabla</p>
                    <SchemaFieldEditor
                      fields={field.items}
                      onChange={(items) => update(index, { items })}
                      errorsFor={errorsFor}
                      prefix={path}
                      topLevel={false}
                    />
                  </div>
                )}

                {/* Opens by itself when what has to be corrected may be inside. */}
                <details className="schemas-field-more" open={errors.some((m) => !m.includes("nombre interno"))}>
                  <summary>{topLevel ? "Dónde aparece y cuándo revisarlo" : "Dónde aparece y qué se acepta"}</summary>
                  <div className="schemas-field-options">
                    <label className="full">
                      Dónde aparece o cómo reconocerlo
                      <textarea
                        rows={2}
                        value={field.description}
                        onChange={(e) => update(index, { description: e.target.value })}
                        placeholder="Al pie de la factura, junto a la palabra Total. No pongas datos reales: esto se manda al modelo que lee."
                        maxLength={1000}
                      />
                    </label>
                    {topLevel && (
                      <label>
                        Confianza mínima, de 0 a 1
                        <input
                          type="text"
                          inputMode="decimal"
                          value={field.minConfidence}
                          onChange={(e) => update(index, { minConfidence: e.target.value })}
                          placeholder="La de siempre"
                        />
                      </label>
                    )}
                    {topLevel && (normalizers.length > 1 || normalizers[0]) && (
                      <label>
                        Cómo se guarda
                        <select
                          value={field.normalize}
                          onChange={(e) => update(index, { normalize: e.target.value as Normalizer })}
                        >
                          {normalizers.map((n) => (
                            <option key={n || "none"} value={n}>
                              {NORMALIZER_LABELS[n]}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {(field.kind === "number" || field.kind === "amount") && (
                      <>
                        <label>
                          Mínimo que se acepta
                          <input
                            type="text"
                            inputMode="decimal"
                            value={field.minimum}
                            onChange={(e) => update(index, { minimum: e.target.value })}
                          />
                        </label>
                        <label>
                          Máximo que se acepta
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
                      <label className="inline-check">
                        <input
                          type="checkbox"
                          checked={field.integer}
                          onChange={(e) => update(index, { integer: e.target.checked })}
                        />
                        Solo números enteros
                      </label>
                    )}
                    {(field.kind === "text" || field.kind === "choice") && (
                      <label>
                        Largo máximo, en letras
                        <input
                          type="text"
                          inputMode="numeric"
                          value={field.maxLength}
                          onChange={(e) => update(index, { maxLength: e.target.value })}
                        />
                      </label>
                    )}
                    {field.kind === "list" && (
                      <label>
                        Máximo de filas
                        <input
                          type="text"
                          inputMode="numeric"
                          value={field.maxItems}
                          onChange={(e) => update(index, { maxItems: e.target.value })}
                        />
                      </label>
                    )}
                    {field.kind === "text" && (
                      <label>
                        Expresión regular que debe cumplir
                        <input
                          type="text"
                          value={field.pattern}
                          onChange={(e) => update(index, { pattern: e.target.value })}
                          placeholder="^F-\d+(?!\n)$"
                          spellCheck={false}
                        />
                      </label>
                    )}
                  </div>
                </details>
              </>
            )}
          </fieldset>
        );
      })}
      <button type="button" className="btn-secondary btn-sm schemas-add" onClick={() => onChange([...fields, newField("text")])}>
        {topLevel ? "Agregar dato" : "Agregar columna"}
      </button>
    </div>
  );
}
