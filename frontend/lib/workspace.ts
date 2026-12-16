"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "./api";

export type OrgSummary = { id: string; name: string; role: string };

const ORG_STORAGE_KEY = "docmind_active_org";

export function getStoredOrgId(): string {
  if (typeof window === "undefined") return "";
  try {
    return window.sessionStorage.getItem(ORG_STORAGE_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setStoredOrgId(orgId: string): void {
  if (typeof window === "undefined") return;
  try {
    if (orgId) window.sessionStorage.setItem(ORG_STORAGE_KEY, orgId);
    else window.sessionStorage.removeItem(ORG_STORAGE_KEY);
  } catch {
    // ignore storage restriction
  }
}

export function pickActiveOrg(orgs: OrgSummary[]): OrgSummary | null {
  if (!orgs.length) return null;
  const saved = getStoredOrgId();
  const matched = orgs.find((o) => o.id === saved);
  const chosen = matched ?? orgs[0];
  setStoredOrgId(chosen.id);
  return chosen;
}

export function useWorkspace() {
  const [orgs, setOrgs] = useState<OrgSummary[]>([]);
  const [orgId, setOrgId] = useState("");
  const [role, setRole] = useState("");
  const [ready, setReady] = useState(false);
  const [authenticated, setAuthenticated] = useState(true);

  const reload = useCallback(async () => {
    const res = await api("/api/v1/organizations");
    if (!res.ok) {
      setAuthenticated(false);
      setReady(true);
      return;
    }
    const list = (await res.json()) as OrgSummary[];
    setOrgs(list);
    const active = pickActiveOrg(list);
    if (active) {
      setOrgId(active.id);
      setRole(active.role);
    }
    setAuthenticated(true);
    setReady(true);
  }, []);

  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  function selectOrg(id: string) {
    setStoredOrgId(id);
    setOrgId(id);
    const found = orgs.find((o) => o.id === id);
    if (found) setRole(found.role);
  }

  return { orgs, orgId, role, ready, authenticated, selectOrg, reload };
}
