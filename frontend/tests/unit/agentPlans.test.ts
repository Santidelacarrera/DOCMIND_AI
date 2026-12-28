// Unit tests for the agent plan panel helpers (M8). Run with `npm run test:unit`.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  canCancel,
  excelFilename,
  planCodeMessage,
  planErrorMessage,
  planStatusLabel,
  progressPercent,
  shouldPoll,
  statusTone,
  stepStatusLabel,
} from "../../lib/agentPlans.ts";

describe("plan status helpers", () => {
  it("labels statuses in Spanish and keeps unknown ones", () => {
    assert.equal(planStatusLabel("awaiting_confirmation"), "Espera tu confirmación");
    assert.equal(stepStatusLabel("skipped"), "Omitido");
    assert.equal(planStatusLabel("weird"), "weird");
  });
  it("polls only while the plan changes by itself", () => {
    assert.equal(shouldPoll("queued"), true);
    assert.equal(shouldPoll("running"), true);
    assert.equal(shouldPoll("awaiting_confirmation"), false);
    assert.equal(shouldPoll("completed"), false);
  });
  it("allows cancelling only unfinished plans", () => {
    assert.equal(canCancel("proposed"), true);
    assert.equal(canCancel("awaiting_confirmation"), true);
    assert.equal(canCancel("completed"), false);
    assert.equal(canCancel("rejected"), false);
  });
  it("maps tones and progress", () => {
    assert.equal(statusTone("completed"), "ok");
    assert.equal(statusTone("failed"), "danger");
    assert.equal(statusTone("running"), "accent");
    assert.equal(progressPercent({ done: 2, total: 5 }), 40);
    assert.equal(progressPercent({ done: 0, total: 0 }), 0);
    assert.equal(progressPercent({ done: 9, total: 5 }), 100);
  });
});

describe("plan errors", () => {
  it("explains known codes and statuses", () => {
    assert.equal(planErrorMessage(422, "UNKNOWN_TOOL"), "El plan usa una herramienta que no existe.");
    assert.equal(planErrorMessage(429, "RATE_LIMITED").startsWith("Demasiadas"), true);
    assert.equal(planErrorMessage(429, "PLAN_ACTIVE_LIMIT").includes("máximo de planes en curso"), true);
    assert.equal(planCodeMessage("USER_INACTIVE")?.includes("desactivada"), true);
    assert.equal(planErrorMessage(403, "INSUFFICIENT_SCOPE").includes("permiso"), true);
    assert.equal(planErrorMessage(500, undefined), "No se pudo completar la operación del plan.");
    assert.equal(planCodeMessage("ACTION_EXPIRED"), "La confirmación expiró: el plan se detuvo.");
    assert.equal(planCodeMessage("X_Y"), "Código: X_Y");
    assert.equal(planCodeMessage(null), null);
  });
});

describe("excelFilename", () => {
  it("keeps the API's ASCII xlsx name and falls back otherwise", () => {
    assert.equal(
      excelFilename('attachment; filename="docmind-plan-1234abcd-paso-2.xlsx"', "plan.xlsx"),
      "docmind-plan-1234abcd-paso-2.xlsx",
    );
    assert.equal(excelFilename('attachment; filename="../evil.exe"', "plan.xlsx"), "plan.xlsx");
    assert.equal(excelFilename(null, "plan.xlsx"), "plan.xlsx");
  });
});
