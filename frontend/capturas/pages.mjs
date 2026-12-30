// Los fixtures corren en el mismo proceso que las capturas: el estado se elige con globalThis y se recarga.
const vacio = async (p) => { globalThis.__vacio = true; await p.reload({ waitUntil: "networkidle" }); await p.waitForTimeout(400); globalThis.__vacio = false; };
const pregunta = (modo, nombre) => async (p) => {
  globalThis.__modo = modo;
  await p.getByLabel("Pregunta sobre tus documentos").fill("¿Con cuánto tiempo hay que avisar para no renovar?");
  if (modo) {
    await p.getByRole("radio", { name: nombre }).check();
    await p.getByLabel("Dónde buscar").selectOption("documents");
    for (const d of ["arriendo-local-irarrazaval.pdf", "poliza-incendio-bodega.pdf"]) await p.getByLabel(d).check();
  }
  await p.getByRole("button", { name: "Consultar documentos" }).click();
  await p.waitForTimeout(500);
};
const angosto = async (p) => { await p.setViewportSize({ width: 375, height: 812 }); await p.waitForTimeout(300); };
const falla = async (p) => { globalThis.__falla = true; await p.reload({ waitUntil: "networkidle" }); await p.waitForTimeout(400); globalThis.__falla = false; };
export const pages = [
  ...["/dashboard", "/review", "/assistant", "/ask", "/conversations"].map((path) => ({ name: `angosto${path.replace("/", "-")}`, path, only: "cel", full: false, axe: false, do: angosto })),
  { name: "inicio-lector", path: "/dashboard", do: falla },
  { name: "inicio", path: "/dashboard" },
  { name: "inicio-vacio", path: "/dashboard", do: vacio },
  { name: "revisar", path: "/review" },
  { name: "revisar-vacio", path: "/review", do: vacio },
  { name: "preguntar", path: "/assistant" },
  { name: "preguntar-vacio", path: "/assistant", do: vacio },
  { name: "preguntar-opciones", path: "/assistant", do: async (p) => { await p.getByText("Conversaciones anteriores").click(); await p.getByText("Buscar en").first().click(); } },
  { name: "preguntar-plan", path: "/assistant", do: async (p) => { await p.getByText("Dar una orden hablando").click(); await p.getByText("Pedir un trabajo de varios pasos").click(); await p.getByRole("button", { name: /Suma las facturas/ }).click(); await p.waitForTimeout(400); await p.evaluate(() => window.scrollTo(0, document.body.scrollHeight)); } },
  { name: "consulta", path: "/ask", do: pregunta() },
  { name: "consulta-comparar", path: "/ask", do: pregunta("compare", "Comparar") },
  { name: "consulta-contradicen", path: "/ask", do: pregunta("contradictions", "Ver si se contradicen") },
  { name: "consulta-obligaciones", path: "/ask", do: pregunta("obligations", "Sacar las obligaciones") },
  { name: "conversaciones", path: "/conversations" },
  { name: "conversaciones-vacio", path: "/conversations", do: vacio },
];
