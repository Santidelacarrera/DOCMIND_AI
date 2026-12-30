export const pages = [
  { name: "portada", path: "/" },
  { name: "portada-folio", path: "/", full: false, do: async (p) => { await p.getByRole("button", { name: "1846" }).click(); await p.waitForTimeout(700); } },
  { name: "documento", path: "/documents/d1" },
  { name: "documento-campos", path: "/documents/d1", only: "cel", full: false, do: async (p) => { await p.getByText("por confirmar").scrollIntoViewIfNeeded(); await p.evaluate(() => window.scrollBy(0, 560)); } },
  { name: "menu", path: "/documents", only: "cel", full: false, do: async (p) => { await p.getByRole("button", { name: /^Más/ }).click(); } },
  { name: "buscador", path: "/documents", only: "pc", full: false, do: async (p) => { await p.keyboard.press("Control+k"); } },
];
