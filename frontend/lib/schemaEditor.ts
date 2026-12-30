// Lógica pura del editor de campos sin código (M2). Convierte el modelo del editor en el esquema JSON que
// valida el servidor (y de vuelta), y revisa en el cliente lo que el servidor rechazaría con seguridad.
// La validación de verdad es la del servidor: este módulo solo adelanta los errores obvios por campo.
// Sin dependencias: lo prueban `node --test` (tests/unit/schemaEditor.test.ts) y lo usa la página de esquemas.

export type FieldKind = "text" | "number" | "amount" | "date" | "rut" | "boolean" | "choice" | "list" | "custom";
export type Normalizer = "" | "trim" | "upper" | "lower" | "rut" | "amount" | "date";

export type EditorField = {
  key: string; // identificador local (React), no se guarda
  name: string;
  label: string;
  kind: FieldKind;
  required: boolean;
  description: string;
  pattern: string;
  minimum: string;
  maximum: string;
  integer: boolean;
  maxLength: string;
  maxItems: string;
  options: string[];
  minConfidence: string;
  normalize: Normalizer;
  items: EditorField[]; // subcampos de una lista de objetos (sin listas dentro)
  extra: Record<string, unknown>; // claves que el editor no maneja: se conservan tal cual
  raw?: unknown; // campo avanzado (kind "custom"): el esquema original, sin tocar
};

export type EditorModel = {
  fields: EditorField[];
  extra: Record<string, unknown>; // claves de la raíz que el editor no maneja ($defs, title...)
};

export type FieldError = { field: string | null; path: string; message: string };

export const KIND_LABELS: Record<FieldKind, string> = {
  text: "Texto",
  number: "Número",
  amount: "Monto",
  date: "Fecha",
  rut: "RUT",
  boolean: "Sí / No",
  choice: "Opciones",
  list: "Tabla",
  custom: "Definido en JSON",
};

/** Un dato que nadie ha nombrado: se corrige en su misma fila, sin abrir los detalles. */
export const NAMELESS = "Ponle un nombre a este dato.";

export const NORMALIZER_LABELS: Record<Normalizer, string> = {
  "": "Como viene en el documento",
  trim: "Sin espacios de más",
  upper: "Todo en mayúsculas",
  lower: "Todo en minúsculas",
  rut: "RUT sin puntos y con guion",
  amount: "Como número, sin signo ni puntos",
  date: "Como fecha completa: año, mes y día",
};

// Normalizaciones que el servidor acepta (app/schema_keywords.py) según el tipo del campo.
export const NORMALIZERS_BY_KIND: Record<FieldKind, Normalizer[]> = {
  text: ["", "trim", "upper", "lower"],
  number: [""],
  amount: ["amount"],
  date: ["date", ""],
  rut: ["rut", ""],
  boolean: [""],
  choice: ["", "trim", "upper", "lower"],
  list: [""],
  custom: [""],
};

// Mismos límites que el servidor (app/api_support.py, app/validation.py).
export const MAX_SCHEMA_BYTES = 64 * 1024;
export const MAX_PATTERN_LENGTH = 1000;
export const MAX_FIELDS_DEPTH = 8;
export const ISO_DATE_PATTERN = "^\\d{4}-\\d{2}-\\d{2}(?!\\n)$";
const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
const MIN_CONFIDENCE = "x-min-confidence";
const NORMALIZE = "x-normalize";
const MANAGED = new Set([
  "type",
  "title",
  "description",
  "pattern",
  "minimum",
  "maximum",
  "maxLength",
  "maxItems",
  "enum",
  "format",
  "items",
  MIN_CONFIDENCE,
  NORMALIZE,
  "min_confidence", // clave antigua del editor JSON: se convierte a x-min-confidence
]);
const COMPOSITION = ["$ref", "$dynamicRef", "anyOf", "oneOf", "allOf", "not", "if", "then", "else", "const"];

