import Link from "next/link";
import { IconAssistant, IconAudit, IconDocuments, IconReview } from "../components/Icons";

export default function HomePage() {
  return (
    <div>
      <header className="public-header">
        <div className="public-nav">
          <Link href="/" className="brand-mark">
            <span className="brand-seal">D</span>
            <span>DocMind AI</span>
          </Link>
          <div className="toolbar">
            <Link href="/login" className="btn btn-secondary">
              Iniciar sesión
            </Link>
            <Link href="/register" className="btn">
              Crear cuenta
            </Link>
          </div>
        </div>
      </header>

      <main className="public-main stack">
        <section className="hero-block">
          <p className="eyebrow">Inteligencia documental empresarial</p>
          <h1>Control, extracción y análisis documental con evidencia verificable.</h1>
          <p>
            Centraliza facturas electrónicas DTE, contratos, pólizas y expedientes de tu organización.
            Consulta tus documentos con trazabilidad por página, detección de contradicciones y aislamiento multiempresa.
          </p>
          <div className="toolbar" style={{ marginTop: 22 }}>
            <Link href="/register" className="btn">
              Comenzar espacio de trabajo
            </Link>
            <Link href="/login" className="btn btn-secondary">
              Ingresar a mi organización
            </Link>
          </div>
        </section>

        <section className="grid-2">
          <article className="card stack">
            <div className="toolbar">
              <IconDocuments size={18} />
              <h2>Ingesta multi-formato y OCR</h2>
            </div>
            <p>
              Procesamiento en segundo plano para PDF digitales o escaneados, Word, Excel, PowerPoint e imágenes.
              Extracción de RUT, folios, fechas, importes en CLP y esquemas JSON versionados.
            </p>
          </article>

          <article className="card stack">
            <div className="toolbar">
              <IconAssistant size={18} />
              <h2>Asistente con citas verificables</h2>
            </div>
            <p>
              Recuperación híbrida vectorial y léxica acotada por permisos. Cada afirmación incluye documento,
              página y fragmento real, y se abstiene si no existe respaldo suficiente.
            </p>
          </article>

          <article className="card stack">
            <div className="toolbar">
              <IconReview size={18} />
              <h2>Revisión humana y trazabilidad</h2>
            </div>
            <p>
              Los campos ambiguos pasan a bandeja de revisión con vista paralela al documento original.
              Toda corrección preserva el valor extraído y deja registro de auditoría.
            </p>
          </article>

          <article className="card stack">
            <div className="toolbar">
              <IconAudit size={18} />
              <h2>Arquitectura multiempresa Zero Trust</h2>
            </div>
            <p>
              Aislamiento lógico con Row-Level Security en PostgreSQL, control de acceso por rol y proyecto,
              autenticación MFA TOTP y preparación normativa conforme a la Ley N° 19.628 y Ley N° 21.719 / 21.855.
            </p>
          </article>
        </section>

        <section className="panel stack">
          <div className="section-head">
            <h2>Diseñado para estudios jurídicos, contables y áreas de finanzas en Chile</h2>
            <Link href="/register" className="btn btn-secondary btn-sm">
              Solicitar acceso Sandbox
            </Link>
          </div>
          <p>
            Incluye entornos aislados por organización, exportación estructurada a JSON, CSV y XLSX,
            control de consumo mensual y webhooks firmados con HMAC para integrar flujos internos.
          </p>
        </section>
      </main>
    </div>
  );
}
