// Registro, invitaciones y configuración pública. Run with `npm run test:unit`.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  acceptErrorMessage,
  canRegister,
  DEFAULT_PUBLIC_CONFIG,
  loginForInvitationPath,
  nextPath,
  parsePublicConfig,
  registerErrorMessage,
  registerWithInvitationPath,
  registrationBody,
  supportHref,
} from "../../lib/publicConfig.ts";

const answer = {
  support_email: "soporte@example.com",
  terms: { version: "2026-12", terms_url: "https://example.com/t", privacy_url: "https://example.com/p" },
  registration_mode: "invitation",
};

describe("public config", () => {
  it("reads what the API answers", () => {
    assert.deepEqual(parsePublicConfig(answer), {
      supportEmail: "soporte@example.com",
      terms: { version: "2026-12", termsUrl: "https://example.com/t", privacyUrl: "https://example.com/p" },
      registrationMode: "invitation",
    });
  });
  it("shows nothing when nothing is configured or the answer is unreadable", () => {
    const empty = { support_email: null, terms: null, registration_mode: "open" };
    for (const body of [empty, null, "x", {}]) assert.deepEqual(parsePublicConfig(body), DEFAULT_PUBLIC_CONFIG);
  });
  it("never turns a term into a link that is not a web page", () => {
    const terms = { ...answer.terms, terms_url: "javascript:alert(1)" };
    assert.equal(parsePublicConfig({ ...answer, terms }).terms, null);
  });
  it("writes a mailto that holds only the address", () => {
    assert.equal(supportHref("soporte@example.com"), "mailto:soporte@example.com");
    assert.equal(supportHref("a?cc=b@example.com"), "mailto:a%3Fcc%3Db@example.com");
  });
});

describe("registration", () => {
  const form = { email: " ana@example.com ", password: "p", organizationName: " Ana ", invitationToken: "", terms: null };
  it("creates an organization without an invitation, and joins one with it", () => {
    assert.deepEqual(registrationBody(form), { email: "ana@example.com", password: "p", organization_name: "Ana" });
    assert.deepEqual(registrationBody({ ...form, invitationToken: "tok" }), {
      email: "ana@example.com",
      password: "p",
      invitation_token: "tok",
    });
  });
  it("sends the version of the terms that was shown", () => {
    const { terms } = parsePublicConfig(answer);
    assert.equal(registrationBody({ ...form, terms }).accepted_terms_version, "2026-12");
  });
  it("asks for an invitation only when the mode does", () => {
    const byInvitation = parsePublicConfig(answer);
    assert.equal(canRegister(byInvitation, ""), false);
    assert.equal(canRegister(byInvitation, "tok"), true);
    assert.equal(canRegister(DEFAULT_PUBLIC_CONFIG, ""), true);
  });
  it("explains errors in Spanish and never prints a raw code or a validation list", () => {
    assert.match(registerErrorMessage("REGISTRATION_BY_INVITATION_ONLY"), /solo por invitación/);
    assert.match(registerErrorMessage("INVITATION_EXPIRED"), /venció/);
    assert.match(acceptErrorMessage("INVITATION_EMAIL_MISMATCH"), /otro correo/);
    for (const detail of ["SOMETHING_NEW", undefined, [{ msg: "x" }], "toString"]) {
      assert.equal(registerErrorMessage(detail), "No fue posible completar el registro.");
      assert.equal(acceptErrorMessage(detail), "No se pudo aceptar la invitación.");
    }
  });
});

describe("invitation links", () => {
  it("carries the token to the registration page", () => {
    assert.equal(registerWithInvitationPath("a-b_c"), "/register?token=a-b_c");
    assert.equal(registerWithInvitationPath("a&b"), "/register?token=a%26b");
  });
  it("comes back to the invitation after signing in", () => {
    const next = new URL(loginForInvitationPath("a&b"), "http://x.test").searchParams.get("next");
    assert.equal(nextPath(next), "/invitations/accept?token=a%26b");
  });
  it("only goes to a path of this web app", () => {
    assert.equal(nextPath("/documents?q=1#a"), "/documents?q=1#a");
    for (const next of [null, "", "documents", "https://x.test/", "//x.test", "/\\x.test", "/\t/x.test", "/.//x.test"]) {
      assert.equal(nextPath(next), "/dashboard");
    }
  });
});
