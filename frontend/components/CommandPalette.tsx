"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";

type PaletteItem = {
  id: string;
  title: string;
  subtitle: string;
  href: string;
  kind: "Vista" | "Documento" | "Proyecto";
};

const WORKSPACE_ROUTES: PaletteItem[] = [
  { id: "r-dashboard", title: "Panel principal", subtitle: "Métricas y actividad reciente", href: "/dashboard", kind: "Vista" },
  { id: "r-assistant", title: "DocMind Assistant", subtitle: "Asistente multimodal verificable", href: "/assistant", kind: "Vista" },
  { id: "r-documents", title: "Documentos", subtitle: "Biblioteca documental y carga", href: "/documents", kind: "Vista" },
  { id: "r-review", title: "Revisión humana", subtitle: "Bandeja de validación de campos", href: "/review", kind: "Vista" },
  { id: "r-intelligence", title: "Inteligencia documental", subtitle: "Comparación, contradicciones y resúmenes", href: "/intelligence", kind: "Vista" },
  { id: "r-ask", title: "Consulta rápida (/ask)", subtitle: "Preguntas con citas literales", href: "/ask", kind: "Vista" },
  { id: "r-conversations", title: "Conversaciones", subtitle: "Historial cifrado por organización", href: "/conversations", kind: "Vista" },
  { id: "r-projects", title: "Proyectos y expedientes", subtitle: "Carpetas aisladas por permisos", href: "/projects", kind: "Vista" },
  { id: "r-schemas", title: "Esquemas JSON", subtitle: "Campos personalizados y DTE Chile", href: "/schemas", kind: "Vista" },
  { id: "r-members", title: "Miembros y roles", subtitle: "Accesos e invitaciones", href: "/members", kind: "Vista" },
  { id: "r-webhooks", title: "Webhooks y API keys", subtitle: "Integraciones firmadas HMAC", href: "/webhooks", kind: "Vista" },
  { id: "r-billing", title: "Facturación y planes", subtitle: "Cuotas, consumo IA y pasarelas", href: "/billing", kind: "Vista" },
  { id: "r-audit", title: "Registro de auditoría", subtitle: "Trazabilidad de acciones", href: "/audit", kind: "Vista" },
  { id: "r-settings", title: "Configuración y MFA", subtitle: "Seguridad, contraseña y sesiones", href: "/settings", kind: "Vista" },
  { id: "r-privacy", title: "Privacidad (Ley 21.719)", subtitle: "Derechos ARCOP y exportación personal", href: "/privacy", kind: "Vista" },
  { id: "r-onboarding", title: "Guía de inicio rápido", subtitle: "Configuración inicial de espacio", href: "/onboarding", kind: "Vista" },
];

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
              subtitle: d.category ? `Documento · ${d.category}` : "Documento",
              href: `/documents/${d.id}`,
              kind: "Documento",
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
                subtitle: "Proyecto / expediente",
                href: `/documents?project_id=${p.id}`,
                kind: "Proyecto",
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
    const q = query.trim().toLowerCase();
    const filteredRoutes = q
      ? WORKSPACE_ROUTES.filter(
          (r) =>
            r.title.toLowerCase().includes(q) ||
            r.subtitle.toLowerCase().includes(q) ||
            r.href.toLowerCase().includes(q),
        )
      : WORKSPACE_ROUTES.slice(0, 8);
    return [...remoteItems, ...filteredRoutes];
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
        aria-label="Paleta de comandos"
      >
        <div className="cmd-search-row">
          <input
            ref={inputRef}
            type="search"
            aria-label="Buscar vista, documento o proyecto"
            placeholder="Ir a vista, documento o proyecto…"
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
            Esc
          </button>
        </div>

        <div className="cmd-list" role="listbox" aria-label="Resultados rápidos">
          {items.length === 0 ? (
            <div className="cmd-empty">Sin coincidencias en este espacio.</div>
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
                <div>
                  <div className="cmd-item-title">{item.title}</div>
                  <div className="cmd-item-sub">{item.subtitle}</div>
                </div>
                <span className="badge">{item.kind}</span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