let keySeq = 0;
function newKey(): string {
  keySeq += 1;
  return `f${keySeq}`;
}

export function newField(kind: FieldKind = "text", name = ""): EditorField {
  return {
    key: newKey(),
    name,
    label: "",
    kind,
    required: false,
    description: "",
    pattern: "",
    minimum: "",
    maximum: "",
    integer: false,
    maxLength: "",
    maxItems: "",
    options: kind === "choice" ? [""] : [],
    minConfidence: "",
    normalize: NORMALIZERS_BY_KIND[kind][0],
    items: kind === "list" ? [newField("text")] : [],
    extra: {},
  };
}

/** Cambia el tipo de un campo dejando solo lo que tiene sentido para el nuevo tipo. */
export function changeKind(field: EditorField, kind: FieldKind): EditorField {
  const fresh = newField(kind, field.name);
  return {
    ...fresh,
    key: field.key,
    label: field.label,
    required: field.required,
    description: field.description,
    minConfidence: field.minConfidence,
  };
}

export function moveField<T>(list: T[], index: number, delta: number): T[] {
  const target = index + delta;
  if (index < 0 || index >= list.length || target < 0 || target >= list.length) return list;
  const out = list.slice();
  const [item] = out.splice(index, 1);
  out.splice(target, 0, item);
  return out;
}

// ---------------------------------------------------------------------------- modelo -> esquema

function numberOrUndefined(text: string): number | undefined {
  const t = text.trim().replace(",", ".");
  if (!t) return undefined;
  const n = Number(t);
  return Number.isFinite(n) ? n : undefined;
}

function intOrUndefined(text: string): number | undefined {
  const n = numberOrUndefined(text);
  return n !== undefined && Number.isInteger(n) ? n : undefined;
}

function baseType(field: EditorField): string {
  switch (field.kind) {
    case "number":
      return field.integer ? "integer" : "number";
    case "amount":
      return "number";
    case "boolean":
      return "boolean";
    case "list":
      return "array";
    default:
      return "string";
  }
}

function fieldSchema(field: EditorField, topLevel: boolean): Record<string, unknown> {
  if (field.kind === "custom") return (field.raw ?? {}) as Record<string, unknown>;
  const spec: Record<string, unknown> = { ...field.extra };
  const t = baseType(field);
  spec.type = field.required ? t : [t, "null"];
  if (field.label.trim()) spec.title = field.label.trim();
  if (field.description.trim()) spec.description = field.description.trim();
  if (field.kind === "text" && field.pattern) spec.pattern = field.pattern;
  if ((field.kind === "text" || field.kind === "choice") && intOrUndefined(field.maxLength) !== undefined) {
    spec.maxLength = intOrUndefined(field.maxLength);
  }
  if (field.kind === "number" || field.kind === "amount") {
    const min = numberOrUndefined(field.minimum);
    const max = numberOrUndefined(field.maximum);
    if (min !== undefined) spec.minimum = min;
    if (max !== undefined) spec.maximum = max;
  }
  if (field.kind === "rut") spec.format = "cl-rut";
  if (field.kind === "date") {
    spec.format = "date";
    // Una fecha que la normalización no pudo leer queda distinta de AAAA-MM-DD y va a revisión.
    if (field.normalize === "date") spec.pattern = ISO_DATE_PATTERN;
  }
  if (field.kind === "choice") {
    const options = field.options.map((o) => o.trim()).filter(Boolean);
    spec.enum = field.required ? options : [...options, null];
  }
  if (field.kind === "list") {
    const { properties, required } = propertiesOf(field.items, false);
    spec.items = { type: "object", properties, required, additionalProperties: false };
    if (intOrUndefined(field.maxItems) !== undefined) spec.maxItems = intOrUndefined(field.maxItems);
  }
  if (topLevel) {
    const confidence = numberOrUndefined(field.minConfidence);
    if (confidence !== undefined) spec[MIN_CONFIDENCE] = confidence;
    if (field.normalize) spec[NORMALIZE] = field.normalize;
  }
  return spec;
}

