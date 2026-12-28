// Unit tests for the advanced export helpers (M16). Run with `npm run test:unit`. Synthetic values only.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  documentFilterParams,
  documentsExportPath,
  downloadExport,
  exportErrorMessage,
  extractionExportPath,
  filenameFromDisposition,
  LIST_EXPORT_FORMATS,
  EXTRACTION_EXPORT_FORMATS,
} from "../../lib/exporting.ts";

describe("export paths", () => {
  it("carries the active filters and leaves blank ones out", () => {
    const path = documentsExportPath(
      "org-1",
      { q: "  factura ", status: "COMPLETED", projectId: "", rut: "12.345.678-5", amountMin: "100", dateTo: "2026-12-31" },
      "pdf",
    );
    const url = new URL(path, "http://x");
    assert.equal(url.pathname, "/api/v1/documents/export");
    assert.equal(url.searchParams.get("organization_id"), "org-1");
    assert.equal(url.searchParams.get("q"), "factura");
    assert.equal(url.searchParams.get("rut"), "12.345.678-5");
    assert.equal(url.searchParams.get("amount_min"), "100");
    assert.equal(url.searchParams.get("date_to"), "2026-12-31");
    assert.equal(url.searchParams.get("format"), "pdf");
    assert.equal(url.searchParams.has("project_id"), false);
    assert.equal(url.searchParams.has("include_deleted"), false);
  });

  it("encodes values instead of letting them add parameters", () => {
    const params = documentFilterParams("org", { q: "a&format=exe", folio: "1#2" });
    assert.equal(params.get("q"), "a&format=exe");
    assert.equal(params.get("folio"), "1#2");
    assert.equal(params.has("format"), false);
  });

  it("builds the extraction path with an encoded document id", () => {
    assert.equal(
      extractionExportPath("../x", "org", "docx"),
      "/api/v1/documents/..%2Fx/export?organization_id=org&format=docx",
    );
    assert.deepEqual(LIST_EXPORT_FORMATS.map((f) => f.format), ["csv", "xlsx", "docx", "pdf"]);
    assert.equal(EXTRACTION_EXPORT_FORMATS[0].format, "json");
  });
});

describe("filenameFromDisposition", () => {
  it("prefers filename* and decodes it", () => {
    const header = `attachment; filename="factura_.pdf"; filename*=UTF-8''factura-%C3%B1and%C3%BA.pdf`;
    assert.equal(filenameFromDisposition(header, "x.pdf"), "factura-ñandú.pdf");
  });
  it("falls back to filename, then to the given name, and strips paths and control characters", () => {
    assert.equal(filenameFromDisposition('attachment; filename="documentos.csv"', "x"), "documentos.csv");
    assert.equal(filenameFromDisposition("attachment; filename=plain.xlsx", "x"), "plain.xlsx");
    assert.equal(filenameFromDisposition("attachment; filename*=UTF-8''..%2F..%2Fetc%2Fpasswd", "x"), "passwd");
    assert.equal(filenameFromDisposition("attachment; filename*=UTF-8''a%0Ab.csv", "x"), "ab.csv");
    assert.equal(filenameFromDisposition("attachment; filename*=UTF-8''%E0%A4%A", "fallback.csv"), "fallback.csv");
    assert.equal(filenameFromDisposition(null, "fallback.csv"), "fallback.csv");
    assert.equal(filenameFromDisposition('attachment; filename=".."', "f.csv"), "f.csv");
  });
});

describe("exportErrorMessage", () => {
  it("explains the known codes and statuses", () => {
    assert.match(exportErrorMessage(422, "RUT_INVALID"), /RUT/);
    assert.match(exportErrorMessage(404, "EXTRACTION_NOT_FOUND"), /extracción/);
    assert.match(exportErrorMessage(403, "FORBIDDEN"), /permiso/);
    assert.match(exportErrorMessage(429, undefined), /Espera un minuto/);
    assert.match(exportErrorMessage(503, "RATE_LIMIT_UNAVAILABLE"), /no está disponible/);
    assert.match(exportErrorMessage(500, null), /No se pudo generar/);
    assert.match(exportErrorMessage(401, null), /sesión/);
  });
});

describe("downloadExport", () => {
  it("saves the file under the server's name and reports truncation", async () => {
    const saved: Array<{ name: string; text: string }> = [];
    const result = await downloadExport(
      async () =>
        new Response("ID,Archivo\n", {
          status: 200,
          headers: {
            "Content-Disposition": `attachment; filename="documentos.csv"; filename*=UTF-8''documentos.csv`,
            "X-Export-Truncated": "true",
            "X-Export-Rows": "5000",
          },
        }),
      "/api/v1/documents/export?organization_id=o&format=csv",
      "fallback.csv",
      (blob, name) => {
        void blob.text().then((text) => saved.push({ name, text }));
      },
    );
    assert.deepEqual(result, { filename: "documentos.csv", truncated: true, rows: 5000 });
    await new Promise((r) => setTimeout(r, 0));
    assert.deepEqual(saved, [{ name: "documentos.csv", text: "ID,Archivo\n" }]);
  });

  it("throws the user-facing message of a refused export and saves nothing", async () => {
    let called = false;
    await assert.rejects(
      downloadExport(
        async () => Response.json({ detail: "AMOUNT_RANGE_INVALID" }, { status: 422 }),
        "/p",
        "f.csv",
        () => {
          called = true;
        },
      ),
      /monto desde/,
    );
    await assert.rejects(
      downloadExport(async () => { throw new TypeError("network"); }, "/p", "f.csv", () => {}),
      /No se pudo conectar/,
    );
    assert.equal(called, false);
  });
});
