import Link from "next/link";
import { useEffect, useRef, useState } from "react";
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

/** "arriendo-local.pdf, página 4", as a link to that page. `short` where the document is already on top. */
export function SourceLink({ source, short = false }: { source: Source; short?: boolean }) {
  const page = source.page ?? source.page_number ?? 1;
  return (
    <Link
      href={source.document_url || citationHref({ document_id: source.document_id, page })}
      className="assistant-source-link"
    >
      <span className={short ? "sr-only" : undefined}>{source.document || source.filename || "Documento"}, </span>
      <span className="assistant-page">página {page}</span>
      {source.page_basis === "estimated" && " (aproximada)"}
    </Link>
  );
}

/**
 * Where it says so, and the words it quotes: two lines, and the rest when someone asks for it. `whole` is
 * for the places where the quote is what people came to read; `short`, for a link under its document's name.
 */
export function SourceSlip({
  source,
  number,
  whole = false,
  short = false,
}: {
  source: Source;
  number?: number;
  whole?: boolean;
  short?: boolean;
}) {
  const excerpt = source.excerpt || source.snippet || "";
  const quote = useRef<HTMLQuoteElement>(null);
  const [open, setOpen] = useState(whole);
  const [cut, setCut] = useState(false);

  useEffect(() => {
    const box = quote.current;
    if (!box || open) return;
    // Two lines hold more or fewer words depending on the width: ask the browser if something was left out.
    const watcher = new ResizeObserver(() => setCut(box.scrollHeight > box.clientHeight + 1));
    watcher.observe(box);
    return () => watcher.disconnect();
  }, [open]);

  return (
    <div className="assistant-slip">
      <p>
        {number !== undefined && <span className="tabular">[{number}]</span>} <SourceLink source={source} short={short} />
        {source.document_version ? (
          // The first version is the normal case: said, not shown.
          <span className={source.document_version > 1 ? "quiet" : "sr-only"}> versión {source.document_version}</span>
        ) : null}
      </p>
      {excerpt && (
        <blockquote ref={quote} className={open ? undefined : "short"}>
          {excerpt}
        </blockquote>
      )}
      {cut && !whole && (
        <button type="button" className="btn-ghost btn-sm" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Ver menos" : "Ver más"}
          <span className="sr-only"> de {source.document || source.filename || "la cita"}</span>
        </button>
      )}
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
          <summary>{count(rest, "cita más", "citas más")}</summary>
          {list(SHOWN)}
        </details>
      )}
    </div>
  );
}
