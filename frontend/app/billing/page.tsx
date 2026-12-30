"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import RowMenu from "../../components/RowMenu";
import { AlertBanner, Badge, PageHeader } from "../../components/ui";
import { api } from "../../lib/api";
import {
  type BillingOptions,
  CONTACT_TO_CONTRACT,
  billingErrorMessage,
  billingOptions,
  canCancel,
  checkoutRedirect,
  periodText,
  planFeatureMessage,
  planFeatures,
  providerLabel,
  selectedProvider,
} from "../../lib/billing";
import {
  USD_TO_CLP_REF,
  formatCLP,
  formatDateCL,
  formatNumberCL,
  formatUSD,
} from "../../lib/format";
import { count } from "../../lib/fieldLabels";
import { useWorkspace } from "../../lib/workspace";
import "./billing.css";

type PlanItem = {
  code: string;
  display_name: string;
  description: string;
  monthly_price_usd: number | null;
  annual_price_usd: number | null;
  max_users: number | null;
  max_documents: number | null;
  max_pages_per_month: number | null;
  feature_labels?: Record<string, string>;
};

type SubscriptionInfo = {
  plan: { code: string };
  configured_plan: string;
  status: string;
  billing_cycle: string;
  payment_provider: string;
  cancel_at_period_end: boolean;
  current_period_end: string;
};

type TxRow = {
  id: string;
  provider: string;
  plan_code: string;
  billing_cycle: string;
  amount_cents: number;
  currency: string;
  status: string;
  created_at: string;
};

type ApiKeyRow = {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  revoked_at: string | null;
  last_used_at: string | null;
};

const AVAILABLE_SCOPES = [
  "documents:read",
  "documents:write",
  "documents:delete",
  "schemas:read",
  "exports:read",
  "usage:read",
];

const SCOPE_LABELS: Record<string, string> = {
  "documents:read": "Leer documentos",
  "documents:write": "Subir y corregir documentos",
  "documents:delete": "Eliminar documentos",
  "schemas:read": "Ver los datos a extraer",
  "exports:read": "Descargar planillas",
  "usage:read": "Ver el consumo",
};

const STATUS_LABELS: Record<string, string> = {
  active: "Activo",
  trialing: "En prueba",
  past_due: "Pago atrasado",
  canceled: "Cancelado",
  pending: "Pendiente",
  succeeded: "Pagado",
  failed: "Rechazado",
  refunded: "Devuelto",
  disputed: "En disputa",
};

const statusLabel = (status: string) => STATUS_LABELS[status] ?? status;

