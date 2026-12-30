import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { internalName } from "../../app/schemas/internalName.ts";
import { modelToSchema, newField, validateModel } from "../../lib/schemaEditor.ts";

describe("internalName", () => {
  it("writes a name the server accepts", () => {
    assert.equal(internalName("Fecha de emisión"), "fecha_de_emision");
    assert.equal(internalName("  N° de guía / año "), "n_de_guia_ano");
    assert.equal(internalName("2ª cuota"), "dato_2_cuota");
    assert.equal(internalName("¿?"), "");
    for (const label of ["Fecha de emisión", "2ª cuota", "x".repeat(200), "Ñandú"]) {
      const field = { ...newField("text", internalName(label)), label };
      assert.deepEqual(validateModel({ fields: [field], extra: {} }), []);
    }
  });

  it("does not repeat a name that is taken", () => {
    assert.equal(internalName("Folio", ["folio"]), "folio_2");
    assert.equal(internalName("Folio", ["folio", "folio_2"]), "folio_3");
    const twins = [newField("text", "folio"), newField("text", internalName("Folio", ["folio"]))];
    assert.deepEqual(Object.keys(modelToSchema({ fields: twins, extra: {} }).properties as object), ["folio", "folio_2"]);
  });
});
