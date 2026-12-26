// Unit tests for the /legal helpers (DocuMind 2.0, M20). Synthetic data only.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { casePath, deadlinesPath, remainingLabel, remainingTone, roleLabel, ruleLabel, sourceHref } from "../../lib/legal.ts";

describe("legal helpers", () => {
  it("builds the deadline paths with only the filters given", () => {
    assert.equal(deadlinesPath("org-1"), "/api/v1/legal/cl/deadlines?organization_id=org-1");
    assert.equal(
      deadlinesPath("org-1", { projectId: "p 1", dateFrom: "2024-01-01", dateTo: "2024-12-31", format: "csv" }),
      "/api/v1/legal/cl/deadlines?organization_id=org-1&project_id=p+1&date_from=2024-01-01&date_to=2024-12-31&format=csv",
    );
    assert.equal(deadlinesPath("o", { format: "json" }), "/api/v1/legal/cl/deadlines?organization_id=o");
    assert.equal(casePath("o", "a/b"), "/api/v1/legal/cl/projects/a%2Fb/case?organization_id=o");
  });

  it("links a citation to its page", () => {
    assert.equal(sourceHref({ document_id: "d1", page: 3 }), "/documents/d1?page=3");
    assert.equal(sourceHref({ document_id: "../x", page: 0 }), "/documents/..%2Fx?page=1");
  });

  it("labels the remaining days and their tone", () => {
    assert.equal(remainingLabel({ status: "calculado", days_remaining: 0 }), "Vence hoy");
    assert.equal(remainingLabel({ status: "calculado", days_remaining: 1 }), "Vence mañana");
    assert.equal(remainingLabel({ status: "calculado", days_remaining: 5 }), "Vence en 5 días");
    assert.equal(remainingLabel({ status: "calculado", days_remaining: -1 }), "Venció ayer");
    assert.equal(remainingLabel({ status: "calculado", days_remaining: -4 }), "Venció hace 4 días");
    assert.equal(remainingLabel({ status: "sin_fecha_base", days_remaining: null }), "Sin fecha base");
    assert.equal(remainingLabel({ status: "no_calculable", days_remaining: null }), "No calculable");
    assert.equal(remainingTone({ status: "calculado", days_remaining: -1 }), "danger");
    assert.equal(remainingTone({ status: "calculado", days_remaining: 2 }), "warn");
    assert.equal(remainingTone({ status: "calculado", days_remaining: 10 }), "ok");
    assert.equal(remainingTone({ status: "sin_fecha_base", days_remaining: null }), "neutral");
  });

  it("names roles and rules, and keeps unknown ones as they are", () => {
    assert.equal(roleLabel("parte_activa_caratula"), "Parte activa (carátula)");
    assert.equal(roleLabel("otro"), "otro");
    assert.equal(ruleLabel("cpc_art_66"), "Días hábiles (art. 66 CPC)");
  });
});
