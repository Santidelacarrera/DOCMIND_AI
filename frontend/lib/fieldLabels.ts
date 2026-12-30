/**
 * What people call the fields of an invoice or a contract. The API names them in snake_case
 * (rut_emisor); a field that an organization named itself is shown exactly as they wrote it.
 */
const LABELS: Record<string, string> = {
  rut_emisor: "RUT del emisor",
  emisor_rut: "RUT del emisor",
  rut_receptor: "RUT del receptor",
  receptor_rut: "RUT del receptor",
  rut_proveedor: "RUT del proveedor",
  rut: "RUT",
  emisor_nombre: "Emisor",
  receptor_nombre: "Receptor",
  razon_social: "Razón social",
  folio: "Folio",
  tipo_dte: "Tipo de documento",
  fecha: "Fecha",
  fecha_emision: "Fecha de emisión",
  fecha_documento: "Fecha del documento",
  fecha_vencimiento: "Vencimiento",
  neto: "Neto",
  monto_neto: "Neto",
  subtotal: "Subtotal",
  exento: "Exento",
  monto_exento: "Exento",
  iva: "IVA",
  monto_iva: "IVA",
  total: "Total",
  monto_total: "Total",
  total_a_pagar: "Total a pagar",
  fecha_inicio: "Fecha de inicio",
  fecha_termino: "Fecha de término",
  vigencia: "Vigencia",
  garantia: "Garantía",
  // The ready-made lists of the API are named in English.
  invoice_number: "Folio",
  receipt_number: "Número de boleta",
  policy_number: "Número de póliza",
  issue_date: "Fecha de emisión",
  due_date: "Vencimiento",
  effective_date: "Fecha de inicio",
  expiration_date: "Fecha de término",
  issuer_name: "Emisor",
  counterparty: "Contraparte",
  governing_law: "Ley aplicable",
  currency: "Moneda",
  tax_amount: "Impuesto",
  total_amount: "Total",
};

export function fieldLabel(name: string): string {
  return Object.hasOwn(LABELS, name) ? LABELS[name] : name;
}

const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
const CHILEAN_DAY = /^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$/;

function isDay(year: number, month: number, day: number): boolean {
  const d = new Date(Date.UTC(year, month - 1, day));
  return d.getUTCFullYear() === year && d.getUTCMonth() === month - 1 && d.getUTCDate() === day;
}

/** A stored value as people read it: "2026-12-18" is shown as "18-12-2026". Anything else, unchanged. */
export function toShown(stored: string): string {
  const m = ISO_DAY.exec(stored);
  return m && isDay(+m[1], +m[2], +m[3]) ? `${m[3]}-${m[2]}-${m[1]}` : stored;
}

/**
 * What to save for the text in the box. Only a field that held an ISO date goes back to ISO, and only
 * when the text is a real day; everything else is saved exactly as it was typed.
 */
export function toStored(typed: string, previous: string): string {
  if (toShown(previous) === previous) return typed;
  const m = CHILEAN_DAY.exec(typed.trim());
  if (!m || !isDay(+m[3], +m[2], +m[1])) return typed;
  return `${m[3]}-${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}`;
}

/** "1 dato", "3 datos": the interface never writes "dato(s)". */
export function count(n: number, one: string, many: string): string {
  return `${new Intl.NumberFormat("es-CL").format(n)} ${n === 1 ? one : many}`;
}
