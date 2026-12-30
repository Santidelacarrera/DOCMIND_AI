// Unit tests for the automation helpers of /automations (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  apiErrorMessage,
  buildRule,
  conditionTypesFor,
  describeAction,
  describeCondition,
  describeRunDetail,
  emptyAction,
  emptyCondition,
  parseNumberCL,
  ruleSentence,
  runsPath,
} from "../../lib/automations.ts";

const tag = { ...emptyAction("add_tag"), tag: " Revisar  Ya " };

describe("parseNumberCL", () => {
  it("reads Chilean and plain numbers", () => {
    assert.equal(parseNumberCL("1.500.000"), 1500000);
    assert.equal(parseNumberCL("2500,5"), 2500.5);
    assert.equal(parseNumberCL("0.5"), 0.5);
    assert.equal(parseNumberCL("$ 15000"), 15000);
    assert.equal(parseNumberCL("-3"), -3);
  });

  it("refuses what is not a number", () => {
    for (const raw of ["", "abc", "1,2,3", "1.2.3,4,5"]) assert.equal(parseNumberCL(raw), null, raw);
  });
});

describe("buildRule", () => {
  it("builds conditions and actions in the shape the API expects", () => {
    const built = buildRule(
      "document.processed",
      [
        { ...emptyCondition("category"), equals: " Invoice " },
        { ...emptyCondition("field"), field: "Total_Amount", op: "gte", valueKind: "number", value: "1.000" },
        { ...emptyCondition("field"), field: "vence", op: "lt", valueKind: "date", value: "2026-03-01" },
        { ...emptyCondition("field"), field: "folio", op: "eq", valueKind: "text", value: " TEST-001 " },
        { ...emptyCondition("low_confidence"), threshold: "0,6", minFields: "2" },
        { ...emptyCondition("project"), projectId: "p-1" },
      ],
      [tag, { ...emptyAction("set_category"), category: "contract" }, emptyAction("request_approval"),
        { ...emptyAction("send_webhook"), webhookId: "w-1" }],
    );
    assert.deepEqual(built, {
      conditions: [
        { type: "category", equals: "invoice" },
        { type: "field", field: "total_amount", op: "gte", number: 1000 },
        { type: "field", field: "vence", op: "lt", date: "2026-03-01" },
        { type: "field", field: "folio", op: "eq", text: "TEST-001" },
        { type: "low_confidence", threshold: 0.6, min_fields: 2 },
        { type: "project", project_id: "p-1" },
      ],
      actions: [
        { type: "add_tag", tag: "revisar ya" },
        { type: "set_category", category: "contract" },
        { type: "request_approval" },
        { type: "send_webhook", webhook_id: "w-1" },
      ],
    });
  });

  it("refuses what the API would refuse", () => {
    const cases: Parameters<typeof buildRule>[] = [
      ["document.processed", [], []],
      ["document.processed", [], Array.from({ length: 11 }, () => tag)],
      ["document.processed", [{ ...emptyCondition("approval_outcome") }], [tag]],
      ["document.processed", [{ ...emptyCondition("category"), equals: "con espacio" }], [tag]],
      ["document.processed", [{ ...emptyCondition("field"), field: "x", op: "gt", valueKind: "text", value: "a" }], [tag]],
      ["document.processed", [{ ...emptyCondition("field"), field: "x", valueKind: "number", value: "mucho" }], [tag]],
      ["document.processed", [{ ...emptyCondition("field"), field: "x", valueKind: "date", value: "ayer" }], [tag]],
      ["document.processed", [{ ...emptyCondition("field"), field: "<x>", value: "1" }], [tag]],
      ["document.processed", [{ ...emptyCondition("low_confidence"), threshold: "2" }], [tag]],
      ["document.processed", [emptyCondition("project")], [tag]],
      ["document.processed", [], [{ ...emptyAction("add_tag"), tag: "<b>" }]],
      ["document.processed", [], [emptyAction("send_webhook")]],
    ];
    for (const args of cases) assert.ok("error" in buildRule(...args), JSON.stringify(args));
  });

  it("allows the approval outcome only on approval.completed", () => {
    assert.deepEqual(buildRule("approval.completed", [emptyCondition("approval_outcome")], [tag]), {
      conditions: [{ type: "approval_outcome", equals: "approved" }],
      actions: [{ type: "add_tag", tag: "revisar ya" }],
    });
    assert.ok(!conditionTypesFor("document.failed").includes("approval_outcome"));
    assert.ok(conditionTypesFor("approval.completed").includes("approval_outcome"));
  });
});

