// Dates in Chile's time zone. TZ is set before the module is loaded, because Intl resolves the
// time zone when the formatters are created.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

process.env.TZ = "America/Santiago";
const { formatDateCL, formatDateTimeCL } = await import("../../lib/format.ts");

describe("dates in America/Santiago", () => {
  it("shows a date without a time as that same day", () => {
    // new Date("2026-12-22") is UTC midnight, the evening of the 21st in Chile.
    assert.equal(formatDateCL("2026-12-22"), "22-12-2026");
    assert.equal(formatDateCL("2026-01-01"), "01-01-2026");
    assert.equal(formatDateCL("2026-07-15"), "15-07-2026"); // winter time, UTC-4
  });

  it("shows an instant in UTC as the local day it falls on", () => {
    // 02:00 UTC on the 22nd is 23:00 on the 21st in Chile (summer time, UTC-3).
    assert.equal(formatDateCL("2026-12-22T02:00:00Z"), "21-12-2026");
    assert.equal(formatDateCL("2026-12-22T15:00:00Z"), "22-12-2026");
  });

  it("still rejects an impossible or malformed date", () => {
    assert.equal(formatDateCL("2026-13-45"), "—");
    assert.equal(formatDateCL("2026-02-30"), "—");
    assert.equal(formatDateCL("22/12/2026x"), "—");
  });
});

describe("formatDateTimeCL on a date without a time", () => {
  it("shows the day and invents no time", () => {
    // It used to show "22-12-2026, 00:00": a midnight nobody wrote (QA note on #150).
    assert.equal(formatDateTimeCL("2026-12-22"), formatDateCL("2026-12-22"));
    assert.equal(formatDateTimeCL("2026-12-22"), "22-12-2026");
    assert.equal(formatDateTimeCL("2026-13-45"), "—"); // an impossible day stays invalid
    assert.equal(formatDateTimeCL("2026-02-30"), "—");
  });
});

describe("formatDateTimeCL on an instant", () => {
  it("still shows the local time", () => {
    // es-CL may use a 24-hour or a 12-hour clock depending on the ICU data.
    assert.match(formatDateTimeCL("2026-12-22T15:30:00Z"), /^22-12-2026,? (12:30|12:30\s?p\.\s?m\.)$/);
  });
});

