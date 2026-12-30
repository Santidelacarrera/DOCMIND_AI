import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { looseRemarks, reviewHeading } from "../../lib/review.ts";

describe("reviewHeading", () => {
  it("counts what is doubtful and otherwise only says that approval is missing", () => {
    assert.equal(reviewHeading("approved", 0), "Revisado y aprobado");
    assert.equal(reviewHeading("pending", 1), "1 dato por confirmar");
    assert.equal(reviewHeading("pending", 3), "3 datos por confirmar");
    assert.equal(reviewHeading("pending", 0), "Falta aprobar");
  });
});

describe("looseRemarks", () => {
  it("names a required value that never appeared", () => {
    const issues = [{ field: null, rule: "schema", message: "'total' is a required property" }];
    assert.deepEqual(looseRemarks(issues, ["folio"]), ["Falta: Total"]);
    assert.deepEqual(looseRemarks(issues, []), ["Falta: Total"]);
  });

  it("leaves out the remarks about a value on screen", () => {
    const issues = [
      { field: "folio", rule: "low_confidence", message: "x" },
      { field: "items.0.price", rule: "schema", message: "x" },
      { field: "total", rule: "schema", message: "x" },
    ];
    assert.deepEqual(looseRemarks(issues, ["folio", "items"]), ["Revisa: Total"]);
  });

  it("says once that the scan is hard to read, and not when no value came from it", () => {
    const scan = { field: null, rule: "low_ocr_confidence", message: "x" };
    assert.deepEqual(looseRemarks([scan, scan], []), ["El escaneo se lee mal"]);
    assert.deepEqual(looseRemarks([{ ...scan, fields: [] }], []), []);
  });

  it("does not hide a remark it cannot explain", () => {
    assert.deepEqual(looseRemarks([{ field: null, rule: "schema", message: "FIELDS_TOO_DEEP" }], []), [
      "La lectura no calza con la lista de datos",
    ]);
  });
});
