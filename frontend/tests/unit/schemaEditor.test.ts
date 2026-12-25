// Pruebas de la lógica pura del editor de campos (M2). Corre con `npm run test:unit` (node --test).
// Datos sintéticos.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  ISO_DATE_PATTERN,
  MAX_SCHEMA_BYTES,
  changeKind,
  explainProblem,
  hasNestedRepeat,
  modelToSchema,
  moveField,
  newField,
  problemsByField,
  schemaToModel,
  starterModel,
  validateModel,
  type EditorModel,
} from "../../lib/schemaEditor.ts";

function model(...fields: ReturnType<typeof newField>[]): EditorModel {
  return { fields, extra: {} };
}

describe("modelToSchema", () => {
  it("builds a strict object schema: every field listed, optional ones nullable", () => {
    const folio = newField("text", "folio");
    folio.required = true;
    folio.pattern = "^F-\\d+$";
    folio.maxLength = "20";
    folio.label = "Folio";
    folio.description = "Número del documento";
    const obs = newField("text", "observacion");
    const schema = modelToSchema(model(folio, obs));
    assert.deepEqual(schema, {
      type: "object",
      properties: {
        folio: { type: "string", title: "Folio", description: "Número del documento", pattern: "^F-\\d+$", maxLength: 20 },
        observacion: { type: ["string", "null"] },
      },
      required: ["folio", "observacion"],
      additionalProperties: false,
    });
  });

  it("maps every kind to the keywords the server understands", () => {
    const rut = newField("rut", "rut_emisor");
    rut.minConfidence = "0,85";
    const fecha = newField("date", "fecha");
    const monto = newField("amount", "monto");
    monto.minimum = "0";
    monto.maximum = "1000000000";
    const cantidad = newField("number", "cantidad");
    cantidad.integer = true;
    const pagada = newField("boolean", "pagada");
    pagada.required = true;
    const moneda = newField("choice", "moneda");
    moneda.options = ["CLP", " USD ", ""];
    const props = modelToSchema(model(rut, fecha, monto, cantidad, pagada, moneda)).properties as Record<string, unknown>;
    assert.deepEqual(props.rut_emisor, {
      type: ["string", "null"], format: "cl-rut", "x-min-confidence": 0.85, "x-normalize": "rut",
    });
    assert.deepEqual(props.fecha, {
      type: ["string", "null"], format: "date", pattern: ISO_DATE_PATTERN, "x-normalize": "date",
    });
    assert.deepEqual(props.monto, { type: ["number", "null"], minimum: 0, maximum: 1000000000, "x-normalize": "amount" });
    assert.deepEqual(props.cantidad, { type: ["integer", "null"] });
    assert.deepEqual(props.pagada, { type: "boolean" });
    assert.deepEqual(props.moneda, { type: ["string", "null"], enum: ["CLP", "USD", null] });
  });

  it("builds a list of objects without per-field keywords inside", () => {
    const lineas = newField("list", "lineas");
    lineas.maxItems = "200";
    const detalle = newField("text", "detalle");
    detalle.normalize = "upper"; // ignorado: el servidor solo acepta normalización en primer nivel
    detalle.minConfidence = "0.9";
    const valor = newField("amount", "valor");
    lineas.items = [detalle, valor];
    const props = modelToSchema(model(lineas)).properties as Record<string, unknown>;
    assert.deepEqual(props.lineas, {
      type: ["array", "null"],
      items: {
        type: "object",
        properties: { detalle: { type: ["string", "null"] }, valor: { type: ["number", "null"] } },
        required: ["detalle", "valor"],
        additionalProperties: false,
      },
      maxItems: 200,
    });
  });
});

describe("schemaToModel", () => {
  it("round-trips what the editor writes", () => {
    const start = starterModel();
    const schema = modelToSchema(start);
    assert.deepEqual(modelToSchema(schemaToModel(schema)), schema);
  });

  it("reads a built-in template (nullable fields, cl-rut)", () => {
    const m = schemaToModel({
      type: "object",
      properties: {
        folio: { type: ["string", "null"] },
        emisor_rut: { type: ["string", "null"], format: "cl-rut" },
        monto_total: { type: ["number", "null"] },
      },
      required: ["folio", "emisor_rut", "monto_total"],
      additionalProperties: false,
    });
    assert.deepEqual(m.fields.map((f) => [f.name, f.kind, f.required]), [
      ["folio", "text", false],
      ["emisor_rut", "rut", false],
      ["monto_total", "number", false],
    ]);
    // Un RUT de plantilla sin x-normalize no gana una normalización que nadie pidió.
    assert.equal(m.fields[1].normalize, "");
  });

  it("keeps what it cannot represent untouched, at the root and per field", () => {
    const schema = {
      type: "object",
      title: "Mi esquema",
      $defs: { monto: { type: "number" } },
      properties: {
        total: { $ref: "#/$defs/monto" },
        partes: { type: "object", properties: { a: { type: "string" } } },
        nota: { type: "string", examples: ["hola"] },
      },
      required: ["total"],
      additionalProperties: false,
    };
    const m = schemaToModel(schema);
    assert.deepEqual(m.fields.map((f) => f.kind), ["custom", "custom", "text"]);
    const out = modelToSchema(m);
    assert.deepEqual(out.$defs, schema.$defs);
    assert.equal(out.title, "Mi esquema");
    const props = out.properties as Record<string, unknown>;
    assert.deepEqual(props.total, { $ref: "#/$defs/monto" });
    assert.deepEqual(props.partes, schema.properties.partes);
    assert.deepEqual(props.nota, { examples: ["hola"], type: ["string", "null"] });
    assert.deepEqual(out.required, ["total", "nota"]);
  });

  it("converts the old min_confidence key to x-min-confidence", () => {
    const m = schemaToModel({ type: "object", properties: { folio: { type: "string", min_confidence: 0.9 } } });
    assert.equal(m.fields[0].minConfidence, "0.9");
    const props = modelToSchema(m).properties as Record<string, Record<string, unknown>>;
    assert.equal(props.folio["x-min-confidence"], 0.9);
    assert.equal("min_confidence" in props.folio, false);
  });

  it("reads a list of objects and an amount", () => {
    const m = schemaToModel({
      type: "object",
      properties: {
        total: { type: "number", "x-normalize": "amount", "x-min-confidence": 0.8 },
        lineas: { type: "array", items: { type: "object", properties: { d: { type: "string" } }, required: ["d"] } },
      },
      required: ["total", "lineas"],
    });
    assert.equal(m.fields[0].kind, "amount");
    assert.equal(m.fields[0].required, true);
    assert.equal(m.fields[0].minConfidence, "0.8");
    assert.equal(m.fields[1].kind, "list");
    assert.deepEqual(m.fields[1].items.map((f) => [f.name, f.required]), [["d", true]]);
  });

  it("returns an empty model for something that is not an object", () => {
    assert.deepEqual(schemaToModel(null), { fields: [], extra: {} });
    assert.deepEqual(schemaToModel([1, 2]), { fields: [], extra: {} });
  });
});

