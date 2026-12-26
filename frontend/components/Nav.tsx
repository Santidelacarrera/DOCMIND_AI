"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { api } from "../lib/api";
import { setStoredOrgId, type OrgSummary } from "../lib/workspace";
import {
  IconAssistant,
  IconAudit,
  IconBilling,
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
    { href: "/reports", key: "reports", label: "Informes", icon: IconDocuments },
    { href: "/timeline", key: "timeline", label: "Línea de tiempo", icon: IconTimeline },
    { href: "/risks", key: "risks", label: "Riesgos contractuales", icon: IconAudit },
  ];

  const orgLinks = [
    { href: "/projects", key: "projects", label: "Proyectos", icon: IconFolder },
    { href: "/schemas", key: "schemas", label: "Esquemas JSON", icon: IconSchema },
    { href: "/classification", key: "classification", label: "Clasificación", icon: IconReview },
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
