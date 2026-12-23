import { expect, test } from "./test";

// The shared fixture (./test.ts) must really see a violation, or every other test passes for nothing.
test("the CSP fixture catches a blocked load", async ({ page, cspViolations }) => {
  await page.goto("/login");
  await page.evaluate(() => {
    const img = document.createElement("img");
    img.src = "https://blocked.example.invalid/pixel.png"; // img-src allows only 'self' and data:
    document.body.appendChild(img);
  });
  await expect.poll(() => cspViolations.some((v) => v.includes("img-src"))).toBe(true);
  cspViolations.length = 0; // expected here; any other test would fail on it
});