describe("validateModel", () => {
  it("accepts the starter model", () => {
    assert.deepEqual(validateModel(starterModel()), []);
  });

  it("refuses an empty model", () => {
    assert.equal(validateModel(model()).length, 1);
  });

  it("names the field of every obvious error", () => {
    const bad = newField("text", "1folio");
    const dup1 = newField("text", "rut");
    const dup2 = newField("number", "rut");
    const regex = newField("text", "glosa");
    regex.pattern = "(\\w*\\s?)*";
    const conf = newField("text", "conf");
    conf.minConfidence = "1.5";
    const range = newField("amount", "monto");
    range.minimum = "10";
    range.maximum = "1";
    const opts = newField("choice", "moneda");
    opts.options = ["CLP", "CLP"];
    const errors = validateModel(model(bad, dup1, dup2, regex, conf, range, opts));
    const fields = errors.map((e) => e.field);
    assert.deepEqual(fields, ["1folio", "rut", "glosa", "conf", "monto", "moneda"]);
  });

  it("checks patterns the way the server will", () => {
    for (const pattern of ["^\\p{L}+$", "(", "x".repeat(1001)]) {
      const f = newField("text", "a");
      f.pattern = pattern;
      assert.equal(validateModel(model(f)).length, 1, pattern);
    }
  });

  it("reports subfields of a list under the list's name", () => {
    const lista = newField("list", "lineas");
    lista.items = [newField("text", "ok"), newField("text", "mal nombre")];
    const errors = validateModel(model(lista));
    assert.deepEqual(errors.map((e) => [e.field, e.path]), [["lineas", "lineas.mal nombre"]]);
    lista.items = [];
    assert.equal(validateModel(model(lista))[0].field, "lineas");
  });

  it("refuses a schema over 64 KiB", () => {
    const fields = Array.from({ length: 40 }, (_, i) => {
      const f = newField("text", `campo_${i}`);
      f.description = "x".repeat(2000);
      return f;
    });
    const errors = validateModel(model(...fields));
    assert.ok(errors.some((e) => e.field === null && e.message.includes(String(MAX_SCHEMA_BYTES))));
  });
});

describe("hasNestedRepeat", () => {
  it("flags the shapes the server refuses", () => {
    for (const p of ["(a+)+", "(\\w*\\s?)*", "(a*)*b", "((ab)+c)+", "(?:x+y)+", "([a-z]+)*", "(a+){2,}", "(a{1,}){1,200}"]) {
      assert.equal(hasNestedRepeat(p), true, p);
    }
  });

  it("lets through safe shapes", () => {
    for (const p of ["^\\d{4}-\\d{2}-\\d{2}$", "(a++)+", "(?>a+)+", "[\\w-]+", "(ab)+", "(a+)?", "\\(a+\\)+", "(a{1,5})+", "[(]+"]) {
      assert.equal(hasNestedRepeat(p), false, p);
    }
  });
});

describe("server problems", () => {
  it("splits problems per field and explains them in Spanish", () => {
    const { byField, general } = problemsByField([
      { field: "folio", problem: "has a pattern longer than 1000 characters or with nested unbounded repeats" },
      { field: "monto", problem: "x-normalize must be one of trim, upper" },
      { field: null, problem: "not valid JSON Schema (type check failed)" },
    ]);
    assert.deepEqual(Object.keys(byField), ["folio", "monto"]);
    assert.match(byField.folio[0], /repite/);
    assert.equal(general.length, 1);
    assert.match(explainProblem("something new"), /something new/);
  });
});

describe("editing helpers", () => {
  it("moves a field and ignores moves past the ends", () => {
    assert.deepEqual(moveField(["a", "b", "c"], 0, 1), ["b", "a", "c"]);
    assert.deepEqual(moveField(["a", "b", "c"], 2, 1), ["a", "b", "c"]);
    assert.deepEqual(moveField(["a", "b", "c"], 0, -1), ["a", "b", "c"]);
  });

  it("changing the kind keeps name, label and confidence, and resets the rest", () => {
    const f = newField("text", "folio");
    f.label = "Folio";
    f.pattern = "^F";
    f.minConfidence = "0.9";
    const g = changeKind(f, "rut");
    assert.equal(g.key, f.key);
    assert.equal(g.name, "folio");
    assert.equal(g.label, "Folio");
    assert.equal(g.minConfidence, "0.9");
    assert.equal(g.pattern, "");
    assert.equal(g.normalize, "rut");
  });
});
