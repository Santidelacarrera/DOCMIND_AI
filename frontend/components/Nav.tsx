"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ALERTS_CHANGED_EVENT, notificationsPath, unreadLabel } from "../lib/alerts";
import { api } from "../lib/api";
import { setStoredOrgId, type OrgSummary } from "../lib/workspace";
import { PHONE_TABS, PLACE_GROUPS, type Place } from "../lib/navigation";
import Brand from "./Brand";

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

  const link = (place: Place) => {
    const badge = place.key === "alerts" ? unreadText : "";
    return (
      <Link
        key={place.key}
        href={place.href}
        className="nav-link"
        aria-current={current === place.key ? "page" : undefined}
      >
        {place.label}
        {badge && (
          <span className="badge warn" aria-label={`${badge} alertas sin leer`}>
            {badge}
          </span>
        )}
      </Link>
    );
  };

  const groups = (fold: boolean) =>
    PLACE_GROUPS.map((group) =>
      fold && group.folded ? (
        <details className="nav-group" key={group.name} open={group.places.some((p) => p.key === current)}>
          <summary>{group.name}</summary>
          {group.places.map(link)}
        </details>
      ) : (
        <div className="nav-group" key={group.name} role="group" aria-label={group.name}>
          {group.places.map(link)}
        </div>
      ),
    );

  const orgSwitcher = orgs.length > 0 && (
    <div className="org-switcher">
      <select aria-label="Organización activa" value={orgId} onChange={(e) => onSelectOrg?.(e.target.value)}>
        {orgs.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
          </option>
        ))}
      </select>
    </div>
  );

  return (
    <>
      <div className="mobile-bar">
        <Brand href="/dashboard" />
        <button type="button" className="btn-ghost" onClick={() => void logout()}>
          Cerrar sesión
        </button>
      </div>

      <nav className="mobile-tabs" aria-label="Navegación principal">
        {PHONE_TABS.map((place) => (
          <Link key={place.key} href={place.href} aria-current={current === place.key ? "page" : undefined}>
            {place.label}
          </Link>
        ))}
        <button
          type="button"
          aria-expanded={mobileOpen}
          aria-controls="mobile-places"
          onClick={() => setMobileOpen((v) => !v)}
        >
          {mobileOpen ? "Cerrar" : unreadText ? `Más (${unreadText})` : "Más"}
        </button>
      </nav>
      {mobileOpen && (
        <div className="mobile-sheet stack" id="mobile-places">
          {orgSwitcher}
          <nav aria-label="Todas las secciones">{groups(false)}</nav>
        </div>
      )}

      <aside className="sidebar" aria-label="Barra lateral">
        <div>
          <Brand href="/dashboard" />
        </div>
        {orgSwitcher}
        <button
          type="button"
          className="cmd-trigger"
          aria-label="Abrir búsqueda rápida"
          onClick={() => window.dispatchEvent(new Event("docmind:open-palette"))}
        >
          <span>Buscar</span>
          <kbd>Ctrl K</kbd>
        </button>

        <nav aria-label="Principal">{groups(true)}</nav>

        <div className="sidebar-footer">
          {userEmail && (
            <div className="user-pill" title={userEmail}>
              {userEmail}
            </div>
          )}
          <button type="button" className="btn-ghost btn-sm" onClick={() => void logout()}>
            Cerrar sesión
          </button>
        </div>
      </aside>
    </>
  );
}
