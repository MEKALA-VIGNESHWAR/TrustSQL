import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test.describe("TrustSQL E2E & Accessibility", () => {
  test("Ask verified answer flow and details drawer", async ({ page }) => {
    await page.goto("/ask");
    await expect(
      page.getByRole("heading", { name: /Ask about your business/i })
    ).toBeVisible();

    await page
      .getByRole("button", { name: "What was my revenue last month?" })
      .click();
    await page.getByRole("button", { name: "Send question" }).click();

    await expect(page.getByText(/High \d+%/i).first()).toBeVisible({
      timeout: 10_000,
    });

    const detailsBtn = page.getByRole("button", {
      name: /Details|View details/i,
    });
    await detailsBtn.first().click();

    await expect(page.getByRole("tab", { name: /^SQL$/i })).toBeVisible();
    await page.getByRole("tab", { name: /^SQL$/i }).click();
    await expect(page.getByText(/SELECT/i).first()).toBeVisible();
  });

  test("Ask clarification flow resolves after selecting option", async ({
    page,
  }) => {
    await page.goto("/ask");
    await page
      .getByRole("button", { name: "Compare this month with last month." })
      .click();
    await page.getByRole("button", { name: "Send question" }).click();

    await expect(
      page.getByText(/Which revenue definition should I use/i)
    ).toBeVisible({ timeout: 10_000 });

    await page.getByText(/Net revenue \(approved\)/i).click();
    await page.getByRole("button", { name: "Continue" }).click();

    await expect(page.getByText(/High \d+%/i).first()).toBeVisible({
      timeout: 10_000,
    });
  });

  test("Ask blocked guardrail rejects unsafe SQL", async ({ page }) => {
    await page.goto("/ask");
    const input = page.getByLabel("Business Question");
    await input.fill("DROP TABLE ord_hdr;");
    await input.press("Enter");

    await expect(
      page.getByText(/Write or restricted SQL operation not permitted/i)
    ).toBeVisible({ timeout: 10_000 });
  });

  test("Business Definitions and Query History flows", async ({ page }) => {
    await page.goto("/definitions");
    await expect(
      page.getByRole("heading", { name: /Business Definitions/i })
    ).toBeVisible();
    await expect(page.getByText(/Net Revenue/i).first()).toBeVisible();

    await page.getByRole("button", { name: /Test metric/i }).click();
    await expect(page.getByText(/Sample result:/i)).toBeVisible({
      timeout: 10_000,
    });

    await page.goto("/history");
    await expect(
      page.getByRole("heading", { name: /Query History/i })
    ).toBeVisible();

    const searchInput = page.getByPlaceholder(/Search/i);
    await searchInput.fill("revenue");
    await expect(page.getByText(/revenue/i).first()).toBeVisible();
  });

  test("Zero critical or serious axe violations on core routes (light & dark)", async ({
    page,
  }) => {
    const routes = ["/overview", "/ask", "/definitions", "/trust"];

    for (const theme of ["light", "dark"] as const) {
      await page.addInitScript((t) => {
        window.localStorage.setItem("trustsql-theme", t);
      }, theme);

      for (const route of routes) {
        await page.goto(route);
        await page.waitForLoadState("networkidle");

        const results = await new AxeBuilder({ page })
          .withTags(["wcag2a", "wcag2aa"])
          .analyze();

        const severe = results.violations.filter(
          (v) => v.impact === "critical" || v.impact === "serious"
        );

        expect(
          severe,
          `Axe severe violations on ${route} (${theme}): ${JSON.stringify(
            severe.map((v) => ({
              id: v.id,
              impact: v.impact,
              nodes: v.nodes.length,
            }))
          )}`
        ).toEqual([]);
      }
    }
  });
});
