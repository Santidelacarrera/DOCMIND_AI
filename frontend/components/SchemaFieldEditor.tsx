"use client";

import { useState } from "react";
import { internalName } from "../app/schemas/internalName";
import { fieldLabel } from "../lib/fieldLabels";
import RowMenu from "./RowMenu";
import {
  KIND_LABELS,
  NAMELESS,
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

const DETAILS: Partial<Record<FieldKind, string>> = { choice: "Opciones y detalles", list: "Columnas y detalles" };

/**
 * Editor visual de una lista de datos: un renglón por dato, con su nombre y su tipo. Lo demás se abre desde
 * el menú de la fila. `prefix` arma la ruta de cada campo para ubicar sus errores. Los estilos (`schemas-*`) viven en app/schemas/schemas.css.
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
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  // Rows born here take their internal name from the one people read, until someone writes it by hand. Those
  // of a saved list never do: rules and filters may already be using that name.
  const [following, setFollowing] = useState<ReadonlySet<string>>(new Set());
  const [added, setAdded] = useState<string | null>(null);
  const put = (set: ReadonlySet<string>, key: string, on: boolean) => {
    const next = new Set(set);
    if (on) next.add(key);
    else next.delete(key);
    return next;
  };

  const update = (index: number, patch: Partial<EditorField>) =>
    onChange(fields.map((f, i) => (i === index ? { ...f, ...patch } : f)));
  const kinds = topLevel ? TOP_KINDS : SUB_KINDS;
  const thing = topLevel ? "Dato" : "Columna";

  function rename(index: number, label: string) {
    const { key, name } = fields[index];
    if (name && !following.has(key)) return update(index, { label });
    setFollowing(put(following, key, true));
    const taken = fields.filter((_, i) => i !== index).map((f) => f.name);
    update(index, { label, name: internalName(label, taken) });
  }

  function chooseKind(index: number, kind: FieldKind) {
    onChange(fields.map((f, i) => (i === index ? changeKind(f, kind) : f)));
    // These two are nothing until their options or columns are written.
    if (kind === "choice" || kind === "list") setOpened(put(opened, fields[index].key, true));
  }

  function add() {
    const field = newField("text");
    setAdded(field.key);
    onChange([...fields, field]);
  }

  return (
    <div className="schemas-fields">
      {fields.length > 0 && (
        <div className="schemas-field-main schemas-head" aria-hidden="true">
          <span>{thing}</span>
          <span>Tipo</span>
        </div>
      )}
      {fields.map((field, index) => {
        const path = prefix ? `${prefix}.${field.name || "?"}` : field.name;
        const errors = errorsFor(path);
        const id = `campo-${field.key}`;
        const known = field.name ? fieldLabel(field.name) : "";
        const called = field.label || known || `${thing.toLowerCase()} ${index + 1}`;
        const wrongInside = field.items.some((item) => errorsFor(`${path}.${item.name || "?"}`).length > 0);
        const open = opened.has(field.key) || wrongInside || errors.some((m) => m !== NAMELESS);
        const detailsText = open ? "Cerrar detalles" : (DETAILS[field.kind] ?? "Detalles");
        const inside =
          field.kind === "choice"
            ? field.options.filter(Boolean).join(", ")
            : field.kind === "list"
              ? field.items.map((f) => f.label || fieldLabel(f.name)).filter(Boolean).join(", ")
              : "";
        const normalizers = NORMALIZERS_BY_KIND[field.kind];
        const nameInput = (
          <label>
            Nombre interno
            <input
              type="text"
              value={field.name}
              onChange={(e) => {
                setFollowing(put(following, field.key, false));
                update(index, { name: e.target.value });
              }}
              spellCheck={false}
              autoComplete="off"
              maxLength={64}
            />
          </label>
        );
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
              {field.kind === "custom" ? (
                <>
                  <span className="printed">{field.name}</span>
                  <span>{KIND_LABELS.custom}</span>
                </>
              ) : (
                <>
                  <input
                    type="text"
                    aria-label={topLevel ? "Nombre del dato" : "Nombre de la columna"}
                    className={known ? "named" : undefined}
                    autoFocus={field.key === added}
                    value={field.label}
                    onChange={(e) => rename(index, e.target.value)}
                    placeholder={known || (topLevel ? "Monto total" : "Precio unitario")}
                    maxLength={160}
                  />
                  <select
                    aria-label={`Tipo de ${called}`}
                    value={field.kind}
                    onChange={(e) => chooseKind(index, e.target.value as FieldKind)}
                  >
                    {kinds.map((k) => (
                      <option key={k} value={k}>
                        {KIND_LABELS[k]}
                      </option>
                    ))}
                  </select>
                </>
              )}
              <RowMenu label={`Opciones de ${called}`}>
                <button
                  type="button"
                  className="btn-ghost"
                  aria-label={`${detailsText} de ${called}`}
                  onClick={() => setOpened(put(opened, field.key, !open))}
                >
                  {detailsText}
                </button>
                {index > 0 && (
                  <button
                    type="button"
                    className="btn-ghost"
                    aria-label={`Subir ${called}`}
                    onClick={() => onChange(moveField(fields, index, -1))}
                  >
                    Subir
                  </button>
                )}
                {index < fields.length - 1 && (
                  <button
                    type="button"
                    className="btn-ghost"
                    aria-label={`Bajar ${called}`}
                    onClick={() => onChange(moveField(fields, index, 1))}
                  >
                    Bajar
                  </button>
                )}
                <button
                  type="button"
                  className="btn-ghost danger"
                  aria-label={`Quitar ${called}`}
                  onClick={() => onChange(fields.filter((_, i) => i !== index))}
                >
                  Quitar
                </button>
              </RowMenu>
            </div>

            {!open && inside && <p className="quiet">{inside}</p>}
            {open && (
              <div className="schemas-field-more">
                {field.kind === "custom" ? (
                  <>
                    {nameInput}
                    <p>Se conserva tal como está.</p>
                    <pre>{JSON.stringify(field.raw, null, 2)}</pre>
                  </>
                ) : (
                  <>
                    {field.kind === "choice" && (
                      <div className="schemas-choice">
                        <span>Opciones</span>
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
                      <div>
                        <SchemaFieldEditor
                          fields={field.items}
                          onChange={(items) => update(index, { items })}
                          errorsFor={errorsFor}
                          prefix={path}
                          topLevel={false}
                        />
                      </div>
                    )}

                    <div className="schemas-field-options">
                      <label className="full">
                        Dónde aparece. No pongas datos reales: esto se manda al modelo que lee
                        <textarea
                          rows={2}
                          value={field.description}
                          onChange={(e) => update(index, { description: e.target.value })}
                          placeholder="Al pie de la factura, junto a la palabra Total"
                          maxLength={1000}
                        />
                      </label>
                      <label className="inline-check">
                        <input
                          type="checkbox"
                          checked={field.required}
                          onChange={(e) => update(index, { required: e.target.checked })}
                        />
                        Obligatorio
                      </label>
                      {nameInput}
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
                          Expresión regular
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
                  </>
                )}
              </div>
            )}
          </fieldset>
        );
      })}
      <button type="button" className="btn-secondary btn-sm schemas-add" onClick={add}>
        {topLevel ? "Agregar dato" : "Agregar columna"}
      </button>
    </div>
  );
}