function propertiesOf(
  fields: EditorField[],
  topLevel: boolean,
): { properties: Record<string, unknown>; required: string[] } {
  const properties: Record<string, unknown> = {};
  const required: string[] = [];
  for (const field of fields) {
    properties[field.name] = fieldSchema(field, topLevel);
    // Todos los campos van en "required" (salida estricta): un campo opcional acepta null.
    if (field.kind !== "custom" || field.required) required.push(field.name);
  }
  return { properties, required };
}

/** El esquema JSON que se guarda como nueva versión. */
export function modelToSchema(model: EditorModel): Record<string, unknown> {
  const { properties, required } = propertiesOf(model.fields, true);
  return {
    ...model.extra,
    type: "object",
    properties,
    required,
    additionalProperties: false,
  };
}

// ---------------------------------------------------------------------------- esquema -> modelo

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function typeInfo(spec: Record<string, unknown>): { base: string | null; nullable: boolean } | null {
  const t = spec.type;
  if (typeof t === "string") return { base: t === "null" ? null : t, nullable: t === "null" };
  if (Array.isArray(t) && t.every((x) => typeof x === "string")) {
    const nonNull = (t as string[]).filter((x) => x !== "null");
    if (nonNull.length > 1) return null;
    return { base: nonNull[0] ?? null, nullable: nonNull.length !== t.length };
  }
  if (t === undefined) return { base: null, nullable: false };
  return null;
}

function text(value: unknown): string {
  return typeof value === "number" || typeof value === "string" ? String(value) : "";
}

function asNormalizer(value: unknown, kind: FieldKind): Normalizer {
  const allowed = NORMALIZERS_BY_KIND[kind];
  return typeof value === "string" && (allowed as string[]).includes(value) ? (value as Normalizer) : "";
}

function customField(name: string, spec: unknown, required: boolean): EditorField {
  return { ...newField("custom", name), required, raw: spec };
}

function specToField(name: string, spec: unknown, inRequired: boolean, depth: number): EditorField {
  if (!isObject(spec) || COMPOSITION.some((k) => k in spec)) return customField(name, spec, inRequired);
  const info = typeInfo(spec);
  if (!info || !info.base) return customField(name, spec, inRequired);
  const enumValues = Array.isArray(spec.enum) ? spec.enum : null;
  const nullable = info.nullable || (enumValues?.includes(null) ?? false);
  let kind: FieldKind;
  if (info.base === "string") {
    if (spec.format === "cl-rut") kind = "rut";
    else if (spec.format === "date") kind = "date";
    else if (enumValues && enumValues.every((v) => typeof v === "string" || v === null)) kind = "choice";
    else kind = "text";
  } else if (info.base === "number" || info.base === "integer") {
    kind = spec[NORMALIZE] === "amount" ? "amount" : "number";
  } else if (info.base === "boolean") {
    kind = "boolean";
  } else if (info.base === "array" && depth === 0 && isObject(spec.items)) {
    const items = spec.items;
    const itemType = typeInfo(items);
    if (itemType?.base !== "object" || !isObject(items.properties)) return customField(name, spec, inRequired);
    kind = "list";
  } else {
    return customField(name, spec, inRequired);
  }
  if (enumValues && kind !== "choice") return customField(name, spec, inRequired);
  const field = newField(kind, name);
  field.required = inRequired && !nullable;
  field.label = text(spec.title);
  field.description = text(spec.description);
  field.integer = info.base === "integer";
  field.minimum = text(spec.minimum);
  field.maximum = text(spec.maximum);
  field.maxLength = text(spec.maxLength);
  field.maxItems = text(spec.maxItems);
  field.minConfidence = text(spec[MIN_CONFIDENCE] ?? spec.min_confidence);
  field.normalize = NORMALIZE in spec ? asNormalizer(spec[NORMALIZE], kind) : "";
  if (kind === "amount") field.normalize = "amount";
  if (kind === "choice") field.options = (enumValues ?? []).filter((v): v is string => typeof v === "string");
  const extra: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(spec)) if (!MANAGED.has(key)) extra[key] = value;
  if (typeof spec.pattern === "string") {
    if (kind === "text") field.pattern = spec.pattern;
    else if (!(kind === "date" && spec.pattern === ISO_DATE_PATTERN)) extra.pattern = spec.pattern;
  }
  if (typeof spec.format === "string" && kind !== "rut" && kind !== "date") extra.format = spec.format;
  if (kind !== "text" && kind !== "choice" && spec.maxLength !== undefined) extra.maxLength = spec.maxLength;
  if (kind === "list" && isObject(spec.items)) {
    const items = spec.items;
    const props = items.properties as Record<string, unknown>;
    const req = Array.isArray(items.required) ? (items.required as unknown[]) : [];
    field.items = Object.entries(props).map(([sub, subSpec]) => specToField(sub, subSpec, req.includes(sub), 1));
  }
  field.extra = extra;
  return field;
}

