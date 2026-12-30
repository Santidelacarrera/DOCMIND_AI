// Línea de tiempo documental (M5): ruta de la API, agrupación por mes y marcas de procedencia.
// Datos sintéticos. TZ se fija antes de cargar el módulo, porque Intl la resuelve al crear el formateador.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

process.env.TZ = "America/Santiago";
const {
  EMPTY_FILTERS,
  documentHref,
  filtersError,
  firstFromToday,
  groupByMonth,
  monthLabel,
  provenanceMark,
  timelineErrorMessage,
  timelinePath,
  todayISO,
} = await import("../../lib/timeline.ts");

type Ev = Parameters<typeof documentHref>[0];

function event(id: string, date: string, extra: Partial<Ev> = {}): Ev {
  return {
    id,
    date,
    type: "otro",
    type_label: "Otro",
    document: { id: "doc-1", filename: "sintetico.pdf", project_id: "p", project_name: "P", category: null },
    page: 2,
    fragment: "texto sintético",
    origin: "texto",
    origin_label: "Texto",
    field_name: null,
    verified: false,
    confidence: null,
    evidence_status: null,
    also_in_text: false,
    text_pages: [],
    ...extra,
  };
}

describe("timelinePath", () => {
  it("sends only the filters that have a value", () => {
    assert.equal(timelinePath("org-1", EMPTY_FILTERS), "/api/v1/timeline?organization_id=org-1&limit=200");
    const path = timelinePath(
      "org-1",
      { projectId: "p1", category: "invoice", eventType: "pago", dateFrom: "2026-01-01", dateTo: "2026-12-31" },
      200,
      50,
    );
    assert.equal(
      path,
      "/api/v1/timeline?organization_id=org-1&project_id=p1&category=invoice&event_type=pago" +
        "&date_from=2026-01-01&date_to=2026-12-31&limit=50&offset=200",
    );
  });
});

describe("filtersError", () => {
  it("rejects a reversed range before asking the API", () => {
    assert.equal(filtersError({ ...EMPTY_FILTERS, dateFrom: "2026-02-01", dateTo: "2026-01-01" }) !== null, true);
    assert.equal(filtersError({ ...EMPTY_FILTERS, dateFrom: "2026-01-01", dateTo: "2026-01-01" }), null);
  });
});

describe("groupByMonth", () => {
  it("keeps the API order and labels months in Spanish without shifting the day", () => {
    const groups = groupByMonth([event("a", "2026-03-01"), event("b", "2026-03-31"), event("c", "2026-04-01")]);
    assert.deepEqual(
      groups.map((g) => [g.key, g.label, g.events.map((e) => e.id)]),
      [
        ["2026-03", "Marzo de 2026", ["a", "b"]],
        ["2026-04", "Abril de 2026", ["c"]],
      ],
    );
    assert.equal(monthLabel("2026-13x"), "2026-13x");
  });
});

describe("today's line", () => {
  it("falls before the first event of today or later", () => {
    const events = [event("a", "2026-03-01"), event("b", "2026-03-31"), event("c", "2026-04-01")];
    assert.equal(firstFromToday(events, "2026-03-31"), "b");
    assert.equal(firstFromToday(events, "2026-04-02"), null);
    assert.equal(firstFromToday([], "2026-04-02"), null);
    // 23:30 in Chile is already the next day in UTC.
    assert.equal(todayISO(new Date("2026-07-02T03:30:00Z")), "2026-07-01");
  });
});

describe("links and marks", () => {
  it("links to the document page that backs the event", () => {
    assert.equal(documentHref(event("a", "2026-03-01")), "/documents/doc-1?page=2");
    assert.equal(documentHref(event("a", "2026-03-01", { page: null })), "/documents/doc-1");
  });

  it("tells a person-verified field from text detection", () => {
    assert.equal(provenanceMark(event("a", "2026-03-01")).label, "Encontrado en el texto");
    assert.deepEqual(provenanceMark(event("a", "2026-03-01", { origin: "campo_extraido", verified: true })), {
      label: "Revisado por una persona",
      byPerson: true,
    });
    assert.equal(provenanceMark(event("a", "2026-03-01", { verified: true })).byPerson, false);
    assert.equal(provenanceMark(event("a", "2026-03-01", { origin: "campo_extraido" })).label, "Está entre los datos del documento");
  });

  it("explains API error codes", () => {
    assert.match(timelineErrorMessage(422, "INVALID_DATE_RANGE"), /desde/);
    assert.match(timelineErrorMessage(429, undefined), /Espera/);
    assert.equal(timelineErrorMessage(500, "x"), "No se pudo cargar la línea de tiempo.");
  });
});
