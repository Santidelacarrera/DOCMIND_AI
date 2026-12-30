import Link from "next/link";
import Brand from "../components/Brand";
import { FolioProvider, SheetFolio } from "../components/landing/Folio";
import InvoiceDemo from "../components/landing/InvoiceDemo";
import "./landing.css";

// Made up: the RUTs are repeated digits. The last row is the invoice at the top of the page.
const SHEET_ROWS = [
  ["55.555.555-5", "20418", "02-12-2026", "84.034", "15.966", "100.000"],
  ["88.888.888-8", "731", "09-12-2026", "312.000", "59.280", "371.280"],
  ["66.666.666-6", "5207", "15-12-2026", "1.250.000", "237.500", "1.487.500"],
  ["77.777.777-7", <SheetFolio key="folio" />, "18-12-2026", "497.540", "94.533", "592.073"],
];

const DOUBTS = [
  ["¿Se equivoca?", "A veces, sobre todo con fotos movidas. Por eso marca lo dudoso y espera a que una persona lo apruebe."],
  ["¿Quién ve mis documentos?", "Solo la gente que invites, y puedes limitar cada proyecto a quien trabaja en él."],
  ["¿Tengo que cambiar mi sistema contable?", "No. Los datos salen en una planilla."],
  ["¿Paga o firma por mí?", "No. Eso lo sigues decidiendo tú."],
];

export default function HomePage() {
  return (
    <FolioProvider>
      <div className="landing">
        <div className="copy-pink">
          <header className="landing-top">
            <Brand href="/" />
            <nav aria-label="Cuenta">
              <Link href="/login">Iniciar sesión</Link>
              <Link href="/register" className="btn">
                Crear cuenta
              </Link>
            </nav>
          </header>

          <main className="sheet" id="contenido">
            <h1>Deja de digitar facturas.</h1>
            <InvoiceDemo>
              <p className="lead">Sube el PDF o una foto. DocuMind copia los datos y te pregunta lo dudoso.</p>
              <p className="landing-cta">
                <Link href="/register" className="btn btn-lg">
                  Crear cuenta
                </Link>
              </p>
            </InvoiceDemo>
          </main>
        </div>

        <section className="copy-sky" aria-labelledby="preguntar">
          <div className="sheet ask-contract">
            <div>
              <h2 id="preguntar">Pregúntale a un contrato</h2>
              <dl className="talk">
                <dt>¿Con cuánto tiempo aviso si no quiero renovar?</dt>
                <dd>
                  Con 60 días, por carta certificada.
                  <cite>arriendo-local.pdf, página 4</cite>
                </dd>
              </dl>
            </div>
            {/* Only the clause that answers can be read. The rest of the page is drawn as lines. */}
            <figure className="contract">
              <span className="written" aria-hidden="true" />
              <p>
                <b>OCTAVO.</b> El contrato se renovará por períodos iguales,{" "}
                <mark>salvo aviso por carta certificada con a lo menos sesenta días de anticipación</mark>.
              </p>
              <span className="written long" aria-hidden="true" />
              <figcaption>
                <span>Contrato inventado</span>
                <span>4</span>
              </figcaption>
            </figure>
          </div>
        </section>

        <section className="copy-white" aria-labelledby="planilla">
          <div className="sheet journey">
            <h2 id="planilla">Y te llevas todo a Excel</h2>
            <figure className="grid-sheet" tabIndex={0} aria-label="Planilla de ejemplo, con datos inventados">
              <table>
                <thead>
                  <tr>
                    <th>RUT emisor</th>
                    <th>Folio</th>
                    <th>Fecha</th>
                    <th>Neto</th>
                    <th>IVA</th>
                    <th>Total</th>
                  </tr>
                </thead>
                <tbody>
                  {SHEET_ROWS.map((row, i) => (
                    <tr key={i} className={i === SHEET_ROWS.length - 1 ? "latest" : undefined}>
                      {row.map((cell, column) => (
                        <td key={column}>{cell}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
              <figcaption>Datos inventados</figcaption>
            </figure>
          </div>
        </section>

        <section className="copy-yellow" aria-labelledby="oficios">
          <div className="sheet">
            <h2 id="oficios">Una copia para cada oficina</h2>
            <div className="offices">
              <div>
                <h3>Contabilidad</h3>
                <p>El libro de compras del mes.</p>
              </div>
              <div>
                <h3>Finanzas</h3>
                <p>Qué vence y cuándo.</p>
              </div>
              <div>
                <h3>Estudio jurídico</h3>
                <p>Dos versiones de un contrato, lado a lado.</p>
              </div>
            </div>
          </div>
        </section>

        <section className="copy-white" aria-labelledby="dudas">
          <div className="sheet doubts">
            <h2 id="dudas">¿Dudas?</h2>
            <div>
              {DOUBTS.map(([question, answer]) => (
                <details key={question}>
                  <summary>{question}</summary>
                  <p>{answer}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        <footer className="copy-pink landing-end">
          <div className="sheet">
            <h2>Pruébalo con tu próxima factura.</h2>
            <p className="landing-cta">
              <Link href="/register" className="btn btn-lg">
                Crear cuenta
              </Link>
              <Link href="/login">Iniciar sesión</Link>
              <Link href="/privacy">Privacidad</Link>
            </p>
          </div>
        </footer>
      </div>
    </FolioProvider>
  );
}