/** Lee un esquema guardado. Lo que el editor no sabe representar queda como campo avanzado, intacto. */
export function schemaToModel(schema: unknown): EditorModel {
  if (!isObject(schema)) return { fields: [], extra: {} };
  const props = isObject(schema.properties) ? schema.properties : {};
  const required = Array.isArray(schema.required) ? (schema.required as unknown[]) : [];
  const extra: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(schema)) {
    if (!["type", "properties", "required", "additionalProperties"].includes(key)) extra[key] = value;
  }
  return {
    fields: Object.entries(props).map(([name, spec]) => specToField(name, spec, required.includes(name), 0)),
    extra,
  };
}

// ---------------------------------------------------------------------------- validación en el cliente

/** Repeticiones sin tope anidadas, como (a+)+ o (\w*\s?)*: el servidor las rechaza (backtracking).
 *  Heurística conservadora: un grupo con *, + o {n,} adentro, cerrado y repetido sin tope. Los grupos
 *  atómicos (?>...) y las repeticiones posesivas (a++) no cuentan, igual que en el servidor. */
export function hasNestedRepeat(pattern: string): boolean {
  type Frame = { unbounded: boolean; atomic: boolean };
  const stack: Frame[] = [{ unbounded: false, atomic: false }];
  let i = 0;
  // ¿Hay un cuantificador en `pos`? `len` incluye el sufijo perezoso (?) o posesivo (+).
  const unboundedAt = (pos: number): { yes: boolean; len: number; possessive?: boolean } => {
    const c = pattern[pos];
    let len = 0;
    let unbounded = false;
    if (c === "*" || c === "+") {
      len = 1;
      unbounded = true;
    } else if (c === "?") {
      len = 1;
    } else if (c === "{") {
      const m = /^\{(\d*)(,?)(\d*)\}/.exec(pattern.slice(pos));
      if (!m) return { yes: false, len: 0 };
      len = m[0].length;
      unbounded = (m[2] === "," && (m[3] === "" || Number(m[3]) >= 100)) || (m[2] === "" && Number(m[1]) >= 100);
    } else {
      return { yes: false, len: 0 };
    }
    const suffix = pattern[pos + len];
    const possessive = suffix === "+";
    if (suffix === "+" || suffix === "?") len += 1;
    return { yes: unbounded && !possessive, len, possessive };
  };
  while (i < pattern.length) {
    const c = pattern[i];
    if (c === "\\") {
      i += 2;
      const q = unboundedAt(i);
      if (q.yes) stack[stack.length - 1].unbounded = true;
      continue;
    }
    if (c === "[") {
      i += 1;
      if (pattern[i] === "^") i += 1;
      if (pattern[i] === "]") i += 1;
      while (i < pattern.length && pattern[i] !== "]") i += pattern[i] === "\\" ? 2 : 1;
      i += 1;
      const q = unboundedAt(i);
      if (q.yes) stack[stack.length - 1].unbounded = true;
      continue;
    }
    if (c === "(") {
      stack.push({ unbounded: false, atomic: pattern.startsWith("(?>", i) });
      i += 1;
      continue;
    }
    if (c === ")") {
      const frame = stack.length > 1 ? stack.pop()! : { unbounded: false, atomic: false };
      i += 1;
      const q = unboundedAt(i);
      // Un grupo atómico o repetido en forma posesiva no devuelve lo que calzó: no cuenta hacia afuera.
      if (frame.atomic || q.possessive) continue;
      if (q.yes && frame.unbounded) return true;
      if (q.yes || frame.unbounded) stack[stack.length - 1].unbounded = true;
      continue;
    }
    const q = unboundedAt(i);
    if (q.len) {
      if (q.yes) stack[stack.length - 1].unbounded = true;
      i += q.len;
      continue;
    }
    i += 1;
  }
  return false;
}