export default function BillingPage() {
  const { orgs, orgId, ready, authenticated, selectOrg } = useWorkspace();
  const [userEmail, setUserEmail] = useState("");
  const [plansList, setPlansList] = useState<PlanItem[]>([]);
  const [featuresEnforced, setFeaturesEnforced] = useState(false);
  const [subscription, setSubscription] = useState<SubscriptionInfo | null>(null);
  const [transactions, setTransactions] = useState<TxRow[]>([]);
  // null hasta saber qué permite esta instalación: mientras tanto no se ofrece ni el sandbox ni el contacto.
  const [options, setOptions] = useState<BillingOptions | null>(null);
  const [apiKeys, setApiKeys] = useState<ApiKeyRow[]>([]);

  const [targetPlan, setTargetPlan] = useState("STARTER");
  const [billingCycle, setBillingCycle] = useState<"monthly" | "annual">("monthly");
  const [currency, setCurrency] = useState<"CLP" | "USD" | "UF">("CLP");
  const [chosenProvider, setProvider] = useState("sandbox");

  const [keyName, setKeyName] = useState("");
  const [selectedScopes, setSelectedScopes] = useState<string[]>(["documents:read", "exports:read"]);
  const [revealedSecret, setRevealedSecret] = useState<string | null>(null);

  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api("/api/v1/auth/me").then(async (res) => {
      if (res.ok) {
        const me = (await res.json()) as { email?: string };
        if (me.email) setUserEmail(me.email);
      }
    });
  }, []);

  const load = useCallback(async () => {
    if (!orgId) return;
    const [pRes, subRes, txRes, provRes, keyRes] = await Promise.all([
      api(`/api/v1/billing/plans?organization_id=${orgId}`),
      api(`/api/v1/billing/subscription?organization_id=${orgId}`),
      api(`/api/v1/billing/transactions?organization_id=${orgId}`),
      api(`/api/v1/billing/providers?organization_id=${orgId}`),
      api(`/api/v1/api-keys?organization_id=${orgId}`),
    ]);
    if (pRes.ok) {
      const data = (await pRes.json()) as { plans?: PlanItem[]; features_enforced?: boolean };
      setPlansList(data.plans ?? []);
      setFeaturesEnforced(data.features_enforced === true);
    }
    if (subRes.ok) setSubscription((await subRes.json()) as SubscriptionInfo);
    if (txRes.ok) {
      const data = (await txRes.json()) as { transactions?: TxRow[] };
      setTransactions(data.transactions ?? []);
    }
    setOptions(billingOptions(provRes.ok ? await provRes.json() : null));
    if (keyRes.ok) setApiKeys((await keyRes.json()) as ApiKeyRow[]);
  }, [orgId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const planName = (code: string) => plansList.find((p) => p.code === code)?.display_name ?? code;
  const provider = options ? selectedProvider(options, chosenProvider) : "";
  const features = planFeatures(plansList, featuresEnforced);

  async function startCheckout(e: FormEvent) {
    e.preventDefault();
    if (!orgId) return;
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/billing/checkout?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({
        target_plan: targetPlan,
        billing_cycle: billingCycle,
        provider,
        currency,
      }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(
        billingErrorMessage(
          body.detail,
          options?.selfService
            ? "No se pudo hacer el pago de prueba."
            : "No se pudo iniciar el pago. Vuelve a intentarlo.",
        ),
      );
      return;
    }
    const data = (await res.json()) as {
      status?: string;
      external_tx_id?: string;
      checkout_url?: string;
      live_charges_enabled?: boolean;
    };
    if (!options?.selfService || data.live_charges_enabled) {
      const url = checkoutRedirect(data.checkout_url);
      if (url) window.location.assign(url);
      else setError("La pasarela no entregó una dirección de pago válida. Vuelve a intentarlo.");
      return;
    }
    setNotice(
      `Pago de prueba creado, no se cobró nada. Estado: ${statusLabel(data.status ?? "pending").toLowerCase()}.`,
    );
    await load();
  }

  async function applyPlanSandbox(planCode: string) {
    if (!orgId) return;
    setError(null);
    const res = await api(`/api/v1/billing/subscription?organization_id=${orgId}`, {
      method: "PATCH",
      body: JSON.stringify({ plan: planCode, billing_cycle: billingCycle }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(billingErrorMessage(body.detail, "No se pudo cambiar el plan de prueba."));
      return;
    }
    setNotice(`Plan de prueba: ${planName(planCode)}.`);
    await load();
  }

  async function cancelAtPeriodEnd() {
    if (!orgId) return;
    if (!window.confirm("¿Cancelar el plan? Sigue activo hasta el último día pagado y después quedan los límites de Free.")) {
      return;
    }
    setError(null);
    setNotice(null);
    const res = await api(`/api/v1/billing/subscription/cancel?organization_id=${orgId}`, {
      method: "POST",
      body: JSON.stringify({ immediate: false }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(billingErrorMessage(body.detail, "No se pudo cancelar el plan. Vuelve a intentarlo."));
      return;
    }
    setNotice("Plan cancelado. Lo sigues usando hasta el último día pagado.");
    await load();
  }

  async function createApiKey(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !keyName.trim() || selectedScopes.length === 0) return;
    setError(null);
    setRevealedSecret(null);
    const res = await api(
      `/api/v1/api-keys?organization_id=${orgId}&name=${encodeURIComponent(keyName.trim())}`,
      {
        method: "POST",
        body: JSON.stringify(selectedScopes),
      },
    );
    if (!res.ok) {
      const body = (await res.json().catch(() => ({}))) as { detail?: string };
      setError(planFeatureMessage(body.detail, "las claves de API") ?? (body.detail || "No se pudo crear la clave."));
      return;
    }
    const created = (await res.json()) as { key?: string };
    setRevealedSecret(created.key ?? null);
    setKeyName("");
    setNotice("Clave creada.");
    await load();
  }

  async function revokeKey(id: string) {
    if (!orgId) return;
    const res = await api(`/api/v1/api-keys/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (res.ok) {
      setNotice("Clave anulada.");
      await load();
    }
  }

  if (ready && !authenticated) {
    return (
      <div className="auth-shell">
        <div className="auth-card">
          <h1>Sesión requerida</h1>
          <Link href="/login" className="btn">
            Iniciar sesión
          </Link>
        </div>
      </div>
    );
  }

  return (
    <AppShell current="billing" orgs={orgs} orgId={orgId} onSelectOrg={selectOrg} userEmail={userEmail}>
      <PageHeader title="Plan y facturación" />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && <AlertBanner tone="ok">{notice}</AlertBanner>}

      <div className="stack">
        {subscription && (
          <section className="billing-now" aria-label="Tu plan">
            <h2>
              {planName(subscription.plan.code)}
              {subscription.status !== "active" && <Badge tone="warn">{statusLabel(subscription.status)}</Badge>}
            </h2>
            <p>
              {periodText(
                subscription.status,
                subscription.cancel_at_period_end,
                formatDateCL(subscription.current_period_end),
              )}
            </p>
            {canCancel(subscription) && (
              <button type="button" className="btn-ghost btn-sm" onClick={() => void cancelAtPeriodEnd()}>
                Cancelar al terminar el período
              </button>
            )}
          </section>
        )}

        <section className="panel">
          <div className="section-head">
            <h2>Planes</h2>
            <div className="toolbar" role="group" aria-label="Cómo se paga">
              <button
                type="button"
                aria-pressed={billingCycle === "monthly"}
                className={billingCycle === "monthly" ? "btn-sm" : "btn-secondary btn-sm"}
                onClick={() => setBillingCycle("monthly")}
              >
                Mensual
              </button>
              <button
                type="button"
                aria-pressed={billingCycle === "annual"}
                className={billingCycle === "annual" ? "btn-sm" : "btn-secondary btn-sm"}
                onClick={() => setBillingCycle("annual")}
              >
                Anual
              </button>
            </div>
          </div>

          {features.shared.length > 0 && (
            <details className="billing-more">
              <summary>
                {featuresEnforced ? "Qué incluyen todos los planes" : "Todos los planes incluyen lo mismo; cambian los límites"}
              </summary>
              <ul className="billing-features">
                {features.shared.map((label) => (
                  <li key={label}>{label}</li>
                ))}
              </ul>
            </details>
          )}

          <div className="billing-plans">
            {plansList.map((plan) => {
              const usd =
                billingCycle === "annual" && plan.annual_price_usd !== null
                  ? Math.round(plan.annual_price_usd / 12)
                  : plan.monthly_price_usd;
              const isCurrent = subscription?.plan.code === plan.code;
              return (
                <article key={plan.code} className={isCurrent ? "current" : undefined}>
                  <h3>{plan.display_name}</h3>
                  <p className="billing-price">
                    <span className="printed">{usd !== null ? formatUSD(usd) : "A medida"}</span>
                    {usd !== null && usd > 0 && (
                      <span className="quiet tabular">{formatCLP(usd * USD_TO_CLP_REF)} al mes</span>
                    )}
                  </p>
                  <p>
                    {plan.max_documents
                      ? count(plan.max_documents, "documento", "documentos")
                      : "Documentos sin tope"}
                    <span className="quiet">
                      {plan.max_pages_per_month
                        ? `${formatNumberCL(plan.max_pages_per_month)} páginas al mes`
                        : "Páginas a medida"}
                    </span>
                  </p>
                  <div className="billing-act">
                    {isCurrent && <strong>Tu plan</strong>}
                    {options?.selfService && !isCurrent && plan.code !== "ENTERPRISE" && (
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        aria-label={`Probar ${plan.display_name}`}
                        onClick={() => void applyPlanSandbox(plan.code)}
                      >
                        Probar
                      </button>
                    )}
                  </div>
                  {features.byPlan[plan.code]?.length > 0 && (
                    <details className="billing-more billing-extra">
                      <summary>Qué más incluye</summary>
                      <ul className="billing-features">
                        {features.byPlan[plan.code].map((label) => (
                          <li key={label}>{label}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </article>
              );
            })}
          </div>
          <p className="quiet">
            Precios de referencia, con el dólar a {formatCLP(USD_TO_CLP_REF)}.
            {options?.selfService && !options.onlinePayments && " Modo de prueba: no se cobra nada."}
          </p>
          {options && !options.selfService && <p>{CONTACT_TO_CONTRACT}</p>}
        </section>

        {options && options.providers.length > 0 && (
          <details className="billing-more" open={!options.selfService}>
            <summary>{options.selfService ? "Simular un pago" : "Contratar en línea"}</summary>
            <form onSubmit={startCheckout} className="billing-pay">
              <label>
                Plan
                <select value={targetPlan} onChange={(e) => setTargetPlan(e.target.value)}>
                  <option value="STARTER">Starter</option>
                  <option value="PROFESSIONAL">Professional</option>
                  <option value="BUSINESS">Business</option>
                </select>
              </label>
              <label>
                Medio de pago
                <select value={provider} onChange={(e) => setProvider(e.target.value)}>
                  {options.providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {options.selfService
                        ? `${providerLabel(p.id)} (${p.live ? "producción" : "prueba"})`
                        : providerLabel(p.id)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Moneda
                <select value={currency} onChange={(e) => setCurrency(e.target.value as "CLP" | "USD" | "UF")}>
                  <option value="CLP">Pesos chilenos</option>
                  <option value="USD">Dólares</option>
                  <option value="UF">UF</option>
                </select>
              </label>
              <button type="submit">{options.selfService ? "Hacer un pago de prueba" : "Ir a pagar"}</button>
            </form>
          </details>
        )}

        {transactions.length > 0 && (
          <section className="panel">
            <h2>Pagos</h2>
            <ul className="billing-payments">
              {transactions.map((t) => (
                <li key={t.id}>
                  <span className="tabular">{formatDateCL(t.created_at)}</span>
                  <span>
                    {planName(t.plan_code)} <span className="quiet">{providerLabel(t.provider)}</span>
                  </span>
                  <span className="tabular">
                    {t.currency === "CLP"
                      ? formatCLP(t.amount_cents)
                      : `${(t.amount_cents / 100).toFixed(2)} ${t.currency}`}
                  </span>
                  <span>{statusLabel(t.status)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        <details className="billing-more" open={revealedSecret !== null || undefined}>
          <summary>Claves de API, para conectar otros sistemas</summary>
          {revealedSecret && (
            <AlertBanner tone="warn">
              Cópiala ahora, no se vuelve a mostrar: <code>{revealedSecret}</code>
            </AlertBanner>
          )}
          {apiKeys.length > 0 && (
            <ul className="billing-keys">
              {apiKeys.map((k) => (
                <li key={k.id}>
                  <div className="doc-name">
                    <strong>{k.name}</strong>
                    <span className="quiet">
                      <code>{k.prefix}…</code> {k.scopes.map((scope) => SCOPE_LABELS[scope] ?? scope).join(", ")}
                    </span>
                  </div>
                  {k.revoked_at ? (
                    <Badge>Anulada</Badge>
                  ) : (
                    <RowMenu label={`Opciones de ${k.name}`}>
                      <button
                        type="button"
                        className="btn-ghost btn-sm danger"
                        aria-label={`Anular ${k.name}`}
                        onClick={() => void revokeKey(k.id)}
                      >
                        Anular
                      </button>
                    </RowMenu>
                  )}
                </li>
              ))}
            </ul>
          )}
          <form onSubmit={createApiKey} className="billing-key">
            <label>
              Para qué es
              <input
                type="text"
                value={keyName}
                onChange={(e) => setKeyName(e.target.value)}
                placeholder="Sistema contable"
                required
              />
            </label>
            <fieldset>
              <legend>Qué puede hacer</legend>
              {AVAILABLE_SCOPES.map((sc) => (
                <label key={sc} className="inline-check" title={sc}>
                  <input
                    type="checkbox"
                    checked={selectedScopes.includes(sc)}
                    onChange={(e) =>
                      setSelectedScopes((prev) => (e.target.checked ? [...prev, sc] : prev.filter((x) => x !== sc)))
                    }
                  />
                  {SCOPE_LABELS[sc]}
                </label>
              ))}
            </fieldset>
            <button type="submit" disabled={!keyName.trim() || selectedScopes.length === 0}>
              Crear clave
            </button>
          </form>
        </details>
      </div>
    </AppShell>
  );
}
