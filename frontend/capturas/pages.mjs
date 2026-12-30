const vacio = async (p) => { await p.evaluate(() => sessionStorage.setItem("docmind_active_org", "o2")); await p.reload({ waitUntil: "networkidle" }); };
const clic = (name) => async (p) => { await p.getByRole("button", { name }).first().click(); await p.waitForTimeout(300); };
export const pages = [
  { name: "finanzas", path: "/finance" },
  { name: "finanzas-abierto", path: "/finance", do: async (p) => { for (const s of await p.locator("main summary").all()) await s.click(); } },
  { name: "finanzas-filtro-vacio", path: "/finance", full: false, do: async (p) => { await p.locator(".finance-filters summary").click(); await p.getByLabel("Desde").fill("2020-01-01"); await clic("Sumar")(p); } },
  { name: "finanzas-vacia", path: "/finance", full: false, do: vacio },
  { name: "finanzas-ancho", path: "/finance", only: "cel", full: false, axe: false, do: async (p) => { await p.getByText("Ver mes a mes").click(); const w = await p.evaluate(() => document.documentElement.scrollWidth); if (w > 391) console.log("DESBORDE real", w); } },
  { name: "impuestos", path: "/tax" },
  { name: "impuestos-abierto", path: "/tax", do: async (p) => { for (const s of await p.locator("main .stack .stack summary").all()) await s.click(); } },
  { name: "impuestos-proveedores", path: "/tax", do: clic("Proveedores") },
  { name: "impuestos-libro", path: "/tax", do: async (p) => { await p.locator(".tax-period summary").click(); await clic("Libro de compras")(p); } },
  { name: "impuestos-vacio", path: "/tax", full: false, do: vacio },
  { name: "impuestos-libro-sin-rut", path: "/tax", full: false, do: async (p) => { await vacio(p); await clic("Libro de compras")(p); } },
  { name: "informes", path: "/reports" },
  { name: "informes-vista", path: "/reports", do: async (p) => { await p.getByLabel("Elegir documentos").check(); await p.getByLabel(/factura-1846/).check(); await p.getByText("Partes, título y notas").click(); await p.getByLabel(/^Notas tuyas/).fill("Falta la factura de noviembre de la distribuidora."); await p.getByLabel("Formato").selectOption("json"); await clic("Hacer informe")(p); } },
  { name: "informes-vacio", path: "/reports", full: false, do: vacio },
  { name: "alertas", path: "/alerts" },
  { name: "alertas-regla", path: "/alerts", do: async (p) => { await p.getByText("Crear una regla").click(); await p.getByLabel("Avisar cuando").selectOption("field_threshold"); await p.getByLabel(/^Opciones de Facturas sobre/).click(); await clic(/^Probar Facturas/)(p); await p.getByLabel(/^Probar con/).selectOption("d5"); await p.locator(".alerts-test button[type=submit]").click();  await p.getByLabel("Solo sin leer").uncheck(); await p.waitForTimeout(400); await p.locator(".alerts-list div > details > summary").nth(3).click(); await p.locator(".alerts-list div > details > summary").first().click(); await p.locator(".alerts-list .row-menu summary").first().click(); } },
  { name: "alertas-vacia", path: "/alerts", full: false, do: vacio },
  { name: "calendario", path: "/calendar" },
  { name: "calendario-dia", path: "/calendar", full: true, do: async (p, size) => { await p.locator(".calendar-filter summary").click(); if (size === "pc") await p.getByRole("button", { name: /\b12 de/ }).first().click(); else await p.getByText(/días anteriores/).click(); await p.locator(size === "pc" ? ".calendar-day details summary" : ".calendar-agenda-day details summary").first().click(); } },
  { name: "calendario-vacio", path: "/calendar", full: false, do: vacio },
];

// Palabras de interfaz a la vista en <main>: sin lo que viene de los documentos, sin lo plegado y sin sr-only.
const contar = (p) => p.evaluate(() => {
  const w = document.createTreeWalker(document.querySelector("main"), NodeFilter.SHOW_TEXT);
  let t = "";
  while (w.nextNode()) { const e = w.currentNode.parentElement; if (!e.checkVisibility({ contentVisibilityAuto: true, visibilityProperty: true }) || e.closest('.sr-only,.printed,.tabular,blockquote,q,option,style,script,a[href^="/documents/"]')) continue; t += " " + w.currentNode.data; }
  return (t.match(/[\p{L}][\p{L}\p{N}.\-]*/gu) ?? []).length;
});
for (const page of pages) { const hacer = page.do; page.do = async (p, size) => { await hacer?.(p, size); await p.waitForTimeout(300); console.log("PALABRAS", page.name, size, await contar(p)); }; }
