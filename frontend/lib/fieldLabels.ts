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
};

export function fieldLabel(name: string): string {
  return Object.hasOwn(LABELS, name) ? LABELS[name] : name;
}

/** "1 dato", "3 datos": the interface never writes "dato(s)". */
export function count(n: number, one: string, many: string): string {
  return `${new Intl.NumberFormat("es-CL").format(n)} ${n === 1 ? one : many}`;
}
