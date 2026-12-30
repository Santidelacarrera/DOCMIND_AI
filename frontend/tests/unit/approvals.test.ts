// Unit tests for the approval-workflow helpers of /approvals (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  EMPTY_STEP,
  PENDING_REQUEST_CORRECTION_WARNING,
  approvalErrorMessage,
  buildSteps,
  describeStep,
  fieldSavedNotice,
  progressLabel,
  requestsPath,
} from "../../lib/approvals.ts";

describe("buildSteps", () => {
  it("builds role and people steps", () => {
    assert.deepEqual(
      buildSteps([
        { ...EMPTY_STEP, name: " Área " },
        { ...EMPTY_STEP, name: "Gerencia", mode: "people", userIds: ["u1", "u2", "u1"], required: "2" },
      ]),
      {
        steps: [
          { name: "Área", min_role: "member", user_ids: null, required_approvals: 1 },
          { name: "Gerencia", min_role: null, user_ids: ["u1", "u2"], required_approvals: 2 },
        ],
      },
    );
  });

  it("refuses what the backend would refuse", () => {
    assert.ok("error" in buildSteps([]));
    assert.ok("error" in buildSteps(Array.from({ length: 7 }, () => ({ ...EMPTY_STEP, name: "x" }))));
    assert.ok("error" in buildSteps([{ ...EMPTY_STEP, name: "  " }]));
    assert.ok("error" in buildSteps([{ ...EMPTY_STEP, name: "x", required: "6" }]));
    assert.ok("error" in buildSteps([{ ...EMPTY_STEP, name: "x", required: "1.5" }]));
    assert.ok("error" in buildSteps([{ ...EMPTY_STEP, name: "x", mode: "people", userIds: [] }]));
    assert.ok("error" in buildSteps([{ ...EMPTY_STEP, name: "x", mode: "people", userIds: ["u1"], required: "2" }]));
  });
});

describe("labels", () => {
  it("describes who decides a step", () => {
    assert.equal(
      describeStep({ name: "a", min_role: "admin", user_ids: null, required_approvals: 1 }),
      "un administrador",
    );
    assert.equal(
      describeStep({ name: "a", min_role: null, user_ids: ["u1"], required_approvals: 2 }, () => "ana@example.com"),
      "ana@example.com",
    );
    const three = { name: "a", min_role: null, user_ids: ["ana", "luis", "paz"] };
    assert.equal(describeStep({ ...three, required_approvals: 1 }), "ana, luis o paz");
    assert.equal(describeStep({ ...three, required_approvals: 2 }), "2 de ana, luis o paz");
    assert.equal(describeStep({ ...three, required_approvals: 3 }), "ana, luis y paz");
    const role = { name: "a", user_ids: null };
    assert.equal(describeStep({ ...role, min_role: "admin", required_approvals: 2 }), "2 administradores");
    assert.equal(describeStep({ ...role, min_role: "member", required_approvals: 1 }), "un miembro o administrador");
    assert.equal(describeStep({ ...role, min_role: "member", required_approvals: 3 }), "3 miembros o administradores");
  });

  it("shows the progress of a request", () => {
    const steps = [
      { name: "Área", min_role: "member" as const, user_ids: null, required_approvals: 1 },
      { name: "Gerencia", min_role: "admin" as const, user_ids: null, required_approvals: 1 },
    ];
    assert.equal(progressLabel({ status: "pending", current_step: 1, steps }), "Gerencia, etapa 2 de 2");
    assert.equal(progressLabel({ status: "pending", current_step: 0, steps: steps.slice(1) }), "Gerencia");
    assert.equal(progressLabel({ status: "rejected", current_step: 0, steps }), "Rechazada");
  });

  it("builds the list path", () => {
    assert.equal(
      requestsPath("org", { awaitingMe: true, status: "approved" }),
      "/api/v1/approvals/requests?organization_id=org&awaiting_me=true&limit=20",
    );
    assert.equal(
      requestsPath("org", { status: "approved", limit: 5, offset: 10 }),
      "/api/v1/approvals/requests?organization_id=org&status=approved&limit=5&offset=10",
    );
  });

  it("translates API errors", () => {
    assert.match(approvalErrorMessage("SEPARATION_OF_DUTIES", "x"), /separación de funciones/);
    assert.match(
      approvalErrorMessage({ code: "REVIEW_INCOMPLETE", pending_fields: ["total_amount"] }, "x"),
      /total_amount/,
    );
    assert.match(approvalErrorMessage("APPROVAL_WORKFLOW_REQUIRED", "x"), /flujo de aprobación/);
    assert.match(
      approvalErrorMessage({ code: "APPROVAL_WORKFLOW_OVERRIDE_DENIED", workflow_id: "w1" }, "x"),
      /Solo un administrador/,
    );
    assert.match(approvalErrorMessage("APPROVAL_RUN_CHANGED", "x"), /volvió a leer/);
    assert.match(approvalErrorMessage("APPROVAL_SAME_PERSON", "x"), /otra persona/);
    assert.match(approvalErrorMessage("APPROVAL_FIELDS_CHANGED", "x"), /Se corrigió un dato/);
    assert.match(approvalErrorMessage("APPROVAL_CONTENT_CHANGED", "x"), /versión nueva/);
    assert.match(approvalErrorMessage("APPROVAL_CATEGORY_REQUIRED", "x"), /aún no tiene categoría/);
    assert.equal(approvalErrorMessage("UNKNOWN", "respaldo"), "respaldo");
    assert.equal(approvalErrorMessage(null, "respaldo"), "respaldo");
  });

  it("explains that a changed field blocks the pending request", () => {
    assert.match(PENDING_REQUEST_CORRECTION_WARNING, /ya no se podrá aprobar/);
    assert.match(PENDING_REQUEST_CORRECTION_WARNING, /mismo valor no la afecta/);
    assert.equal(fieldSavedNotice("total_amount", null), "«total_amount» guardado. El valor original se conserva.");
    assert.match(fieldSavedNotice("total_amount", "r1"), /ya no se puede aprobar/);
  });
});
