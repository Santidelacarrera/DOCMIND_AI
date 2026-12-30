// Unit tests for the helpers of /classification (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  draftFromRule,
  draftProblems,
  draftToBody,
  EMPTY_DRAFT,
  errorMessage,
  parseKeywords,
  reasonLabel,
  sourceLabel,
} from "../../lib/classification.ts";

describe("classification helpers", () => {
  it("parses keywords like the API stores them", () => {
    assert.deepEqual(parseKeywords("  Orden de   Compra \nbodega, BODEGA,\n\n oc- "), [
      "orden de compra",
      "bodega",
      "oc-",
    ]);
    assert.deepEqual(parseKeywords(""), []);
  });

  it("builds the request body from a draft", () => {
    const body = draftToBody({ ...EMPTY_DRAFT, category: " Orden_Compra ", label: " OC ", keywordsText: "a\nb" });
    assert.deepEqual(body, { category: "orden_compra", label: "OC", keywords: ["a", "b"], min_hits: 1, priority: 0, active: true });
  });

  it("round-trips a stored rule", () => {
    const draft = draftFromRule({
      id: "r1",
      category: "oc",
      label: "Orden",
      keywords: ["uno", "dos"],
      min_hits: 2,
      priority: 3,
      active: false,
      created_at: "",
      updated_at: "",
    });
    assert.equal(draft.keywordsText, "uno\ndos");
    assert.deepEqual(draftToBody(draft).keywords, ["uno", "dos"]);
  });

  it("reports invalid drafts", () => {
    assert.ok(draftProblems(EMPTY_DRAFT).length >= 3);
    const ok = { ...EMPTY_DRAFT, category: "oc", label: "Orden", keywordsText: "uno" };
    assert.deepEqual(draftProblems(ok), []);
    assert.equal(draftProblems({ ...ok, min_hits: 2 }).length, 1);
    assert.equal(draftProblems({ ...ok, priority: 101 }).length, 1);
    assert.equal(draftProblems({ ...ok, category: "Con Espacio" }).length, 1);
    assert.equal(draftProblems({ ...ok, keywordsText: "x".repeat(81) }).length, 1);
  });

  it("labels sources, reasons and errors", () => {
    assert.equal(sourceLabel("manual"), "Asignada manualmente");
    assert.equal(sourceLabel(null), "Sin origen registrado");
    assert.match(reasonLabel("tie"), /revisión/);
    assert.match(errorMessage(409, { detail: "CLASSIFICATION_RULE_EXISTS" }, "x"), /Ya existe/);
    assert.equal(errorMessage(500, { detail: "OTRO" }, "Falló"), "Falló (OTRO)");
    assert.match(errorMessage(403, null, "x"), /administrador/);
    assert.match(errorMessage(409, { detail: "APPROVAL_WORKFLOW_REQUIRED" }, "x"), /solo un administrador/);
    assert.equal(errorMessage(422, { detail: [{}] }, "x"), "Hay un dato que no sirve: revísalo y prueba de nuevo.");
  });
});
