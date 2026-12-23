// Every e2e test fails if any page it opens breaks the Content-Security-Policy (proxy.ts): a blocked
// script, fetch, frame, image or blob: media. The browser reports a violation both as a console error and
// as a securitypolicyviolation event; the init script turns the event into a console line too, so a
// violation is caught whichever way the browser shows it. Import { expect, test } from here, not from
// "@playwright/test".
import { expect, test as base } from "@playwright/test";

export const test = base.extend<{ cspViolations: string[] }>({
  cspViolations: [
    async ({ context }, use) => {
      const violations: string[] = [];
      await context.addInitScript(() => {
        document.addEventListener("securitypolicyviolation", (event) => {
          console.error(`CSP violation: ${event.violatedDirective} blocked ${event.blockedURI || "inline"}`);
        });
      });
      context.on("console", (message) => {
        if (message.type() === "error" && /Content Security Policy|CSP violation/i.test(message.text())) {
          violations.push(`${message.location().url}: ${message.text()}`);
        }
      });
      await use(violations);
      expect(violations, "a page broke the Content-Security-Policy").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
