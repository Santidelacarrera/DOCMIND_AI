"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import { translateCategory } from "../lib/format";
import { findPlaces } from "../lib/navigation";

type PaletteItem = {
  id: string;
  title: string;
  subtitle: string;
  href: string;
};

export default function CommandPalette({ orgId }: { orgId?: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [remoteItems, setRemoteItems] = useState<PaletteItem[]>([]);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setActiveIndex(0);
        setOpen((prev) => !prev);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    }
    function onOpenEvent() {
      setActiveIndex(0);
      setOpen(true);
    }
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("docmind:open-palette", onOpenEvent);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("docmind:open-palette", onOpenEvent);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    const id = window.setTimeout(() => inputRef.current?.focus(), 10);
    return () => window.clearTimeout(id);
  }, [open]);

  useEffect(() => {
    if (!open || !orgId) {
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const q = query.trim();
        const docsUrl = q
          ? `/api/v1/documents?organization_id=${orgId}&q=${encodeURIComponent(q)}&limit=6`
          : `/api/v1/documents?organization_id=${orgId}&limit=5`;
        const [dRes, pRes] = await Promise.all([
          api(docsUrl),
          api(`/api/v1/projects?organization_id=${orgId}`),
        ]);
        if (cancelled) return;
        const collected: PaletteItem[] = [];
        if (dRes.ok) {
          const docs = (await dRes.json()) as { id: string; filename: string; category?: string | null }[];
          for (const d of docs.slice(0, 6)) {
            collected.push({
              id: `doc-${d.id}`,
              title: d.filename,
              subtitle: translateCategory(d.category),
              href: `/documents/${d.id}`,
            });
          }
        }
        if (pRes.ok) {
          const projects = (await pRes.json()) as { id: string; name: string }[];
          for (const p of projects) {
            if (!q || p.name.toLowerCase().includes(q.toLowerCase())) {
              collected.push({
                id: `proj-${p.id}`,
                title: p.name,
                subtitle: "Proyecto",
                href: `/documents?project_id=${p.id}`,
              });
            }
          }
        }
        setRemoteItems(collected.slice(0, 10));
      } catch {
        // Offline/transient failure keeps static route suggestions usable
      }
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [open, orgId, query]);

  const items = useMemo(() => {
    const places = findPlaces(query).map((p) => ({ id: `r-${p.key}`, title: p.label, subtitle: p.hint, href: p.href }));
    return [...remoteItems, ...places];
  }, [query, remoteItems]);

  function navigateTo(href: string) {
    setOpen(false);
    setQuery("");
    router.push(href);
  }

  if (!open) return null;

  return (
    <div
      className="cmd-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) setOpen(false);
      }}
    >
      <div
        className="cmd-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="Búsqueda rápida"
      >
        <div className="cmd-search-row">
          <input
            ref={inputRef}
            type="search"
            aria-label="Buscar vista, documento o proyecto"
            placeholder="Un documento, un proyecto o una sección"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActiveIndex(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActiveIndex((prev) => (items.length ? (prev + 1) % items.length : 0));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActiveIndex((prev) => (items.length ? (prev - 1 + items.length) % items.length : 0));
              } else if (e.key === "Enter" && items[activeIndex]) {
                e.preventDefault();
                navigateTo(items[activeIndex].href);
              }
            }}
          />
          <button type="button" className="btn-secondary btn-sm" onClick={() => setOpen(false)}>
            Cerrar
          </button>
        </div>

        <div className="cmd-list" role="listbox" aria-label="Resultados rápidos">
          {items.length === 0 ? (
            <div className="cmd-empty">No hay nada con ese nombre. Prueba con otra palabra.</div>
          ) : (
            items.map((item, idx) => (
              <button
                key={item.id}
                type="button"
                role="option"
                aria-selected={idx === activeIndex}
                className={idx === activeIndex ? "cmd-item active" : "cmd-item"}
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => navigateTo(item.href)}
              >
                <span className="cmd-item-title">{item.title}</span>
                <span className="cmd-item-sub">{item.subtitle}</span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
