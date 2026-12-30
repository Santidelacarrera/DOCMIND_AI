// Unit tests for the alert helpers of /alerts and the menu counter (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  EMPTY_FORM,
  apiErrorMessage,
  buildParams,
  describeRule,
  noticeLine,
  notificationsPath,
  parseAmountCL,
  readableBody,
  unreadLabel,
} from "../../lib/alerts.ts";

describe("parseAmountCL", () => {
  it("reads Chilean amounts", () => {
    assert.equal(parseAmountCL("5.000.000"), 5000000);
    assert.equal(parseAmountCL("$ 1.500"), 1500);
    assert.equal(parseAmountCL("2500,5"), 2500.5);
    assert.equal(parseAmountCL("15000 CLP"), 15000);
  });

  it("refuses what is not an amount", () => {
    for (const raw of ["", "abc", "-5", "1,2,3", "US$ 10"]) assert.equal(parseAmountCL(raw), null, raw);
  });
});

describe("buildParams", () => {
  it("builds a threshold rule, with the field only when given", () => {
    assert.deepEqual(buildParams("field_threshold", { ...EMPTY_FORM, amount: "1.000", op: "gte" }), {
      params: { op: "gte", amount: 1000 },
    });
    assert.deepEqual(
      buildParams("field_threshold", { ...EMPTY_FORM, amount: "10", field: " Total_Amount " }),
      { params: { op: "gt", amount: 10, field: "total_amount" } },
    );
    assert.ok("error" in buildParams("field_threshold", { ...EMPTY_FORM, amount: "mucho" }));
  });

  it("checks the days of a due-date rule", () => {
    assert.deepEqual(buildParams("date_due", { ...EMPTY_FORM, days: "30" }), { params: { days: 30 } });
    assert.ok("error" in buildParams("date_due", { ...EMPTY_FORM, days: "400" }));
    assert.ok("error" in buildParams("date_due", { ...EMPTY_FORM, days: "1.5" }));
  });

  it("reads a decimal comma in the confidence threshold", () => {
    assert.deepEqual(buildParams("low_confidence", { ...EMPTY_FORM, threshold: "0,6", minFields: "2" }), {
      params: { threshold: 0.6, min_fields: 2 },
    });
    assert.deepEqual(buildParams("low_confidence", EMPTY_FORM), { params: { min_fields: 1 } });
    assert.ok("error" in buildParams("low_confidence", { ...EMPTY_FORM, threshold: "2" }));
  });

  it("lower-cases a category and refuses spaces", () => {
    assert.deepEqual(buildParams("new_document_category", { ...EMPTY_FORM, category: "Invoice" }), {
      params: { category: "invoice" },
    });
    assert.ok("error" in buildParams("new_document_category", { ...EMPTY_FORM, category: "dos palabras" }));
  });

  it("needs nothing for failed processing", () => {
    assert.deepEqual(buildParams("failed_processing", EMPTY_FORM), { params: {} });
  });
});

describe("describeRule", () => {
  it("says what each kind watches", () => {
    assert.match(describeRule({ kind: "field_threshold", params: { op: "gt", amount: 5000000 } }), /mayor que \$5\.000\.000/);
    assert.match(describeRule({ kind: "date_due", params: { days: 7, field: "vence" } }), /«vence» dentro de 7 días/);
    assert.match(describeRule({ kind: "low_confidence", params: { min_fields: 1 } }), /umbral de revisión/);
    assert.match(describeRule({ kind: "new_document_category", params: { category: "invoice" } }), /«invoice»/);
    assert.match(describeRule({ kind: "new_document_category", params: { category: "invoice" } }, () => "Factura"), /«Factura»/);
    assert.match(describeRule({ kind: "failed_processing", params: {} }), /fallida/);
  });
});

describe("readableBody", () => {
  it("names the fields as people do and leaves file names alone", () => {
    assert.equal(
      readableBody("El campo «monto_total» de «monto_total» vale $6.200.000, mayor que $5.000.000."),
      "El campo «Total» de «monto_total» vale $6.200.000, mayor que $5.000.000.",
    );
    assert.equal(
      readableBody("1 campo(s) de «a.pdf» quedaron bajo la confianza 0.70: folio."),
      "1 dato de «a.pdf» se leyó con seguridad menor a 0,70: Folio.",
    );
    assert.equal(
      readableBody("2 campo(s) de «a.pdf» quedaron bajo la confianza 0.70: folio, codigo_propio."),
      "2 datos de «a.pdf» se leyeron con seguridad menor a 0,70: Folio, codigo_propio.",
    );
    assert.equal(readableBody("No se pudo procesar «a.pdf» (código X)."), "No se pudo procesar «a.pdf» (código X).");
  });
});

describe("noticeLine", () => {
  it("sets the file apart and keeps what happened", () => {
    assert.deepEqual(noticeLine("El campo «monto_total» de «a vale 3.pdf» vale $6.200.000, mayor que $5.000.000."), {
      filename: "a vale 3.pdf",
      text: "Total: $6.200.000, mayor que $5.000.000",
    });
    assert.deepEqual(noticeLine("El campo «fecha_vencimiento» de «a.pdf» vence el 02-01-2027 (en 3 días)."), {
      filename: "a.pdf",
      text: "Vencimiento: 02-01-2027, en 3 días",
    });
    assert.deepEqual(noticeLine("2 campo(s) de «a.pdf» quedaron bajo la confianza 0.70: folio, codigo_propio."), {
      filename: "a.pdf",
      text: "2 datos con dudas: Folio, codigo_propio",
      more: "Seguridad de lectura menor a 0,70",
    });
    assert.deepEqual(noticeLine("Llegó «a.pdf», clasificado como «contract» (regla «Contratos nuevos»)."), {
      filename: "a.pdf",
      text: "Documento nuevo de tipo Contrato",
    });
  });

  it("keeps the failure code, also when there is a plain-language reason", () => {
    const known = noticeLine("No se pudo procesar «a.pdf» (código PDF_ENCRYPTED).");
    assert.equal(known.text, "Tiene contraseña. Quítasela y súbelo de nuevo.");
    assert.equal(known.more, "Código de la falla: PDF_ENCRYPTED");
    assert.match(noticeLine("No se pudo procesar «a.pdf» (código X).").text, /\(X\)/);
  });

  it("shows whole a notice it does not recognize", () => {
    assert.deepEqual(noticeLine("Otro aviso."), { filename: null, text: "Otro aviso." });
  });
});

describe("menu counter and paths", () => {
  it("shows nothing without unread and caps at 99+", () => {
    assert.equal(unreadLabel(0), "");
    assert.equal(unreadLabel(3), "3");
    assert.equal(unreadLabel(150), "99+");
    assert.equal(unreadLabel(Number.NaN), "");
  });

  it("builds the notifications path", () => {
    assert.equal(
      notificationsPath("org-1", { unread: true, limit: 1 }),
      "/api/v1/alerts/notifications?organization_id=org-1&unread=true&limit=1",
    );
    assert.equal(notificationsPath("org-1", { offset: 20 }), "/api/v1/alerts/notifications?organization_id=org-1&limit=20&offset=20");
  });

  it("turns API errors into Spanish messages", () => {
    assert.equal(apiErrorMessage("ALERT_RULE_LIMIT", "x"), "Ya hay 50 reglas, que es el máximo. Elimina una para crear otra.");
    assert.equal(apiErrorMessage({ code: "ALERT_PARAMS_INVALID", errors: [] }, "x"), "Hay un dato de la regla que no es válido. Revisa el monto, los días o el tipo.");
    assert.equal(apiErrorMessage(undefined, "otro"), "otro");
  });
});
