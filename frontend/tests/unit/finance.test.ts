// Unit tests for the financial panel helpers (query string, errors, chart geometry). Run with
// `npm run test:unit`. Values are synthetic.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  buildChart,
  filtersError,
  financeErrorMessage,
  financeQuery,
  formatShare,
  monthLabel,
} from "../../lib/finance.ts";

const none = { dateFrom: "", dateTo: "", projectId: "", field: "" };

describe("financeQuery", () => {
  it("sends only the filters that are set", () => {
    assert.equal(financeQuery("org-1", none), "organization_id=org-1");
    const q = new URLSearchParams(
      financeQuery("org-1", { dateFrom: "2026-01-01", dateTo: "2026-01-31", projectId: "p1", field: " total_amount " }, {
        format: "csv",
      }),
    );
    assert.equal(q.get("date_from"), "2026-01-01");
    assert.equal(q.get("date_to"), "2026-01-31");
    assert.equal(q.get("project_id"), "p1");
    assert.equal(q.get("field"), "total_amount");
    assert.equal(q.get("format"), "csv");
  });

  it("drops malformed dates and encodes values", () => {
    const q = new URLSearchParams(financeQuery("a&b", { ...none, dateFrom: "01/02/2026", field: "monto&x" }));
    assert.equal(q.get("organization_id"), "a&b");
    assert.equal(q.get("date_from"), null);
    assert.equal(q.get("field"), "monto&x");
  });
});

describe("filtersError and financeErrorMessage", () => {
  it("rejects an inverted range", () => {
    assert.match(filtersError({ ...none, dateFrom: "2026-03-01", dateTo: "2026-01-01" }) ?? "", /posterior/);
    assert.equal(filtersError({ ...none, dateFrom: "2026-01-01", dateTo: "2026-01-01" }), null);
  });

  it("explains the server codes", () => {
    assert.match(financeErrorMessage(422, "FIELD_NOT_AMOUNT"), /no es un campo de monto/);
    assert.match(financeErrorMessage(422, "DATE_RANGE_INVALID"), /rango de fechas/);
    assert.match(financeErrorMessage(404, "PROJECT_NOT_FOUND"), /no tienes acceso/);
    assert.match(financeErrorMessage(403, "FORBIDDEN"), /permiso/);
    assert.match(financeErrorMessage(429, null), /Demasiadas/);
    assert.match(financeErrorMessage(500, null), /No se pudo/);
  });
});

describe("monthLabel and formatShare", () => {
  it("labels months in Spanish", () => {
    assert.equal(monthLabel("2026-03"), "mar 2026");
    assert.equal(monthLabel("2026-12"), "dic 2026");
    assert.equal(monthLabel("2026-13"), "2026-13");
    assert.equal(monthLabel("sin fecha"), "sin fecha");
  });

  it("formats shares as percentages", () => {
    assert.equal(formatShare(null), "—");
    assert.equal(formatShare(0.4).replace(/\s/g, " "), "40 %");
  });
});

describe("buildChart", () => {
  it("scales bars to the largest total and keeps empty months", () => {
    const chart = buildChart(
      [
        { month: "2026-01", total: 4000 },
        { month: "2026-02", total: 0 },
        { month: "2026-03", total: 2000 },
      ],
      100,
      100,
      10,
    );
    assert.equal(chart.bars.length, 3);
    assert.equal(chart.max, 4000);
    assert.equal(chart.baseline, 90);
    assert.equal(chart.bars[0].height, 80);
    assert.equal(chart.bars[0].y, 10);
    assert.equal(chart.bars[1].height, 0);
    assert.equal(chart.bars[2].height, 40);
    assert.equal(chart.bars[0].label, "ene 2026");
    assert.ok(chart.bars[1].x > chart.bars[0].x);
  });

  it("draws negative totals below a zero baseline", () => {
    const chart = buildChart(
      [
        { month: "2026-01", total: 300 },
        { month: "2026-02", total: -100 },
      ],
      100,
      100,
      10,
    );
    assert.equal(chart.min, -100);
    assert.equal(chart.baseline, 70);
    assert.equal(chart.bars[1].y, 70);
    assert.equal(chart.bars[1].height, 20);
  });

  it("handles an empty series", () => {
    const chart = buildChart([]);
    assert.deepEqual(chart.bars, []);
    assert.equal(chart.max, 0);
  });
});
