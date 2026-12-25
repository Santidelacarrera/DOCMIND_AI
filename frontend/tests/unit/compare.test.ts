// Unit tests for the clause comparison helpers of /intelligence (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  type ClauseItem,
  exportFilename,
  exportPath,
  pageLabel,
  severityTone,
  splitDiff,
  visibleClauses,
} from "../../lib/compare.ts";

function item(status: ClauseItem["status"], severity: ClauseItem["severity"], label: string): ClauseItem {
  return {
    status,
    severity,
    label,
    reasons: [],
    key: null,
    similarity: 1,
    base: null,
    compared: null,
    word_diff: [],
    value_changes: [],
  };
}

describe("clause comparison helpers", () => {
  it("lists only differences, highest severity first and stable within a severity", () => {
    const items = [
      item("igual", null, "uno"),
      item("modificada", "baja", "dos"),
      item("agregada", "alta", "tres"),
      item("eliminada", "media", "cuatro"),
      item("modificada", "alta", "cinco"),
    ];
    assert.deepEqual(
      visibleClauses(items, "todas").map((i) => i.label),
      ["tres", "cinco", "cuatro", "dos"],
    );
    assert.deepEqual(visibleClauses(items, "media").map((i) => i.label), ["cuatro"]);
  });

  it("splits a word diff into the base and the compared side", () => {
    const ops = [
      { op: "equal" as const, text: "renta de" },
      { op: "delete" as const, text: "$ 450.000" },
      { op: "insert" as const, text: "$ 500.000" },
    ];
    const { before, after } = splitDiff(ops);
    assert.deepEqual(before.map((o) => o.text), ["renta de", "$ 450.000"]);
    assert.deepEqual(after.map((o) => o.text), ["renta de", "$ 500.000"]);
  });

  it("labels pages, tones and export targets", () => {
    assert.equal(pageLabel(null), "—");
    const side = { index: 0, heading: null, page: 2, page_end: 2, text: "x", text_truncated: false };
    assert.equal(pageLabel(side), "pág. 2");
    assert.equal(pageLabel({ ...side, page_end: 3 }), "págs. 2-3");
    assert.equal(severityTone("alta"), "danger");
    assert.equal(severityTone("media"), "warn");
    assert.equal(severityTone(null), "neutral");
    assert.equal(exportPath("org 1", "pdf"), "/api/v1/documents/compare?organization_id=org%201&format=pdf");
    assert.equal(exportFilename("docx"), "comparacion-documind.docx");
  });
});
