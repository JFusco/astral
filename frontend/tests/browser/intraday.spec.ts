import { expect, test, type Page } from "@playwright/test";
import type { Dashboard } from "../../lib/contracts";

// Hold the fixture steady through keyboard navigation. No order or ledger writes.
async function readback(page: Page, mode: Dashboard["mode"]) {
  await page.clock.setFixedTime(Date.now());
  await page.addInitScript(() => {
    window.EventSource = class extends EventTarget {
      close() {}
    } as unknown as typeof EventSource;
  });
  await page.route("**/api/state", async (route) => {
    const response = await route.fetch();
    const current: Dashboard = await response.json();
    const base = { symbol: "SPY", price: "67535.7538047486801", quantity: "2", fee: null };
    const fills = [
      { ...base, id: "b", side: "sell", at: "2026-01-14T16:03:15Z", price: "103.00", quantity: "1" },
      { ...base, id: "a", side: "buy", at: "2026-01-14T15:12:10Z" },
      { ...base, id: "c", side: "sell", at: "2026-01-14T15:12:10Z", quantity: "1" },
    ];
    const assets = current.assets.map((asset) =>
      asset.symbol === "SPY" ? { ...asset, quantity: 1 } : { ...asset, quantity: 0 },
    );
    await route.fulfill({ response, json: { ...current, assets, mode, fills, orders_enabled: false } });
  });
  await page.goto("/");
}

test("watchlist and positions select a single read-only replay with separate simulator executions", async ({
  page,
}) => {
  await readback(page, "simulator");
  const watchlist = page.getByRole("group", { name: "Watchlist" });
  const qqq = watchlist.getByRole("button", { name: "QQQ" });
  await qqq.press("Enter");
  await expect(qqq).toBeFocused();
  await expect(page.getByText("No QQQ fills in the latest readback.")).toBeVisible();
  await page.getByRole("button", { name: "Select SPY position" }).press("Enter");
  await expect(watchlist.getByRole("button", { name: "SPY", pressed: true })).toBeVisible();
  const real = page.getByRole("region", { name: "SPY recorded simulator fills" });
  const buy = real.getByRole("button", { name: /Buy.*\$67,535\.75.*15:12:10 UTC/ });
  await buy.press("Enter");
  await expect(buy).toBeFocused();
  await expect(real.getByText("BUY · 2 @ $67,535.75")).toBeVisible();
  await expect(real.getByText(/^▲\s*▼$/)).toBeVisible();
  const simultaneousSell = real.getByRole("button", { name: /Sell.*\$67,535\.75.*15:12:10 UTC/ });
  await simultaneousSell.press("Enter");
  await expect(simultaneousSell).toHaveAttribute("aria-pressed", "true");
  await expect(real.getByText("SELL · 1 @ $67,535.75")).toBeVisible();
  await expect(real.getByRole("button", { name: /Sell.*16:03:15 UTC/ })).toBeVisible();

  const replay = page.getByRole("region", { name: "SPY intraday replay" });
  await expect(replay.getByText("SIMULATOR EXAMPLE")).toBeVisible();
  await replay.getByRole("button", { name: /Buy example/ }).click();
  const chart = replay.getByRole("slider");
  await expect(chart).toHaveAttribute(
    "aria-valuetext",
    /15:05:00 UTC.*Volume.*Example buy at 15:07:30 UTC/,
  );
  await replay.getByRole("button", { name: "15 min" }).click();
  await expect(chart).toHaveAttribute("aria-valuetext", /15:00:00 UTC.*Example buy at 15:07:30 UTC/);
  await chart.press("ArrowRight");
  await expect(chart).toBeFocused();
  await expect(chart).toHaveAttribute("aria-valuetext", /^15:15:00 UTC/);
  await replay.getByRole("button", { name: /Sell example/ }).press("Enter");
  await expect(chart).toHaveAttribute("aria-valuetext", /16:30:00 UTC.*Example sell at 16:37:30 UTC/);
  await expect(page.getByRole("button", { name: /Local buy/ })).toBeDisabled();

  await page.setViewportSize({ width: 360, height: 800 });
  await chart.press("Home");
  await expect(chart).toHaveAttribute("aria-valuetext", /^14:30:00 UTC/);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await watchlist.getByRole("button", { name: "BTC" }).click();
  await expect(page.getByText("No BTC fills in the latest readback.")).toBeVisible();
  await expect(real).toHaveCount(0);
  await expect(replay).toHaveCount(0);
});

test("a browser paper readback cannot display the simulator chart from a server seed", async ({ page }) => {
  await readback(page, "alpaca");
  await expect(page.getByRole("button", { name: /Paper buy/ })).toBeDisabled();
  await expect(page.getByRole("slider", { name: /example candles/ })).toHaveCount(0);
  await expect(page.getByText("SIMULATOR EXAMPLE")).toHaveCount(0);
  await expect(page.getByRole("region", { name: /recorded simulator fills/ })).toHaveCount(0);
});
