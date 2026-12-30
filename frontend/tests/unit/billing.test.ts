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
