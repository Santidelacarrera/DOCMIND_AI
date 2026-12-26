// Unit tests for the alert helpers of /alerts and the menu counter (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  EMPTY_FORM,
  apiErrorMessage,
  buildParams,
  describeRule,
  notificationsPath,
  parseAmountCL,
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
    assert.match(describeRule({ kind: "date_due", params: { days: 7, field: "vence" } }), /«vence» dentro de 7/);
    assert.match(describeRule({ kind: "low_confidence", params: { min_fields: 1 } }), /umbral de revisión/);
    assert.match(describeRule({ kind: "new_document_category", params: { category: "invoice" } }), /«invoice»/);
    assert.match(describeRule({ kind: "failed_processing", params: {} }), /fallido/);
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
    assert.equal(apiErrorMessage("ALERT_RULE_LIMIT", "x"), "La organización ya tiene el máximo de 50 reglas.");
    assert.equal(apiErrorMessage({ code: "ALERT_PARAMS_INVALID", errors: [] }, "x"), "Los parámetros de la regla no son válidos.");
    assert.equal(apiErrorMessage(undefined, "otro"), "otro");
  });
});
