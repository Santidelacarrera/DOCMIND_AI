import Link from "next/link";
import { citationHref } from "../../lib/multidoc";
import { count } from "../../lib/fieldLabels";

/** Where an answer came from: /ask, /assistant and /conversations send these with slightly different names. */
export type Source = {
  document_id: string;
  document?: string;
  filename?: string;
  page?: number;
  page_number?: number;
  page_basis?: string;
  excerpt?: string;
  snippet?: string;
  document_version?: number;
  document_url?: string;
};

const SHOWN = 3;

/** "arriendo-local.pdf, página 4", as a link to that page. */
export function SourceLink({ source }: { source: Source }) {
  const page = source.page ?? source.page_number ?? 1;
  return (
    <Link
      href={source.document_url || citationHref({ document_id: source.document_id, page })}
      className="assistant-source-link"
    >
      {source.document || source.filename || "Documento"}, <span className="assistant-page">página {page}</span>
      {source.page_basis === "estimated" && " (aproximada)"}
    </Link>
  );
}

/** A slip of the document: the words it quotes and the page they are on. */
export function SourceSlip({ source, number }: { source: Source; number?: number }) {
  const excerpt = source.excerpt || source.snippet || "";
  return (
    <div className="assistant-slip">
      {excerpt && <blockquote>{excerpt}</blockquote>}
      <p>
        {number !== undefined && <span className="tabular">[{number}]</span>} <SourceLink source={source} />
        {source.document_version ? <span className="quiet"> versión {source.document_version}</span> : null}
      </p>
    </div>
  );
}

/** The slips behind one answer, numbered like the [1] marks in its text. */
export default function Sources({ sources }: { sources: Source[] }) {
  if (sources.length === 0) return null;
  const list = (from: number, to?: number) => (
    <ol className="assistant-sources" aria-label={from === 0 ? "De dónde salió" : "Más citas"}>
      {sources.slice(from, to).map((source, i) => (
        <li key={`${source.document_id}-${from + i}`}>
          <SourceSlip source={source} number={from + i + 1} />
        </li>
      ))}
    </ol>
  );
  const rest = sources.length - SHOWN;
  return (
    <div className="assistant-evidence">
      {list(0, SHOWN)}
      {rest > 0 && (
        <details>
          <summary>Ver {count(rest, "cita más", "citas más")}</summary>
          {list(SHOWN)}
        </details>
      )}
    </div>
  );
}
