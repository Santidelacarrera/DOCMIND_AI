"use client";

import { useState, type ReactNode } from "react";
import { PenCircle, PenTick } from "../PenMark";

// A made-up invoice. The RUTs are repeated digits, and the paper says "Ejemplo" where a real one
// carries the tax service's stamp.
type FieldId = "supplier" | "rut" | "folio" | "issued" | "due" | "net" | "vat" | "total";

const FIELDS: Array<{ id: FieldId; label: string; value: string }> = [
  { id: "supplier", label: "Proveedor", value: "Maderas del Sur Ltda." },
  { id: "rut", label: "RUT", value: "77.777.777-7" },
  { id: "folio", label: "Folio", value: "184?" },
  { id: "issued", label: "Emisión", value: "18-12-2026" },
  { id: "due", label: "Vence", value: "17-01-2027" },
  { id: "net", label: "Neto", value: "$497.540" },
  { id: "vat", label: "IVA", value: "$94.533" },
  { id: "total", label: "Total", value: "$592.073" },
];

// The last digit is a 6, under the ink of the stamp.
const FOLIO = (
  <>
    184
    <span className="inv-covered">
      <span className="inv-digit">6</span>
      <span className="inv-stamp" aria-hidden="true">
        <b>Recibido</b>
        29 dic 2026
      </span>
    </span>
  </>
);

const LINES = [
  ["40", "Pino cepillado 2x4, 3,20 m", "3.890", "155.600"],
  ["12", "Terciado estructural 15 mm", "24.500", "294.000"],
  ["6", "Tornillo volcanita, caja", "7.990", "47.940"],
];

export default function InvoiceDemo({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<FieldId>("total");
  const [folio, setFolio] = useState<"1846" | "1848" | null>(null);

  // The place on the paper that a field came from, circled while that field is chosen.
  const spot = (id: FieldId, content: ReactNode) => (
    <span className="inv-spot">
      {content}
      {active === id && <PenCircle draw key={id} />}
    </span>
  );

  return (
    <div className="demo">
      <figure className="invoice">
        <div className="inv-top">
          <div className="inv-issuer">
            <strong>{spot("supplier", "Maderas del Sur Ltda.")}</strong>
            <span>Venta de maderas y materiales</span>
            <span>Camino Los Pinos s/n, Temuco</span>
          </div>
          <div className="inv-box">
            <span>R.U.T.: {spot("rut", "77.777.777-7")}</span>
            <span>Factura electrónica</span>
            <span>Nº {spot("folio", FOLIO)}</span>
          </div>
        </div>

        <dl className="inv-client">
          <div>
            <dt>Señores</dt>
            <dd>Ferretería El Roble</dd>
          </div>
          <div>
            <dt>R.U.T.</dt>
            <dd>76.000.000-0</dd>
          </div>
          <div>
            <dt>Emisión</dt>
            <dd>{spot("issued", "18 de diciembre de 2026")}</dd>
          </div>
          <div>
            <dt>Vencimiento</dt>
            <dd>{spot("due", "17 de enero de 2027")}</dd>
          </div>
        </dl>

        <table className="inv-lines">
          <thead>
            <tr>
              <th>Cant.</th>
              <th>Detalle</th>
              <th>Precio</th>
              <th>Total</th>
            </tr>
          </thead>
          <tbody>
            {LINES.map(([qty, item, price, total]) => (
              <tr key={item}>
                <td>{qty}</td>
                <td>{item}</td>
                <td>{price}</td>
                <td>{total}</td>
              </tr>
            ))}
          </tbody>
        </table>

        <div className="inv-bottom">
          <figcaption>Ejemplo: esta factura y sus datos son inventados.</figcaption>
          <dl className="inv-totals">
            <div>
              <dt>Neto</dt>
              <dd>{spot("net", "497.540")}</dd>
            </div>
            <div>
              <dt>IVA 19%</dt>
              <dd>{spot("vat", "94.533")}</dd>
            </div>
            <div>
              <dt>Total</dt>
              <dd>{spot("total", "592.073")}</dd>
            </div>
          </dl>
        </div>
      </figure>

      <div className="demo-side">
        {children}
        <div className="reading">
          <p id="reading-title">Lo que leyó DocuMind. Toca un dato y mira de dónde salió.</p>
          <ul aria-labelledby="reading-title">
            {FIELDS.map((f) => {
              const doubtful = f.id === "folio" && folio === null;
              return (
                <li key={f.id} className={doubtful ? "doubtful" : undefined}>
                  <button type="button" aria-pressed={active === f.id} onClick={() => setActive(f.id)}>
                    <span>{f.label}</span>
                    <span className="printed">{f.id === "folio" && folio ? folio : f.value}</span>
                    {f.id === "folio" && folio && <PenTick seed="folio" draw label="Lo revisaste tú" />}
                  </button>
                  {doubtful && (
                    <div className="ask">
                      <span>El timbre tapa el último número. ¿Cuál es?</span>
                      <button
                        type="button"
                        onClick={() => {
                          setFolio("1846");
                          setActive("folio");
                        }}
                      >
                        1846
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setFolio("1848");
                          setActive("folio");
                        }}
                      >
                        1848
                      </button>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      </div>
    </div>
  );
}
