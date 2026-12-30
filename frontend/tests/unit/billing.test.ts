// Unit tests for the billing helpers of /billing (synthetic data only).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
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
} from "../../lib/billing.ts";

const catalog = ["stripe", "mercadopago", "transbank", "sandbox"].map((provider) => ({ provider }));

describe("billingOptions", () => {
  it("offers every gateway by its own name where plans change freely", () => {
    const options = billingOptions({
      self_service_plan_changes: true,
      online_payments_enabled: false,
      configured_provider: "sandbox",
      providers: catalog,
    });
    assert.deepEqual(options.providers.map((p) => p.id), ["stripe", "mercadopago", "transbank", "sandbox"]);
    assert.ok(options.providers.every((p) => !p.live));
    assert.equal(selectedProvider(options, "sandbox"), "sandbox");
    assert.equal(selectedProvider(options, "stripe"), "stripe");
    assert.equal(selectedProvider(options, "unknown"), "sandbox");
  });

  it("offers only the configured gateway with online payments", () => {
    const options = billingOptions({
      self_service_plan_changes: false,
      online_payments_enabled: true,
      configured_provider: "stripe",
      providers: catalog,
    });
    assert.deepEqual(options, { selfService: false, onlinePayments: true, providers: [{ id: "stripe", live: true }] });
    assert.equal(selectedProvider(options, "sandbox"), "stripe");
  });

  it("offers nothing without either, or when the answer is not understood", () => {
    const nothing = { selfService: false, onlinePayments: false, providers: [] };
    assert.deepEqual(billingOptions({ configured_provider: "sandbox", providers: catalog }), nothing);
    for (const body of [null, undefined, "x", [], { providers: "x" }, { self_service_plan_changes: "true" }]) {
      assert.deepEqual(billingOptions(body), nothing);
    }
    assert.equal(selectedProvider(billingOptions(null), "sandbox"), "");
    const broken = { self_service_plan_changes: true, providers: [null, { name: "x" }, { provider: "sandbox" }] };
    assert.deepEqual(billingOptions(broken).providers, [{ id: "sandbox", live: false }]);
  });
});

describe("checkoutRedirect", () => {
  it("accepts only an absolute https address", () => {
    const url = "https://checkout.stripe.com/c/pay/cs_test_1";
    assert.equal(checkoutRedirect(url), url);
    for (const bad of ["", "http://pay.example.com", "javascript:alert(1)", "data:text/html,x", "/billing", "//pay.example.com", null, 5]) {
      assert.equal(checkoutRedirect(bad), null);
    }
  });
});

describe("texts", () => {
  it("names the payment method", () => {
    assert.equal(providerLabel("manual"), "Venta directa");
    assert.equal(providerLabel("sandbox"), "sandbox");
  });

  it("says when the plan ends", () => {
    assert.equal(periodText("active", false, "31-01-2027"), "Período vigente hasta el 31-01-2027.");
    assert.match(periodText("active", true, "31-01-2027"), /^Cancelada.*31-01-2027/);
    assert.match(periodText("canceled", true, "31-01-2027"), /terminó/);
  });

  it("explains the error codes and falls back on the rest", () => {
    for (const code of [
      "PLAN_CHANGE_NOT_SELF_SERVICE",
      "ONLINE_PAYMENTS_DISABLED",
      "PAYMENT_PROVIDER_NOT_AVAILABLE",
      "PLAN_NOT_PURCHASABLE_ONLINE",
      "REFUND_REQUIRES_OPERATOR",
      "IDEMPOTENCY_KEY_CONFLICT",
    ]) {
      const message = billingErrorMessage(code, "otro");
      assert.notEqual(message, "otro");
      assert.doesNotMatch(message, /[A-Z]+_[A-Z]+|sandbox/i);
    }
    assert.ok(billingErrorMessage("ONLINE_PAYMENTS_DISABLED", "otro").includes(CONTACT_TO_CONTRACT));
    for (const detail of ["OTHER_CODE", [{ msg: "x" }], undefined]) {
      assert.equal(billingErrorMessage(detail, "otro"), "otro");
    }
  });
});

describe("cancelar", () => {
  const sub = { status: "active", cancel_at_period_end: false, plan: { code: "STARTER" } };

  it("se ofrece solo con un plan pagado que nadie canceló", () => {
    assert.equal(canCancel(sub), true);
    assert.equal(canCancel({ ...sub, plan: { code: "FREE" } }), false);
    assert.equal(canCancel({ ...sub, cancel_at_period_end: true }), false);
    assert.equal(canCancel({ ...sub, status: "canceled" }), false);
  });
});

describe("planFeatures", () => {
  const plans = [
    { code: "FREE", feature_labels: { pdf: "PDF", exports: "Exportación" } },
    { code: "STARTER", feature_labels: { pdf: "PDF", exports: "Exportación", api_keys: "API keys" } },
    { code: "BUSINESS", feature_labels: { pdf: "PDF", exports: "Exportación", api_keys: "API keys", webhooks: "Webhooks" } },
  ];

  it("says once what every plan has and per plan only the rest", () => {
    assert.deepEqual(planFeatures(plans, true), {
      shared: ["PDF", "Exportación"],
      byPlan: { FREE: [], STARTER: ["API keys"], BUSINESS: ["API keys", "Webhooks"] },
    });
  });

  it("suggests no difference while the installation applies none", () => {
    assert.deepEqual(planFeatures(plans, false), {
      shared: ["PDF", "Exportación", "API keys", "Webhooks"],
      byPlan: { FREE: [], STARTER: [], BUSINESS: [] },
    });
  });

  it("shows nothing when the API does not send the names", () => {
    assert.deepEqual(planFeatures([{ code: "FREE" }, { code: "PRO", feature_labels: "x" }], true), {
      shared: [],
      byPlan: { FREE: [], PRO: [] },
    });
    assert.deepEqual(planFeatures([], true), { shared: [], byPlan: {} });
  });
});

describe("planFeatureMessage", () => {
  it("names what the plan does not include and leaves other errors alone", () => {
    assert.equal(
      planFeatureMessage("PLAN_FEATURE_NOT_INCLUDED", "los webhooks"),
      "Tu plan no incluye los webhooks. Revisa los planes en Facturación.",
    );
    assert.equal(planFeatureMessage("FORBIDDEN", "los webhooks"), null);
    assert.equal(planFeatureMessage(undefined, "los webhooks"), null);
  });

  it("is explained in the screens that translate codes with their own table", async () => {
    const code = "PLAN_FEATURE_NOT_INCLUDED";
    const { errorMessage } = await import("../../lib/multidoc.ts");
    const { planCodeMessage, planErrorMessage } = await import("../../lib/agentPlans.ts");
    const { apiErrorMessage } = await import("../../lib/automations.ts");
    for (const text of [errorMessage(code), planErrorMessage(403, code), planCodeMessage(code), apiErrorMessage(code, "")]) {
      assert.match(text ?? "", /Revisa los planes|revisa los planes/);
    }
  });
});
