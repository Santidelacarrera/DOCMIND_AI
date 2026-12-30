// Unit tests for the clause comparison helpers of /intelligence (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  type ClauseItem,
  changeSentence,
  clauseReasons,
  compareErrorMessage,
  exportFilename,
  exportPath,
  pageLabel,
  severityTone,
  splitDiff,
  unseenReasons,
  visibleClauses,
  wordsApart,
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

  it("says what changed in words, and keeps the API's reason when no value changed", () => {
    const amount = { kind: "monto", label: "monto", old: ["$ 450.000"], new: ["$ 500.000"] };
    assert.equal(changeSentence(amount), "Cambia el monto: $ 450.000 en la base, $ 500.000 en el otro.");
    assert.equal(
      changeSentence({ kind: "fecha", label: "fecha", old: [], new: ["1 de marzo de 2026"] }),
      "Aparece una fecha que la base no tiene: 1 de marzo de 2026.",
    );
    assert.equal(
      changeSentence({ kind: "negacion", label: "negación", old: ["no"], new: [] }),
      "Falta una negación que la base sí tiene: no.",
    );
    assert.deepEqual(clauseReasons({ value_changes: [], reasons: ["Solo cambia puntuación"] }), ["Solo cambia puntuación."]);
    assert.deepEqual(clauseReasons({ value_changes: [amount], reasons: ["otro texto"] }), [changeSentence(amount)]);
  });

  it("spells out a change only when the highlighter cannot show it", () => {
    const side = { index: 0, heading: null, page: 1, page_end: 1, text: "x", text_truncated: false };
    const changed = {
      ...item("modificada", "alta", "uno"),
      base: side,
      compared: side,
      reasons: ["Solo cambia la numeración"],
      word_diff: [{ op: "delete" as const, text: "10" }, { op: "insert" as const, text: "5" }],
    };
    assert.deepEqual(unseenReasons(changed), []);
    assert.deepEqual(unseenReasons({ ...changed, word_diff: [] }), ["Solo cambia la numeración."]);
    assert.deepEqual(unseenReasons({ ...changed, compared: { ...side, text_truncated: true } }), [
      "Solo cambia la numeración.",
    ]);
    // A clause that only one document has says so on the other sheet.
    assert.deepEqual(unseenReasons({ ...changed, status: "agregada", word_diff: [] }), []);
  });

  it("finds the words one sentence has and the other does not", () => {
    assert.deepEqual(wordsApart("Avisará con 60 días, por escrito.", "avisará con 30 días por escrito"), [
      { text: "Avisará con", other: false },
      { text: "60", other: true },
      { text: "días, por escrito.", other: false },
    ]);
    assert.deepEqual(wordsApart("", "algo"), []);
  });

  it("explains API errors and never shows a raw validation object", () => {
    assert.match(compareErrorMessage("COMPARE_NEEDS_TWO_DOCUMENTS", "x"), /dos documentos/);
    assert.equal(compareErrorMessage("OTHER", "No se pudo comparar."), "No se pudo comparar. (OTHER)");
    assert.equal(compareErrorMessage([{ msg: "bad" }], "No se pudo comparar."), "No se pudo comparar.");
  });

  it("labels pages, tones and export targets", () => {
    assert.equal(pageLabel(null), "");
    const side = { index: 0, heading: null, page: 2, page_end: 2, text: "x", text_truncated: false };
    assert.equal(pageLabel(side), "Página 2");
    assert.equal(pageLabel({ ...side, page_end: 3 }), "Páginas 2 a 3");
    assert.equal(severityTone("alta"), "warn");
    assert.equal(severityTone("media"), "neutral");
    assert.equal(severityTone(null), "neutral");
    assert.equal(exportPath("org 1", "pdf"), "/api/v1/documents/compare?organization_id=org%201&format=pdf");
    assert.equal(exportFilename("docx"), "comparacion-documind.docx");
  });
});

it("a plan without the comparison is told in words, not with the code", () => {
  assert.equal(
    compareErrorMessage("PLAN_FEATURE_NOT_INCLUDED", "No se pudo."),
    "Tu plan no incluye la comparación de documentos. Revisa los planes en Facturación.",
  );
});
