// Calendario documental (M11): grilla del mes, navegación con teclado, ruta de la API y etiquetas.
// Datos sintéticos. La aritmética de fechas no depende de la zona horaria; se fija una con horario de
// verano para comprobarlo.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

process.env.TZ = "America/Santiago";
const {
  EMPTY_CALENDAR_FILTERS,
  addDays,
  buildMonthGrid,
  calendarErrorMessage,
  calendarPath,
  countByType,
  dayAriaLabel,
  daysInMonth,
  eventDocumentHref,
  indexByDay,
  longDay,
  monthOf,
  monthRange,
  monthTitle,
  moveFocus,
  shiftMonth,
  shortDay,
  weekdayIndex,
} = await import("../../lib/calendar.ts");

type Day = Parameters<typeof countByType>[0] & object;
type Ev = Day["events"][number];

function event(id: string, type: string, label: string, extra: Partial<Ev> = {}): Ev {
  return {
    id,
    date: "2026-04-15",
    type,
    type_label: label,
    timeline_type: type,
    timeline_type_label: label,
    document: { id: "doc 1", filename: "sintetico.pdf", project_id: "p", project_name: "P", category: null },
    page: 3,
    fragment: "texto sintético",
    origin: "texto",
    origin_label: "Texto",
    field_name: null,
    verified: false,
    ...extra,
  };
}

describe("grilla del mes", () => {
  it("cubre el mes en semanas de lunes a domingo", () => {
    // Abril de 2026 empieza en miércoles y termina en jueves.
    const weeks = buildMonthGrid({ year: 2026, month: 4 });
    assert.equal(weeks.length, 5);
    assert.ok(weeks.every((w) => w.length === 7));
    assert.deepEqual(
      weeks[0].map((c) => [c.iso, c.inMonth]),
      [
        ["2026-03-30", false],
        ["2026-03-31", false],
        ["2026-04-01", true],
        ["2026-04-02", true],
        ["2026-04-03", true],
        ["2026-04-04", true],
        ["2026-04-05", true],
      ],
    );
    assert.equal(weeks[4][6].iso, "2026-05-03");
    const inMonth = weeks.flat().filter((c) => c.inMonth);
    assert.equal(inMonth.length, 30);
    assert.deepEqual(
      inMonth.map((c) => c.day),
      Array.from({ length: 30 }, (_, i) => i + 1),
    );
  });

  it("maneja febrero bisiesto, meses de seis semanas y el cambio de horario", () => {
    assert.equal(daysInMonth(2028, 2), 29);
    assert.equal(daysInMonth(2026, 2), 28);
    // Febrero de 2027 empieza en lunes y tiene exactamente cuatro semanas.
    assert.equal(buildMonthGrid({ year: 2027, month: 2 }).length, 4);
    // Agosto de 2026 empieza en sábado: seis semanas.
    assert.equal(buildMonthGrid({ year: 2026, month: 8 }).length, 6);
    // Septiembre de 2026 cruza el cambio de horario de Chile: ningún día se repite ni falta.
    const sept = buildMonthGrid({ year: 2026, month: 9 }).flat().map((c) => c.iso);
    assert.equal(new Set(sept).size, sept.length);
    assert.equal(addDays("2026-09-05", 1), "2026-09-06");
    assert.equal(addDays("2026-04-04", 1), "2026-04-05");
  });

  it("calcula rangos, meses vecinos y días de la semana", () => {
    assert.deepEqual(monthRange({ year: 2026, month: 2 }), { from: "2026-02-01", to: "2026-02-28" });
    assert.deepEqual(shiftMonth({ year: 2026, month: 12 }, 1), { year: 2027, month: 1 });
    assert.deepEqual(shiftMonth({ year: 2026, month: 1 }, -1), { year: 2025, month: 12 });
    assert.deepEqual(shiftMonth({ year: 2026, month: 5 }, -14), { year: 2025, month: 3 });
    assert.equal(weekdayIndex("2026-04-13"), 0); // lunes
    assert.equal(weekdayIndex("2026-04-19"), 6); // domingo
    assert.deepEqual(monthOf("2026-04-15"), { year: 2026, month: 4 });
    assert.equal(monthOf("15/04/2026"), null);
  });
});