function patternError(pattern: string): string | null {
  if (pattern.length > MAX_PATTERN_LENGTH) return `La expresión regular supera los ${MAX_PATTERN_LENGTH} caracteres.`;
  if (/\\[pP]\{/.test(pattern)) return "Aquí no se acepta \\p{...}. Usa una clase como [A-Za-zÁÉÍÓÚÑáéíóúñ].";
  try {
    new RegExp(pattern);
  } catch {
    return "La expresión regular tiene un error.";
  }
  if (hasNestedRepeat(pattern)) {
    return "La expresión regular repite algo que ya se repite, como (a+)+: tardaría demasiado y no se acepta.";
  }
  return null;
}

function validateList(fields: EditorField[], prefix: string, topLevel: boolean, errors: FieldError[]): void {
  const seen = new Set<string>();
  for (const field of fields) {
    const root = topLevel ? field.name : prefix.split(".")[0];
    const path = prefix ? `${prefix}.${field.name || "?"}` : field.name;
    const add = (message: string) => errors.push({ field: root || null, path, message });
    if (!field.name) {
      add(NAMELESS);
    } else if (!NAME_RE.test(field.name)) {
      add("El nombre interno empieza con letra y lleva solo letras sin tilde, números y _, como monto_total.");
    } else if (seen.has(field.name)) {
      add("Ya hay otro dato con este nombre interno.");
    }
    seen.add(field.name);
    if (field.kind === "custom") continue;
    if (field.kind === "text" && field.pattern) {
      const problem = patternError(field.pattern);
      if (problem) add(problem);
    }
    const min = field.minimum.trim() ? numberOrUndefined(field.minimum) : null;
    const max = field.maximum.trim() ? numberOrUndefined(field.maximum) : null;
    if (min === undefined || max === undefined) add("El mínimo y el máximo deben ser números.");
    else if (min !== null && max !== null && min > max) add("El mínimo no puede ser mayor que el máximo.");
    for (const [value, label] of [
      [field.maxLength, "El largo máximo"],
      [field.maxItems, "El máximo de filas"],
    ] as const) {
      if (value.trim()) {
        const n = intOrUndefined(value);
        if (n === undefined || n < 0) add(`${label} debe ser un número entero, de 0 en adelante.`);
      }
    }
    if (field.minConfidence.trim()) {
      const c = numberOrUndefined(field.minConfidence);
      if (c === undefined || c < 0 || c > 1) add("La confianza mínima va de 0 a 1 (por ejemplo 0,85).");
    }
    if (field.normalize && !NORMALIZERS_BY_KIND[field.kind].includes(field.normalize)) {
      add("Esa forma de guardar no sirve para este tipo de dato.");
    }
    if (field.kind === "choice") {
      const options = field.options.map((o) => o.trim()).filter(Boolean);
      if (options.length === 0) add("Agrega al menos una opción.");
      if (new Set(options).size !== options.length) add("Hay opciones repetidas.");
    }
    if (field.kind === "list") {
      if (field.items.length === 0) add("Una tabla necesita al menos una columna.");
      if (field.items.some((item) => item.kind === "list")) add("Una tabla no puede llevar otra tabla adentro.");
      validateList(field.items, path, false, errors);
    }
  }
}

/** Errores que el servidor rechazaría con seguridad, por campo. Vacío = se puede enviar al servidor. */
export function validateModel(model: EditorModel): FieldError[] {
  const errors: FieldError[] = [];
  if (model.fields.length === 0) {
    errors.push({ field: null, path: "", message: "Agrega al menos un dato." });
    return errors;
  }
  validateList(model.fields, "", true, errors);
  const size = new TextEncoder().encode(JSON.stringify(modelToSchema(model))).length;
  if (size > MAX_SCHEMA_BYTES) {
    errors.push({ field: null, path: "", message: `La lista es demasiado grande: pesa ${size} bytes y el máximo es ${MAX_SCHEMA_BYTES}.` });
  }
  return errors;
}

// ---------------------------------------------------------------------------- respuestas del servidor

export type ServerProblem = { field: string | null; problem: string };

/** Explica en español el motivo que da el servidor (app/routers/schemas.py, app/validation.py). */
export function explainProblem(problem: string): string {
  const known: Array<[RegExp, string]> = [
    [/nested unbounded repeats|longer than \d+ characters/, "La expresión regular es muy larga o repite algo que ya se repite, como (a+)+."],
    [/x-min-confidence/, "La confianza mínima debe ser un número de 0 a 1."],
    [/x-normalize must be/, "Esa forma de guardar no existe."],
    [/only allowed on a top-level field/, "La confianza mínima y la forma de guardar no van en las columnas de una tabla."],
    [/reference outside the schema/, "Usa una referencia ($ref) que no apunta dentro del esquema."],
    [/reference loop/, "Tiene una referencia circular."],
    [/\$id, \$anchor or \$dynamicAnchor/, "Usa $id, $anchor o $dynamicAnchor, que no se permiten."],
    [/nested deeper than|too deeply nested/, "Tiene demasiados niveles, uno dentro de otro."],
    [/unfolds into more than/, "Sus referencias ($ref) abren demasiadas partes."],
    [/larger than \d+ bytes/, "La lista supera los 64 KB."],
    [/not an object schema/, "El JSON debe partir con un objeto (type: object)."],
    [/pattern check failed|format check failed/, "La expresión regular tiene un error."],
    [/not valid JSON Schema/, "No es un JSON Schema válido."],
  ];
  for (const [re, message] of known) if (re.test(problem)) return message;
  return `No se aceptó: ${problem}`;
}

/** Errores del servidor repartidos por campo; los que no nombran campo van en `general`. */
export function problemsByField(problems: ServerProblem[]): { byField: Record<string, string[]>; general: string[] } {
  const byField: Record<string, string[]> = {};
  const general: string[] = [];
  for (const p of problems) {
    const message = explainProblem(p.problem);
    if (p.field) (byField[p.field] ??= []).push(message);
    else general.push(message);
  }
  return { byField, general };
}

/** Plantilla inicial: un DTE chileno pequeño, en el formato del editor. */
export function starterModel(): EditorModel {
  const rut = newField("rut", "rut_emisor");
  rut.label = "RUT del emisor";
  rut.required = true;
  rut.minConfidence = "0.85";
  const folio = newField("text", "folio");
  folio.label = "Folio";
  folio.required = true;
  folio.normalize = "trim";
  folio.minConfidence = "0.9";
  const fecha = newField("date", "fecha_emision");
  fecha.label = "Fecha de emisión";
  const total = newField("amount", "monto_total");
  total.label = "Monto total";
  total.required = true;
  total.minimum = "0";
  return { fields: [rut, folio, fecha, total], extra: {} };
}
