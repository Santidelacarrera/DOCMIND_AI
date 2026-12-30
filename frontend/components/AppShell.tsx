"use client";

import type { ReactNode } from "react";
import type { OrgSummary } from "../lib/workspace";
import CommandPalette from "./CommandPalette";
import Nav from "./Nav";
import SupportContact from "./SupportContact";

export default function AppShell({
  current,
  orgs,
  orgId,
  onSelectOrg,
  userEmail,
  children,
}: {
  current?: string;
  orgs?: OrgSummary[];
  orgId?: string;
  onSelectOrg?: (id: string) => void;
  userEmail?: string;
  children: ReactNode;
}) {
  return (
    <div className="app-layout">
      <Nav
        current={current}
        orgs={orgs}
        orgId={orgId}
        onSelectOrg={onSelectOrg}
        userEmail={userEmail}
      />
      <CommandPalette orgId={orgId} />
      <main className="app-main">
        {children}
        <SupportContact />
      </main>
    </div>
  );
}
