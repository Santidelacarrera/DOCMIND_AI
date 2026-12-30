"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import AppShell from "../../components/AppShell";
import { AlertBanner, Badge, EmptyState, PageHeader } from "../../components/ui";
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
  formatDateTimeCL,
  formatNumberCL,
  formatUSD,
} from "../../lib/format";
import { useWorkspace } from "../../lib/workspace";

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
            ? "No se pudo iniciar la sesión de pago en Sandbox."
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
      `Sesión Sandbox creada (${data.external_tx_id ?? "ok"}) · Estado: ${data.status ?? "pending"} · Cobros reales: ${data.live_charges_enabled ? "Activos" : "Desactivados"}.`,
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
      setError(billingErrorMessage(body.detail, "No se pudo cambiar el plan en modo Sandbox."));
      return;
    }
    setNotice(`Plan actualizado a ${planCode} (modo pruebas Sandbox).`);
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
      setError(planFeatureMessage(body.detail, "las API keys") ?? (body.detail || "No se pudo emitir la API key."));
      return;
    }
    const created = (await res.json()) as { key?: string };
    setRevealedSecret(created.key ?? null);
    setKeyName("");
    setNotice("API key emitida. Cópiala ahora porque no volverá a mostrarse.");
    await load();
  }

  async function revokeKey(id: string) {
    if (!orgId) return;
    const res = await api(`/api/v1/api-keys/${id}?organization_id=${orgId}`, { method: "DELETE" });
    if (res.ok) {
      setNotice("API key revocada.");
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
      <PageHeader
        eyebrow="Planes, pagos e integraciones"
        title="Facturación, suscripción y llaves API"
        description={`Tarifas de referencia en USD y CLP (TC ref. 1 USD = $950 CLP).${
          options?.selfService && !options.onlinePayments
            ? " Los cobros reales permanecen desactivados en modo Sandbox."
            : ""
        }`}
      />

      {error && <AlertBanner tone="danger" role="alert">{error}</AlertBanner>}
      {notice && (
        <div style={{ marginBottom: 14 }}>
          <AlertBanner tone="ok">{notice}</AlertBanner>
        </div>
      )}

      <div className="stack">
        {subscription && (
          <section className="panel">
            <div className="section-head">
              <h2>Suscripción actual: {subscription.plan.code}</h2>
              <div className="toolbar">
                <Badge tone={subscription.status === "active" ? "ok" : "warn"}>
                  {subscription.status}
                </Badge>
                <Badge>Ciclo {subscription.billing_cycle === "annual" ? "anual" : "mensual"}</Badge>
                {options?.selfService ? (
                  <Badge>Pasarela {subscription.payment_provider}</Badge>
                ) : (
                  !["sandbox", "none"].includes(subscription.payment_provider) && (
                    <Badge>Pago: {providerLabel(subscription.payment_provider)}</Badge>
                  )
                )}
              </div>
            </div>
            <p style={{ fontSize: 13 }}>
              {periodText(
                subscription.status,
                subscription.cancel_at_period_end,
                formatDateTimeCL(subscription.current_period_end),
              )}
            </p>
            {canCancel(subscription) && (
              <button type="button" className="btn-ghost btn-sm" onClick={() => void cancelAtPeriodEnd()}>
                Cancelar al terminar el período
              </button>
            )}
          </section>
        )}

        <section className="panel stack">
          <div className="section-head">
            <h2>Planes disponibles</h2>
            <div className="toolbar">
              <button
                type="button"
                className={billingCycle === "monthly" ? "btn-sm" : "btn-secondary btn-sm"}
                onClick={() => setBillingCycle("monthly")}
              >
                Mensual
              </button>
              <button
                type="button"
                className={billingCycle === "annual" ? "btn-sm" : "btn-secondary btn-sm"}
                onClick={() => setBillingCycle("annual")}
              >
                Anual (-20% ref.)
              </button>
            </div>
          </div>

          {options && !options.selfService && <p>{CONTACT_TO_CONTRACT}</p>}

          {features.shared.length > 0 && (
            <div>
              <p style={{ fontSize: 13 }}>
                {featuresEnforced
                  ? "Todos los planes incluyen:"
                  : "Todos los planes incluyen las mismas funciones; lo que cambia son los límites:"}
              </p>
              <div className="chip-list" style={{ marginTop: 6 }}>
                {features.shared.map((label) => (
                  <Badge key={label}>{label}</Badge>
                ))}
              </div>
            </div>
          )}

          <div className="grid-3">
            {plansList.map((plan) => {
              const usd =
                billingCycle === "annual" && plan.annual_price_usd !== null
                  ? Math.round(plan.annual_price_usd / 12)
                  : plan.monthly_price_usd;
              const isCurrent = subscription?.plan.code === plan.code;
              return (
                <article key={plan.code} className="card stack">
                  <div className="toolbar" style={{ justifyContent: "space-between" }}>
                    <strong>{plan.display_name}</strong>
                    {isCurrent && <Badge tone="accent">Actual</Badge>}
                  </div>
                  <div>
                    <div style={{ fontSize: 22, fontWeight: 700 }} className="tabular">
                      {usd !== null ? formatUSD(usd) : "A medida"}
                    </div>
                    {usd !== null && usd > 0 && (
                      <div style={{ fontSize: 12.5, color: "var(--ink-tertiary)" }} className="tabular">
                        Ref. {formatCLP(usd * USD_TO_CLP_REF)} / mes
                      </div>
                    )}
                  </div>
                  <p style={{ fontSize: 12.5 }}>{plan.description}</p>
                  <div style={{ fontSize: 12, color: "var(--ink-secondary)" }}>
                    {plan.max_documents ? `${formatNumberCL(plan.max_documents)} docs` : "Docs ilimitados"} ·{" "}
                    {plan.max_pages_per_month ? `${formatNumberCL(plan.max_pages_per_month)} págs/mes` : "Páginas a medida"}
                  </div>
                  {features.byPlan[plan.code]?.length > 0 && (
                    <div className="chip-list">
                      {features.byPlan[plan.code].map((label) => (
                        <Badge key={label}>{label}</Badge>
                      ))}
                    </div>
                  )}
                  {options?.selfService && !isCurrent && plan.code !== "ENTERPRISE" && (
                    <button
                      type="button"
                      className="btn-secondary btn-sm"
                      onClick={() => void applyPlanSandbox(plan.code)}
                    >
                      Activar en Sandbox
                    </button>
                  )}
                </article>
              );
            })}
          </div>
        </section>

        <div className="grid-2">
          <section className="panel stack">
            {options && options.providers.length > 0 && (
              <>
                <h2>{options.selfService ? "Simular checkout de pasarela (Sandbox)" : "Contratar en línea"}</h2>
                <form onSubmit={startCheckout}>
                  <label>
                    Plan destino
                    <select value={targetPlan} onChange={(e) => setTargetPlan(e.target.value)}>
                      <option value="STARTER">Starter</option>
                      <option value="PROFESSIONAL">Professional</option>
                      <option value="BUSINESS">Business</option>
                    </select>
                  </label>
                  <label>
                    Pasarela de pago
                    <select value={provider} onChange={(e) => setProvider(e.target.value)}>
                      {options.providers.map((p) => (
                        <option key={p.id} value={p.id}>
                          {options.selfService ? `${p.id} (${p.live ? "producción" : "sandbox"})` : providerLabel(p.id)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Moneda
                    <select value={currency} onChange={(e) => setCurrency(e.target.value as "CLP" | "USD" | "UF")}>
                      <option value="CLP">CLP (Peso chileno)</option>
                      <option value="USD">USD</option>
                      <option value="UF">UF</option>
                    </select>
                  </label>
                  <button type="submit">{options.selfService ? "Generar orden Sandbox" : "Ir a pagar"}</button>
                </form>
              </>
            )}

            <div className="section-head" style={{ marginTop: 8 }}>
              <h2>Historial de transacciones</h2>
              <Badge>{transactions.length}</Badge>
            </div>
            {transactions.length === 0 ? (
              <p style={{ fontSize: 13, color: "var(--ink-tertiary)" }}>Sin transacciones registradas.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Medio de pago</th>
                      <th>Plan</th>
                      <th>Monto</th>
                      <th>Estado</th>
                    </tr>
                  </thead>
                  <tbody>
                    {transactions.map((t) => (
                      <tr key={t.id}>
                        <td>{providerLabel(t.provider)}</td>
                        <td>{t.plan_code}</td>
                        <td className="tabular">
                          {t.currency === "CLP"
                            ? formatCLP(t.amount_cents)
                            : `${(t.amount_cents / 100).toFixed(2)} ${t.currency}`}
                        </td>
                        <td>
                          <Badge>{t.status}</Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="panel stack">
            <h2>Llaves API (API Keys)</h2>
            <form onSubmit={createApiKey}>
              <label>
                Nombre identificador
                <input
                  type="text"
                  value={keyName}
                  onChange={(e) => setKeyName(e.target.value)}
                  placeholder="Ej. Integración ERP Contable"
                  required
                />
              </label>
              <fieldset>
                <legend>Permisos acotados (mínimo privilegio)</legend>
                {AVAILABLE_SCOPES.map((sc) => (
                  <label key={sc} className="inline-check">
                    <input
                      type="checkbox"
                      checked={selectedScopes.includes(sc)}
                      onChange={(e) =>
                        setSelectedScopes((prev) =>
                          e.target.checked ? [...prev, sc] : prev.filter((x) => x !== sc),
                        )
                      }
                    />
                    <code>{sc}</code>
                  </label>
                ))}
              </fieldset>
              <button type="submit" disabled={!keyName.trim() || selectedScopes.length === 0}>
                Emitir API key
              </button>
            </form>

            {revealedSecret && (
              <AlertBanner tone="warn">
                Llave generada (guárdala ahora): <code>{revealedSecret}</code>
              </AlertBanner>
            )}

            {apiKeys.length === 0 ? (
              <EmptyState
                title="Sin API keys activas"
                description="Crea una llave con permisos granulares para automatizaciones externas."
              />
            ) : (
              <ul className="clean-list">
                {apiKeys.map((k) => (
                  <li key={k.id}>
                    <div>
                      <strong>{k.name}</strong> (<code>{k.prefix}...</code>)
                      <div style={{ fontSize: 12, color: "var(--ink-tertiary)" }}>
                        {k.scopes.join(", ")}
                      </div>
                    </div>
                    {k.revoked_at ? (
                      <Badge tone="danger">Revocada</Badge>
                    ) : (
                      <button
                        type="button"
                        className="btn-ghost btn-sm"
                        style={{ color: "var(--danger)" }}
                        onClick={() => void revokeKey(k.id)}
                      >
                        Revocar
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </AppShell>
  );
}
