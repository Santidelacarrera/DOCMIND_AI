import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { count, fieldLabel, toShown, toStored } from "../../lib/fieldLabels.ts";

describe("fieldLabel", () => {
  it("names the known fields and leaves an organization's own names alone", () => {
    assert.equal(fieldLabel("rut_emisor"), "RUT del emisor");
    assert.equal(fieldLabel("customer_name"), "customer_name");
    assert.equal(fieldLabel("constructor"), "constructor");
  });
});

describe("dates in the boxes", () => {
  it("shows a stored day the Chilean way", () => {
    assert.equal(toShown("2026-12-18"), "18-12-2026");
    assert.equal(toShown("2026-13-45"), "2026-13-45");
    assert.equal(toShown("77.777.777-7"), "77.777.777-7");
    assert.equal(toShown("2026-12-18T10:00:00Z"), "2026-12-18T10:00:00Z");
  });

  it("saves the same value back when nobody changed it", () => {
    for (const stored of ["2026-12-18", "2026-13-45", "1846", "", "18-12-2026", "{\"a\":1}"]) {
      assert.equal(toStored(toShown(stored), stored), stored);
    }
  });

  it("turns a corrected day into the stored form, and only for a field that held one", () => {
    assert.equal(toStored("3/1/2027", "2026-12-18"), "2027-01-03");
    assert.equal(toStored("31-02-2027", "2026-12-18"), "31-02-2027");
    assert.equal(toStored("sin fecha", "2026-12-18"), "sin fecha");
    assert.equal(toStored("03-01-2027", "FA-22"), "03-01-2027");
  });
});

describe("count", () => {
  it("agrees in number and groups thousands", () => {
    assert.equal(count(1, "dato", "datos"), "1 dato");
    assert.equal(count(0, "dato", "datos"), "0 datos");
    assert.equal(count(12500, "página", "páginas"), "12.500 páginas");
  });
});
