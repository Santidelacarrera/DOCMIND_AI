// Unit tests for the Informes page helpers. Run with `npm run test:unit`.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { reportErrorMessage, reportFilename } from "../../lib/reports.ts";

describe("reportFilename", () => {
  it("uses the API's ASCII file name", () => {
    assert.equal(
      reportFilename('attachment; filename="informe-ejecutivo-2026-12-25.pdf"; filename*=UTF-8\'\'x', "x.pdf"),
      "informe-ejecutivo-2026-12-25.pdf",
    );
  });
  it("falls back when the header is missing, odd or has an unexpected extension", () => {
    assert.equal(reportFilename(null, "informe.pdf"), "informe.pdf");
    assert.equal(reportFilename('attachment; filename="../../evil.exe"', "informe.docx"), "informe.docx");
    assert.equal(reportFilename('attachment; filename="..docx"', "informe.docx"), "informe.docx");
  });
  it("strips characters outside letters, digits, dots and dashes", () => {
    assert.equal(reportFilename('attachment; filename="a b/c.pdf"', "x.pdf"), "a_b_c.pdf");
  });
});

describe("reportErrorMessage", () => {
  it("maps known API codes and statuses", () => {
    assert.equal(reportErrorMessage(422, "REPORT_TOO_MANY_DOCUMENTS"), "Un informe admite hasta 50 documentos.");
    assert.equal(reportErrorMessage(404, "PROJECT_NOT_FOUND"), "El proyecto no existe o no tienes acceso a él.");
    assert.match(reportErrorMessage(429, undefined), /Demasiadas solicitudes/);
    assert.match(reportErrorMessage(422, [{ msg: "x" }]), /fuera de los límites/);
    assert.equal(reportErrorMessage(500, undefined), "No se pudo generar el informe.");
  });
});
