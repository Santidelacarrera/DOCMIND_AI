/**
 * The internal name for what someone typed as the name of a value: "Fecha de emisión" is fecha_de_emision.
 * It follows the rules of lib/schemaEditor.ts (letters without accents, numbers and _, up to 64) and never
 * repeats one of `taken`. Empty while there is nothing to name.
 */
export function internalName(label: string, taken: string[] = []): string {
  const words = label
    .normalize("NFD")
    .replace(/\p{Mn}/gu, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (!words) return "";
  const base = (/^\d/.test(words) ? `dato_${words}` : words).slice(0, 60);
  let name = base;
  for (let n = 2; taken.includes(name); n++) name = `${base}_${n}`;
  return name;
}
