import Link from "next/link";
import Brand from "../components/Brand";
import InvoiceDemo from "../components/landing/InvoiceDemo";
import "./landing.css";

// Made up: the RUTs are repeated digits. The last row is the invoice at the top of the page.
const SHEET_ROWS = [
  ["55.555.555-5", "20418", "02-12-2026", "84.034", "15.966", "100.000"],
  ["88.888.888-8", "731", "09-12-2026", "312.000", "59.280", "371.280"],
  ["66.666.666-6", "5207", "15-12-2026", "1.250.000", "237.500", "1.487.500"],
  ["77.777.777-7", "1846", "18-12-2026", "497.540", "94.533", "592.073"],
];

export default function HomePage() {
  return (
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
            <p className="lead">
              Sube el PDF, la foto o el XML del SII. DocuMind saca el RUT, el folio, las fechas y los montos, y te
              deja en amarillo lo que no pudo leer bien. Eso lo decides tú.
            </p>
            <p className="landing-cta">
              <Link href="/register" className="btn btn-lg">
                Crear cuenta
              </Link>
              <Link href="/login">Ya tengo cuenta</Link>
            </p>
          </InvoiceDemo>
        </main>
      </div>

      <section className="copy-sky" aria-labelledby="preguntar">
        <div className="sheet ask-contract">
          <div>
            <h2 id="preguntar">Pregúntale a un contrato y te muestra la página</h2>
            <p className="lead">
              Escribes la pregunta como se la harías a alguien de la oficina. La respuesta viene con el documento, la
              página y el párrafo, para que lo leas tú antes de confiar.
            </p>
            <dl className="talk">
              <div>
                <dt>¿Con cuánto tiempo aviso si no quiero renovar el arriendo?</dt>
                <dd>
                  Con 60 días de anticipación, por carta certificada.
                  <cite>arriendo-local.pdf, página 4</cite>
                </dd>
              </div>
              <div>
                <dt>¿Y quién paga las contribuciones?</dt>
                <dd>
                  No encuentro información suficiente en tus documentos.
                  <span>Cuando el papel no lo dice, DocuMind tampoco lo inventa.</span>
                </dd>
              </div>
            </dl>
          </div>
          <figure className="contract">
            <p>
              <b>SÉPTIMO.</b> El presente contrato regirá por un plazo de doce meses a contar del primero de marzo de
              dos mil veintiséis.
            </p>
            <p>
              <b>OCTAVO.</b> Al término del plazo, el contrato se renovará por períodos iguales y sucesivos,{" "}
              <mark>
                salvo que una de las partes comunique a la otra su voluntad de no renovar, por carta certificada
                enviada con a lo menos sesenta días de anticipación
              </mark>{" "}
              al vencimiento del período en curso.
            </p>
            <p>
              <b>NOVENO.</b> La arrendataria destinará el inmueble exclusivamente a local comercial y no podrá
              subarrendarlo, en todo o en parte, sin autorización escrita de la arrendadora.
            </p>
            <figcaption>
              <span>Contrato de ejemplo, inventado</span>
              <span>4</span>
            </figcaption>
          </figure>
        </div>
      </section>

      <section className="copy-white" aria-labelledby="recorrido">
        <div className="sheet journey">
          <h2 id="recorrido">Del correo a la planilla</h2>
          <ol className="route">
            <li>
              <h3>Subes</h3>
              <p>
                PDF, Word, Excel, PowerPoint, fotos, escaneos o el XML del SII, varios a la vez. Si un archivo ya
                estaba, te avisa y no lo carga de nuevo.
              </p>
            </li>
            <li>
              <h3>Revisas</h3>
              <p>
                Solo lo que quedó en amarillo, con la página al lado. Si corriges un dato, queda anotado qué decía
                antes, quién lo cambió y cuándo.
              </p>
            </li>
            <li>
              <h3>Te lo llevas</h3>
              <p>A Excel o CSV, una fila por documento, para cargarlo donde ya trabajas.</p>
            </li>
          </ol>
          <figure className="grid-sheet" tabIndex={0} aria-label="Planilla de ejemplo">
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
                  <tr key={row[1]} className={i === SHEET_ROWS.length - 1 ? "latest" : undefined}>
                    {row.map((cell) => (
                      <td key={cell}>{cell}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            <figcaption>Planilla de ejemplo, con datos inventados.</figcaption>
          </figure>
        </div>
      </section>

      <section className="copy-yellow" aria-labelledby="oficios">
        <div className="sheet">
          <h2 id="oficios">Una copia para cada oficina</h2>
          <div className="offices">
            <div>
              <h3>Contabilidad</h3>
              <p>
                Encuentra la factura que llegó dos veces por el folio y el RUT, revisa el dígito verificador y arma el
                libro de compras del período.
              </p>
            </div>
            <div>
              <h3>Finanzas</h3>
              <p>
                Mira en el calendario qué vence, busca por monto o por proveedor y deja cada factura esperando la
                aprobación de quien corresponda.
              </p>
            </div>
            <div>
              <h3>Estudio jurídico</h3>
              <p>
                Compara dos versiones de un contrato cláusula por cláusula, ordena un expediente por fecha y decide
                quién puede abrirlo.
              </p>
            </div>
          </div>
        </div>
      </section>

      <section className="copy-white" aria-labelledby="dudas">
        <div className="sheet doubts">
          <h2 id="dudas">Lo que nos preguntarías</h2>
          <dl>
            <div>
              <dt>¿Se equivoca?</dt>
              <dd>
                Sí, a veces, sobre todo con fotos movidas o con timbres encima. Por eso marca lo que no leyó bien, y la
                revisión queda abierta hasta que una persona la aprueba.
              </dd>
            </div>
            <div>
              <dt>¿Quién ve mis documentos?</dt>
              <dd>
                La gente que invites a tu organización. Puedes abrir cada proyecto solo a quien trabaja en él, y las
                demás empresas que usan DocuMind no ven nada tuyo.
              </dd>
            </div>
            <div>
              <dt>¿Tengo que cambiar mi sistema contable?</dt>
              <dd>No. DocuMind saca los datos del papel y te los entrega en una planilla.</dd>
            </div>
            <div>
              <dt>¿Paga o firma por mí?</dt>
              <dd>No. Lee, ordena y avisa. Las decisiones siguen siendo tuyas.</dd>
            </div>
          </dl>
        </div>
      </section>

      <footer className="copy-pink landing-end">
        <div className="sheet">
          <h2>Pruébalo con la próxima factura que te llegue.</h2>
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
  );
}
