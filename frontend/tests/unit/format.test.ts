// Unit tests for the es-CL formatters and the RUT validator. Run with `npm run test:unit`
// (Node's built-in test runner; Node strips the TypeScript types, so no extra dependency).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  formatBytesCL,
  formatCLP,
  formatDateCL,
  formatNumberCL,
  formatRutCL,
  formatUSD,
  translateCategory,
  translateFailure,
  translateRole,
  translateStatus,
  validateRutCL,
} from "../../lib/format.ts";

// Intl may separate a currency symbol with a no-break space: compare on plain spaces.
const plain = (s: string) => s.replace(/\s/g, " ");

describe("validateRutCL", () => {
  it("accepts valid RUTs with or without dots and dash", () => {
    for (const rut of ["12.345.678-5", "12345678-5", "123456785", "7.654.321-6", "11.111.111-1"]) {
      assert.equal(validateRutCL(rut), true, rut);
    }
  });

  it("accepts a K check digit in either case", () => {
    assert.equal(validateRutCL("10.000.013-K"), true);
    assert.equal(validateRutCL("10000013-k"), true);
    assert.equal(validateRutCL("6.000.000-K"), true);
  });

  it("rejects a wrong check digit, a short body and garbage", () => {
    for (const rut of ["12.345.678-4", "10.000.013-0", "12345-6", "", "abc", "123456789012-3", "000000000-0"]) {
      assert.equal(validateRutCL(rut), false, rut);
    }
  });
});

describe("formatRutCL", () => {
  it("adds dots and a dash and upper-cases K", () => {
    assert.equal(formatRutCL("123456785"), "12.345.678-5");
    assert.equal(formatRutCL("10000013k"), "10.000.013-K");
    assert.equal(formatRutCL("7654321-6"), "7.654.321-6");
  });

  it("leaves a one-character input as it is", () => {
    assert.equal(formatRutCL("1"), "1");
    assert.equal(formatRutCL(""), "");
  });
});

describe("money and numbers", () => {
  it("formats CLP without decimals and rounds", () => {
    assert.match(plain(formatCLP(1234567)), /^\$ ?1\.234\.567$/);
    assert.match(plain(formatCLP(1234567.6)), /1\.234\.568/);
    assert.match(plain(formatCLP(-412300)), /^-\$ ?412\.300$/);
    assert.equal(formatCLP(null), "—");
    assert.equal(formatCLP(Number.NaN), "—");
  });

  it("formats USD with the currency code and shows 'A medida' when there is no price", () => {
    assert.match(formatUSD(49.5), /^\$49\.5 USD$/);
    assert.equal(formatUSD(undefined), "A medida");
  });

  it("uses dots for thousands", () => {
    assert.equal(formatNumberCL(1234567), "1.234.567");
    assert.equal(formatNumberCL(null), "0");
  });

  it("formats bytes with a decimal comma under 10", () => {
    assert.equal(formatBytesCL(0), "0 B");
    assert.equal(formatBytesCL(512), "512 B");
    assert.equal(formatBytesCL(1536), "1,5 KB");
    assert.equal(formatBytesCL(20 * 1024 * 1024), "20 MB");
  });
});

describe("dates", () => {
  it("shows a dash for a missing or invalid date", () => {
    assert.equal(formatDateCL(null), "—");
    assert.equal(formatDateCL("not a date"), "—");
  });

  it("formats day, month and year in that order", () => {
    assert.match(formatDateCL(new Date(2026, 11, 22)), /^22[-/]12[-/]2026$/);
  });
});

describe("labels", () => {
  it("translates known values whatever their case", () => {
    assert.equal(translateStatus("completed"), "Listo");
    assert.equal(translateStatus("OCR_PROCESSING"), "Leyendo la imagen");
    assert.equal(translateCategory("INVOICE"), "Factura");
    assert.equal(translateRole("viewer"), "Lector");
  });

  it("falls back to the raw value or a default", () => {
    assert.equal(translateStatus("SOMETHING_NEW"), "SOMETHING_NEW");
    assert.equal(translateStatus(null), "Pendiente");
    assert.equal(translateCategory(undefined), "Sin categoría");
    assert.equal(translateRole(""), "Miembro");
  });
});

describe("why a document could not be read", () => {
  it("says what to do, and keeps an unknown code in view", () => {
    assert.match(translateFailure("PDF_ENCRYPTED"), /contraseña/);
    assert.equal(translateFailure("SOMETHING_NEW"), "No se pudo leer (SOMETHING_NEW).");
    assert.equal(translateFailure("constructor"), "No se pudo leer (constructor).");
  });
});

describe("RUT typed with spaces or leading zeros", () => {
  it("validates and formats it like the plain RUT", () => {
    for (const rut of ["12 345 678 5", " 12.345.678-5 ", "012.345.678-5", "0012345678-5"]) {
      assert.equal(validateRutCL(rut), true, rut);
      assert.equal(formatRutCL(rut), "12.345.678-5", rut);
    }
    assert.equal(formatRutCL("0 10.000.013 k"), "10.000.013-K");
  });
});
