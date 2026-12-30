// Unit tests for the contractual-risk page helpers (M21). Run with `npm run test:unit`.
// The findings below are synthetic test data.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  groupBySeverity,
  loadCriteria,
  riskErrorMessage,
  riskPath,
  saveCriteria,
  splitAtMatch,
  type RiskFinding,
} from "../../lib/risks.ts";

const ALL = ["multas", "renovacion_automatica", "cesion"];

function finding(id: string, severity: string): RiskFinding {
  return {
    id,
    category: "multas",
    category_label: "Multas y penalidades",
    severity: severity as RiskFinding["severity"],
    severity_reason: "sintético",
    page: 1,
    position: { start: 0, end: 5 },
    clause: "multa",
    match: { start: 0, end: 5, text: "multa" },
    explanation: "",
    recommendation: "",
    details: {},
    evidence: [{ page: 1, start: 0, end: 5, text: "multa" }],
  };
}

class MemoryStorage {
  items = new Map<string, string>();
  getItem(key: string) {
    return this.items.get(key) ?? null;
  }
  setItem(key: string, value: string) {
    this.items.set(key, value);
  }
}

describe("groupBySeverity", () => {
  it("groups by severity and keeps the order inside each group", () => {
    const groups = groupBySeverity([finding("a", "media"), finding("b", "alta"), finding("c", "media")]);
    assert.deepEqual(groups.alta.map((f) => f.id), ["b"]);
    assert.deepEqual(groups.media.map((f) => f.id), ["a", "c"]);
    assert.deepEqual(groups.baja, []);
  });

  it("ignores an unknown severity", () => {
    const groups = groupBySeverity([finding("x", "critica")]);
    assert.equal(groups.alta.length + groups.media.length + groups.baja.length, 0);
  });
});

describe("splitAtMatch", () => {
  it("cuts the clause around the words found, counting characters as the API does", () => {
    const evidence = { start: 100, text: "📎 Multa de 5% por día de atraso." };
    assert.deepEqual(splitAtMatch(evidence, { start: 102, end: 107, text: "Multa" }), {
      before: "📎 ",
      hit: "Multa",
      after: " de 5% por día de atraso.",
    });
  });

  it("marks nothing when the positions do not match the text", () => {
    const evidence = { start: 0, text: "Garantía" };
    const plain = { before: "Garantía", hit: "", after: "" };
    assert.deepEqual(splitAtMatch(evidence, { start: 40, end: 45, text: "Multa" }), plain);
    assert.deepEqual(splitAtMatch(evidence, { start: 0, end: 5, text: "Multa" }), plain);
  });
});

describe("riskPath", () => {
  it("omits defaults and encodes the values", () => {
    assert.equal(
      riskPath("doc/1", "org 1", { categories: ALL, minSeverity: "baja" }, ALL),
      "/api/v1/documents/doc%2F1/contract-risks?organization_id=org+1",
    );
  });

  it("sends the chosen categories, severity and format", () => {
    const path = riskPath("d1", "o1", { categories: ["cesion", "multas"], minSeverity: "alta" }, ALL, "xlsx");
    const query = new URLSearchParams(path.split("?")[1]);
    assert.equal(query.get("categories"), "cesion,multas");
    assert.equal(query.get("min_severity"), "alta");
    assert.equal(query.get("format"), "xlsx");
  });
});

describe("riskErrorMessage", () => {
  it("maps stable codes and falls back to a generic message", () => {
    assert.match(riskErrorMessage("DOCUMENT_NOT_PROCESSED"), /leyendo ese documento/);
    assert.match(riskErrorMessage("RISK_CATEGORY_UNKNOWN"), /ya no está en la lista/);
    assert.equal(riskErrorMessage({ nested: true }), "No se pudo revisar el contrato. Prueba de nuevo en un momento.");
  });
});

describe("criteria storage", () => {
  it("round-trips per organization and drops unknown categories", () => {
    const storage = new MemoryStorage();
    saveCriteria("org-a", { categories: ["multas", "borrada"], minSeverity: "media" }, storage);
    assert.deepEqual(loadCriteria("org-a", ALL, storage), { categories: ["multas"], minSeverity: "media" });
    assert.equal(loadCriteria("org-b", ALL, storage), null);
  });

  it("returns null for corrupt or invalid data", () => {
    const storage = new MemoryStorage();
    storage.setItem("docmind_risk_criteria:o", "{not json");
    assert.equal(loadCriteria("o", ALL, storage), null);
    storage.setItem("docmind_risk_criteria:o", JSON.stringify({ categories: ["multas"], minSeverity: "x" }));
    assert.equal(loadCriteria("o", ALL, storage), null);
    assert.equal(loadCriteria("o", ALL, null), null);
  });
});