describe("navegación con teclado", () => {
  it("mueve por días, semanas y meses", () => {
    assert.equal(moveFocus("2026-04-15", "ArrowLeft"), "2026-04-14");
    assert.equal(moveFocus("2026-04-30", "ArrowRight"), "2026-05-01");
    assert.equal(moveFocus("2026-04-02", "ArrowUp"), "2026-03-26");
    assert.equal(moveFocus("2026-04-29", "ArrowDown"), "2026-05-06");
    assert.equal(moveFocus("2026-04-15", "Home"), "2026-04-13");
    assert.equal(moveFocus("2026-04-15", "End"), "2026-04-19");
    assert.equal(moveFocus("2026-03-31", "PageUp"), "2026-02-28");
    assert.equal(moveFocus("2026-01-31", "PageDown"), "2026-02-28");
    assert.equal(moveFocus("2026-12-15", "PageDown"), "2027-01-15");
    assert.equal(moveFocus("2026-04-15", "Enter"), null);
    assert.equal(moveFocus("2026-04-15", "a"), null);
  });
});

describe("textos y etiquetas", () => {
  it("nombra meses y días en español", () => {
    assert.equal(monthTitle({ year: 2026, month: 4 }), "Abril de 2026");
    assert.equal(shortDay("2026-04-15"), "miércoles 15");
    assert.equal(shortDay("sin fecha"), "sin fecha");
    assert.equal(longDay("2026-04-15"), "miércoles 15 de abril de 2026");
    assert.equal(dayAriaLabel("2026-04-15", 0), "miércoles 15 de abril de 2026, sin eventos");
    assert.equal(dayAriaLabel("2026-04-15", 1), "miércoles 15 de abril de 2026, 1 evento");
    assert.equal(dayAriaLabel("2026-04-15", 3), "miércoles 15 de abril de 2026, 3 eventos");
  });

  it("cuenta por tipo en el orden de los tipos", () => {
    const day = {
      date: "2026-04-15",
      count: 4,
      events: [
        event("a", "otro", "Otro"),
        event("b", "pago", "Pago"),
        event("c", "vencimiento", "Vencimiento"),
        event("d", "pago", "Pago"),
      ],
    };
    assert.deepEqual(countByType(day), [
      { code: "vencimiento", label: "Vencimiento", count: 1 },
      { code: "pago", label: "Pago", count: 2 },
      { code: "otro", label: "Otro", count: 1 },
    ]);
    assert.deepEqual(countByType(undefined), []);
    assert.equal(indexByDay([day]).get("2026-04-15"), day);
  });

  it("arma la ruta de la API y el enlace al documento", () => {
    const range = { from: "2026-04-01", to: "2026-04-30" };
    assert.equal(
      calendarPath("org-1", range, EMPTY_CALENDAR_FILTERS),
      "/api/v1/calendar?organization_id=org-1&from=2026-04-01&to=2026-04-30",
    );
    assert.equal(
      calendarPath("org-1", range, { projectId: "p 1", eventType: "pago" }, "ics"),
      "/api/v1/calendar.ics?organization_id=org-1&from=2026-04-01&to=2026-04-30&project_id=p+1&event_type=pago",
    );
    assert.equal(eventDocumentHref(event("a", "pago", "Pago")), "/documents/doc%201?page=3");
    assert.equal(eventDocumentHref(event("a", "pago", "Pago", { page: null })), "/documents/doc%201");
  });

  it("traduce los errores de la API", () => {
    assert.match(calendarErrorMessage(422, "DATE_RANGE_TOO_LARGE"), /400 días/);
    assert.match(calendarErrorMessage(404, "PROJECT_NOT_FOUND"), /proyecto/);
    assert.match(calendarErrorMessage(403, "FORBIDDEN", "ics"), /exportar/);
    assert.match(calendarErrorMessage(403, undefined), /ver el calendario/);
    assert.match(calendarErrorMessage(429, undefined), /Espera/);
    assert.match(calendarErrorMessage(500, undefined, "ics"), /\.ics/);
  });
});
