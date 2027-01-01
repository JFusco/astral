import { once } from "node:events";
import { createInterface } from "node:readline";
import { execFileSync, spawn } from "node:child_process";
import { performance } from "node:perf_hooks";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";

// This page also runs with the spec directory as config, without a web server.
test.use({ channel: "chrome" });

const cwd = fileURLToPath(new URL("../../../", import.meta.url));
const command = ["-B", "-m", "backend.engines.reporting.example"];

function replay(through: number) {
  return execFileSync(
    ".venv/bin/python",
    [...command, "--through", String(through)],
    { cwd, encoding: "utf8" },
  );
}

for (const height of [720, 650]) {
  test(`the keyboard shows focus and selects one dated statement at 1280x${height}`, async ({ page }) => {
    const requests: string[] = [];
    await page.route("**/*", (route) => {
      requests.push(route.request().url());
      return route.abort();
    });
    await page.setViewportSize({ width: 1280, height });
    await page.setContent(replay(6));
    const article = page.getByRole("article");
    const amount = article.getByRole("status", { name: "After costs" });

    async function expectFocusedRevision(name: RegExp) {
      const radio = page.getByRole("radio", { name });
      await expect(radio).toBeFocused();
      await expect(radio).toBeChecked();
      await expect(page.locator("label").filter({ hasText: name })).toBeInViewport({ ratio: 0.5 });
      await expect(article).toHaveCount(1);
    }

    await expect(article).toHaveCount(1);
    await expect(amount).toHaveText("$7.85");
    await expect(article).toContainText("131 s");
    await expect(article).toContainText("2024-03-01 00:02:10 UTC");
    await page.keyboard.press("Tab");
    await expectFocusedRevision(/New mark/);
    await page.keyboard.press("ArrowLeft");
    await expectFocusedRevision(/Mark expired/);
    await expect(amount).toHaveText("Unknown");
    await expect(article).toContainText("The price mark expired");
    await expect(article).toContainText("$1.65");
    await expect(article).toContainText("Healthy");
    await expect(article).not.toContainText("$10.85");
    await page.keyboard.press("ArrowLeft");
    await expectFocusedRevision(/Heartbeat gap/);
    await expect(amount).toHaveText("$10.85");
    await expect(article).toContainText("No current heartbeat");
    await page.setViewportSize({ width: 320, height: 740 });
    await page.getByText("First estimate", { exact: true }).click();
    await expect(amount).toHaveText("$11.10");
    await expect(article).toContainText("Estimated");
    await expect(article).toContainText("Earlier cutoff");
    await expect(page.getByRole("button")).toHaveCount(0);
    await expect(page.getByRole("link")).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
    expect(requests).toEqual([]);
  });
}

const updates = [
  { input: [10, "fee_cents", 150], time: "00:00:10", value: "$11.00", health: "Healthy" },
  { input: [20, "usage_cents", 65], time: "00:00:20", value: "$10.85", health: "Healthy" },
  { input: [60, "clock", null], time: "00:01:00", value: "$10.85", health: "Unknown" },
  { input: [120, "heartbeat", true], time: "00:02:00", value: "Unknown", health: "Healthy" },
  { input: [130, "mark_cents", 10050], time: "00:02:10", value: "$7.85", health: "Healthy" },
];

test("fixed replay updates reach a visible browser frame within the local p95 target", async ({ context }) => {
  const times: number[] = [];
  const reads: number[] = [];
  // Each independent session includes Python startup in its first receipt.
  for (let session = 0; session < 4; session++) {
    const page = await context.newPage();
    let started = performance.now();
    const child = spawn(".venv/bin/python", [...command, "--replay"], {
      cwd, stdio: ["pipe", "pipe", "inherit"], timeout: 20000,
    });
    const closed = once(child, "close");
    const lines = createInterface({ input: child.stdout });
    const frames = lines[Symbol.asyncIterator]();
    try {
      for (const update of updates) {
        child.stdin.write(JSON.stringify(update.input) + "\n");
        const frame = await frames.next();
        reads.push(performance.now() - started);
        if (frame.done) throw new Error("Incomplete fixture playback");
        const html: unknown = JSON.parse(frame.value);
        if (typeof html !== "string") throw new Error("Missing statement");
        await page.setContent(html);
        const latest = page.getByRole("article", { name: "Latest statement" });
        const amount = latest.getByRole("status", { name: "After costs" });
        await expect(latest).toContainText(update.time + " UTC");
        await expect(amount).toHaveText(update.value);
        await expect(amount).toBeInViewport();
        await expect(latest.getByText(update.health, { exact: true })).toBeVisible();
        await page.evaluate(() => new Promise<void>((resolve) => {
          requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
        }));
        // A paint opportunity, not a hardware screen timestamp.
        times.push(performance.now() - started);
        started = performance.now();
      }
      child.stdin.end();
      expect((await closed)[0]).toBe(0);
    } finally {
      lines.close();
      if (child.exitCode === null && child.signalCode === null) child.kill();
      await closed;
      await page.close();
    }
  }
  const sorted = [...times].sort((a, b) => a - b);
  const p95 = sorted[Math.ceil(0.95 * times.length) - 1];
  console.log("Reporting reader (ms)", JSON.stringify(reads));
  console.log("Reporting samples (ms)", JSON.stringify(times), "p95", p95);
  expect(times).toHaveLength(20);
  expect(p95).toBeLessThan(1000);
});