describe("describe", () => {
  it("names conditions and actions in Spanish", () => {
    assert.equal(describeCondition({ type: "field", field: "total", op: "gte", number: 5 }, () => ""), "el total es mayor o igual a 5");
    assert.equal(describeCondition({ type: "project", project_id: "p" }, () => "Ventas"), "está en el proyecto «Ventas»");
    assert.equal(describeCondition({ type: "approval_outcome", equals: "rejected" }, () => ""), "se rechazó");
    const names = { workflow: () => "Facturas", webhook: () => "https://example.com/h" };
    assert.equal(describeAction({ type: "request_approval", workflow_id: "w" }, names), "pedir aprobación con el flujo «Facturas»");
    assert.equal(describeAction({ type: "send_webhook", webhook_id: "h" }, names), "avisar a https://example.com/h");
  });

  it("says each value the way people read it", () => {
    const say = (cond: Record<string, unknown>) => describeCondition(cond, () => "");
    assert.equal(say({ type: "category", equals: "contract" }), "el tipo es «Contrato»");
    assert.equal(say({ type: "field", field: "fecha_emision", op: "lt", date: "2026-03-01" }), "la fecha de emisión es anterior al 01-03-2026");
    assert.equal(say({ type: "field", field: "rut_emisor", op: "eq", text: "77.777.777-7" }), "el RUT del emisor es igual a «77.777.777-7»");
    assert.equal(say({ type: "field", field: "centro_costo", op: "ne", number: 0 }), "«centro_costo» es distinto de 0");
    assert.equal(say({ type: "low_confidence", min_fields: 1 }), "al menos 1 dato quedó dudoso");
    assert.equal(say({ type: "low_confidence", threshold: 0.6, min_fields: 2 }), "al menos 2 datos quedaron con menos de 60% de confianza");
  });

  it("reads a whole rule as one sentence", () => {
    const names = { project: () => "Ferretería", workflow: () => "Facturas", webhook: () => "https://example.com/h" };
    assert.equal(
      ruleSentence(
        {
          event: "document.processed",
          project_id: "p",
          conditions: [{ type: "category", equals: "invoice" }, { type: "field", field: "total", op: "gt", number: 500000 }],
          actions: [{ type: "add_tag", tag: "grande" }, { type: "request_approval" }],
        },
        names,
      ),
      "Cuando se termine de leer un documento en el proyecto «Ferretería», si el tipo es «Factura / DTE» y el total es mayor que 500.000, etiquetar el documento como «grande» y pedir aprobación con el flujo que corresponda.",
    );
    assert.equal(
      ruleSentence({ event: "document.failed", project_id: null, conditions: [], actions: [{ type: "add_tag", tag: "x" }] }, names),
      "Cuando no se pueda leer un documento, etiquetar el documento como «x».",
    );
  });

  it("does not invent a name the reader cannot see", () => {
    const hidden = { project: () => "", workflow: () => "", webhook: () => "" };
    assert.equal(describeCondition({ type: "project", project_id: "p" }, hidden.project), "está en un proyecto que no puedes ver");
    assert.equal(describeAction({ type: "request_approval", workflow_id: "w" }, hidden), "pedir aprobación con un flujo ya elegido");
    assert.equal(describeAction({ type: "send_webhook", webhook_id: "h" }, hidden), "avisar a un webhook registrado");
  });

  it("puts the detail of a run in words and keeps a code it does not know", () => {
    assert.equal(describeRunDetail("add_tag:TAGGED; send_webhook:WEBHOOK_INACTIVE"), "Etiqueta puesta; no se avisó: el webhook está apagado");
    assert.equal(describeRunDetail("conditions: field:FIELD_MISSING, category:CATEGORY_DIFFERENT"), "El documento no trae ese dato; el documento es de otro tipo");
    assert.equal(describeRunDetail("add_tag:OTRO"), "OTRO");
  });
});

describe("runsPath and errors", () => {
  it("builds the runs query", () => {
    assert.equal(
      runsPath("o", { ruleId: "r", status: "failed", limit: 5, offset: 10 }),
      "/api/v1/automations/runs?organization_id=o&rule_id=r&status=failed&limit=5&offset=10",
    );
    assert.equal(runsPath("o"), "/api/v1/automations/runs?organization_id=o&limit=20&offset=0");
  });

  it("maps known error codes", () => {
    assert.match(apiErrorMessage("AUTOMATION_ACTIVE_LIMIT", "x"), /20 reglas activas/);
    assert.match(apiErrorMessage({ code: "AUTOMATION_REFERENCE_INVALID" }, "x"), /webhook/);
    assert.equal(apiErrorMessage({ other: 1 }, "respaldo"), "respaldo");
  });
});
