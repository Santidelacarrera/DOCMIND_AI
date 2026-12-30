import Link from "next/link";
import type { ReactNode } from "react";

export function Badge({
  tone = "neutral",
  children,
}: {
  tone?: "neutral" | "ok" | "warn" | "danger" | "accent";
  children: ReactNode;
}) {
  const cls = tone === "neutral" ? "badge" : `badge ${tone}`;
  return <span className={cls}>{children}</span>;
}

export function PageHeader({
  title,
  description,
  back,
  actions,
}: {
  /** Not shown any more. Kept so the pages that still send it compile; each one drops it when it is redone. */
  eyebrow?: string;
  title: string;
  description?: string;
  /** Where this page hangs from: a link above the title. */
  back?: { href: string; label: string };
  actions?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        {back && (
          <Link href={back.href} className="back-link">
            {back.label}
          </Link>
        )}
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="toolbar">{actions}</div>}
    </header>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <h3>{title}</h3>
      <p>{description}</p>
      {action}
    </div>
  );
}

export function AlertBanner({
  tone = "neutral",
  children,
  role = "status",
}: {
  tone?: "neutral" | "ok" | "warn" | "danger";
  children: ReactNode;
  role?: "status" | "alert";
}) {
  const cls = tone === "neutral" ? "alert" : `alert ${tone}`;
  return (
    <div className={cls} role={role}>
      <span>{children}</span>
    </div>
  );
}
