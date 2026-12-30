import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { describe, it } from "node:test";

import { ALL_PLACES, findPlaces, PHONE_TABS } from "../../lib/navigation.ts";

describe("navigation", () => {
  it("every place is a real page, listed once", () => {
    for (const place of ALL_PLACES) {
      assert.ok(existsSync(new URL(`../../app${place.href}/page.tsx`, import.meta.url)), place.href);
    }
    assert.equal(new Set(ALL_PLACES.map((p) => p.href)).size, ALL_PLACES.length);
  });

  it("keeps four places under the thumb on a phone", () => {
    assert.deepEqual(PHONE_TABS.map((p) => p.href), ["/dashboard", "/documents", "/review", "/assistant"]);
  });

  it("finds a place by its name, by what it does and without accents", () => {
    assert.equal(findPlaces("linea de tiempo")[0].href, "/timeline");
    assert.equal(findPlaces("auditoria")[0].href, "/audit");
    assert.ok(findPlaces("webhook").some((p) => p.href === "/webhooks"));
    assert.deepEqual(findPlaces("zzz"), []);
  });
});
