// Capturas de diseño: la web real, con respuestas de ejemplo en vez de la API. No se fusiona.
import { chromium } from "@playwright/test";
import { mkdirSync } from "node:fs";
import { fixtures } from "./fixtures.mjs";
import { pages } from "./pages.mjs";

const BASE = "http://localhost:3000";
const out = process.env.OUT ?? "shots";
mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
const sizes = { pc: { width: 1440, height: 900 }, cel: { width: 390, height: 844 } };
for (const [size, viewport] of Object.entries(sizes)) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: size === "cel" ? 2 : 1.25, locale: "es-CL", timezoneId: "America/Santiago", hasTouch: size === "cel", isMobile: size === "cel" });
  await ctx.route("http://localhost:8000/**", async (route) => {
    const url = new URL(route.request().url());
    const cors = { "access-control-allow-origin": BASE, "access-control-allow-credentials": "true", "access-control-allow-headers": "content-type,x-csrf-token", "access-control-allow-methods": "*" };
    if (route.request().method() === "OPTIONS") return route.fulfill({ status: 204, headers: cors });
    const hit = fixtures(url.pathname, url.searchParams, route.request().method());
    if (hit === undefined) { console.log("SIN DATOS", url.pathname); return route.fulfill({ status: 404, headers: cors, contentType: "application/json", body: '{"detail":"NOT_FOUND"}' }); }
    return route.fulfill({ status: 200, headers: cors, contentType: "application/json", body: JSON.stringify(hit) });
  });
  for (const p of pages) {
    if (p.only && p.only !== size) continue;
    const page = await ctx.newPage();
    page.on("pageerror", (e) => console.log("ERROR", p.name, String(e).slice(0, 300)));
    page.on("console", (m) => { if (m.type() === "error" && !/404/.test(m.text())) console.log("CONSOLA", p.name, m.text().slice(0, 300)); });
    try {
      await page.goto(BASE + p.path, { waitUntil: "networkidle" });
      await page.evaluate(() => document.fonts.ready);
      if (p.do) await p.do(page, size);
      await page.waitForTimeout(p.wait ?? 500);
      const overflow = await page.evaluate((w) => document.documentElement.scrollWidth - w, viewport.width);
      if (overflow > 1) console.log("DESBORDE", p.name, size, overflow);
      await page.screenshot({ path: `${out}/${p.name}-${size}.png` });
      if (p.full !== false) await page.screenshot({ path: `${out}/${p.name}-${size}-completa.png`, fullPage: true });
      if (p.axe !== false) {
        const { default: Axe } = await import("@axe-core/playwright");
        const r = await new Axe({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
        for (const v of r.violations) console.log("AXE", p.name, size, v.impact, v.id, v.nodes.slice(0, 4).map((n) => n.target.join(" ") + " | " + (n.any[0]?.message ?? "").slice(0, 140)).join(" ;; "));
      }
    } catch (e) { console.log("FALLO", p.name, size, String(e).slice(0, 300)); }
    await page.close();
  }
  await ctx.close();
}
await browser.close();
