// Unit tests for the automation helpers of /automations (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  apiErrorMessage,
  buildRule,
  conditionTypesFor,
  describeAction,
  describeCondition,
  emptyAction,
  emptyCondition,
  parseNumberCL,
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
    assert.equal(describeCondition({ type: "field", field: "total", op: "gte", number: 5 }, () => ""), "total mayor o igual a 5");
    assert.equal(describeCondition({ type: "project", project_id: "p" }, () => "Ventas"), "proyecto = Ventas");
    assert.equal(describeCondition({ type: "approval_outcome", equals: "rejected" }, () => ""), "aprobación rechazada");
    const names = { workflow: () => "Facturas", webhook: () => "https://example.com/h" };
    assert.equal(describeAction({ type: "request_approval", workflow_id: "w" }, names), "aprobación con «Facturas»");
    assert.equal(describeAction({ type: "send_webhook", webhook_id: "h" }, names), "webhook https://example.com/h");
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
