"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ALERTS_CHANGED_EVENT, notificationsPath, unreadLabel } from "../lib/alerts";
import { api } from "../lib/api";
import { setStoredOrgId, type OrgSummary } from "../lib/workspace";
import {
  IconAssistant,
  IconAudit,
  IconBell,
  IconBilling,
  IconCalendar,
  IconCompare,
  IconDashboard,
  IconDocuments,
  IconFinance,
  IconFolder,
  IconLogout,
  IconMenu,
  IconReview,
  IconSchema,
  IconSettings,
  IconTimeline,
  IconUsers,
  IconWebhook,
} from "./Icons";

type NavProps = {
  current?: string;
  orgs?: OrgSummary[];
  orgId?: string;
  onSelectOrg?: (id: string) => void;
  userEmail?: string;
};

export default function Nav({ current, orgs = [], orgId = "", onSelectOrg, userEmail }: NavProps) {
  const router = useRouter();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [unread, setUnread] = useState(0);

  // Contador de alertas sin leer (M12): el endpoint real, al cambiar de organización, cada minuto y
  // cuando la página de alertas avisa que marcó algo como leído.
  useEffect(() => {
    if (!orgId) return;
    let cancelled = false;
    const refresh = async () => {
      try {
        const res = await api(notificationsPath(orgId, { unread: true, limit: 1 }));
        if (!res.ok) return;
        const body = (await res.json()) as { unread_count?: number };
        if (!cancelled) setUnread(body.unread_count ?? 0);
      } catch {
        // sin red: se deja el último valor
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 60_000);
    window.addEventListener(ALERTS_CHANGED_EVENT, refresh);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener(ALERTS_CHANGED_EVENT, refresh);
    };
  }, [orgId]);
  const unreadText = orgId ? unreadLabel(unread) : "";

  async function logout() {
    setStoredOrgId("");
    await api("/api/v1/auth/logout", { method: "POST" });
    router.replace("/login");
  }

  const primaryLinks = [
    { href: "/dashboard", key: "dashboard", label: "Panel", icon: IconDashboard },
    { href: "/assistant", key: "assistant", label: "Asistente IA", icon: IconAssistant },
    { href: "/documents", key: "documents", label: "Documentos", icon: IconDocuments },
    { href: "/review", key: "review", label: "Revisión humana", icon: IconReview },
    { href: "/intelligence", key: "intelligence", label: "Comparación", icon: IconCompare },
    { href: "/finance", key: "finance", label: "Panel financiero", icon: IconFinance },
    { href: "/tax", key: "tax", label: "Tributario", icon: IconBilling },
    { href: "/alerts", key: "alerts", label: "Alertas", icon: IconBell },
    { href: "/approvals", key: "approvals", label: "Aprobaciones", icon: IconReview },
    { href: "/legal", key: "legal", label: "Jurídico Chile", icon: IconFolder },
    { href: "/reports", key: "reports", label: "Informes", icon: IconDocuments },
    { href: "/timeline", key: "timeline", label: "Línea de tiempo", icon: IconTimeline },
    { href: "/calendar", key: "calendar", label: "Calendario", icon: IconCalendar },
    { href: "/risks", key: "risks", label: "Riesgos contractuales", icon: IconAudit },
  ];

  const orgLinks = [
    { href: "/projects", key: "projects", label: "Proyectos", icon: IconFolder },
    { href: "/schemas", key: "schemas", label: "Esquemas JSON", icon: IconSchema },
    { href: "/classification", key: "classification", label: "Clasificación", icon: IconReview },
    { href: "/automations", key: "automations", label: "Automatizaciones", icon: IconWebhook },
    { href: "/members", key: "members", label: "Miembros", icon: IconUsers },
    { href: "/audit", key: "audit", label: "Auditoría", icon: IconAudit },
  ];

  const adminLinks = [
    { href: "/billing", key: "billing", label: "Facturación y API", icon: IconBilling },
    { href: "/webhooks", key: "webhooks", label: "Webhooks", icon: IconWebhook },
    { href: "/privacy", key: "privacy", label: "Privacidad", icon: IconAudit },
    { href: "/settings", key: "settings", label: "Configuración", icon: IconSettings },
  ];

  return (
    <>
      <div className="mobile-bar">
        <Link href="/dashboard" className="brand-mark">
          <span className="brand-seal">D</span>
          <span>DocMind AI</span>
        </Link>
        <div className="toolbar">
          <button
            type="button"
            className="btn-secondary btn-sm"
            aria-expanded={mobileOpen}
            onClick={() => setMobileOpen((v) => !v)}
          >
            <IconMenu size={15} />
            Menú
          </button>
          <button type="button" className="btn-secondary btn-sm" onClick={() => void logout()}>
            Cerrar sesión
          </button>
        </div>
      </div>

      <nav className="mobile-nav-links" aria-label="Navegación principal">
        {(mobileOpen ? [...primaryLinks, ...orgLinks, ...adminLinks] : primaryLinks).map((item) => (
          <Link
            key={item.key}
            href={item.href}
            className="nav-link"
            aria-current={current === item.key ? "page" : undefined}
          >
            {item.label}
            {item.key === "alerts" && unreadText ? ` (${unreadText})` : ""}
          </Link>
        ))}
      </nav>

      <aside className="sidebar" aria-label="Barra lateral">
        <div className="brand-row">
          <Link href="/dashboard" className="brand-mark">
            <span className="brand-seal">D</span>
            <span>DocMind AI</span>
          </Link>
          <span className="badge">1.0</span>
        </div>

        <button
          type="button"
          className="cmd-trigger"
          aria-label="Abrir búsqueda rápida"
          onClick={() => window.dispatchEvent(new Event("docmind:open-palette"))}
        >
          <span>Buscar…</span>
          <kbd>Ctrl+K</kbd>
        </button>

        {orgs.length > 0 && (
          <div className="org-switcher">
            <label>
              Organización activa
              <select
                aria-label="Organización activa"
                value={orgId}
                onChange={(e) => onSelectOrg?.(e.target.value)}
              >
                {orgs.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
        )}

        <nav aria-label="Principal">
          <div className="nav-group">
            <span className="nav-group-label">Operación</span>
            {primaryLinks.map((item) => {
              const Icon = item.icon;
              const badge = item.key === "alerts" ? unreadText : "";
              return (
                <Link
                  key={item.key}
                  href={item.href}
                  className="nav-link"
                  aria-current={current === item.key ? "page" : undefined}
                >
                  <Icon size={15} />
                  <span>{item.label}</span>
                  {badge && (
                    <span className="badge warn" aria-label={`${badge} alertas sin leer`}>
                      {badge}
                    </span>
                  )}
                </Link>
              );
            })}
          </div>

          <div className="nav-group">
            <span className="nav-group-label">Organización</span>
            {orgLinks.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.key}
                  href={item.href}
                  className="nav-link"
                  aria-current={current === item.key ? "page" : undefined}
                >
                  <Icon size={15} />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </div>

          <div className="nav-group">
            <span className="nav-group-label">Administración</span>
            {adminLinks.map((item) => {
              const Icon = item.icon;
              return (
                <Link
                  key={item.key}
                  href={item.href}
                  className="nav-link"
                  aria-current={current === item.key ? "page" : undefined}
                >
                  <Icon size={15} />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </div>
        </nav>

        <div className="sidebar-footer">
          {userEmail && <div className="user-pill" title={userEmail}>{userEmail}</div>}
          <button type="button" className="btn-secondary" onClick={() => void logout()}>
            <IconLogout size={15} />
            <span>Cerrar sesión</span>
          </button>
        </div>
      </aside>
    </>
  );
}
