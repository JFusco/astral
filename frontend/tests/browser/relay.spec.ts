import { expect, test } from "@playwright/test";

// Route-handler unit tests cannot observe the standalone server's final encoding.
test("a gzip state read reaches the client as JSON after one decode", async ({ request }) => {
  const state = await request.get("/api/state", {
    headers: { "accept-encoding": "gzip" },
  });
  expect(state.status()).toBe(200);
  expect(state.headers()["content-encoding"]).toBe("gzip");
  expect(state.headers()["vary"].toLowerCase().split(/,\s*/)).toContain("accept-encoding");
  // Playwright decodes the declared content encoding, just like the browser.
  expect(await state.json()).toHaveProperty("sequence", expect.any(Number));
});

test("the server respects compression exclusions for GET and POST", async ({ request }) => {
  for (const [path, encoding, field] of [
    ["/api/state", "identity", "sequence"],
    ["/api/state", "gzip;q=0, br", "sequence"],
    ["/api/health", "gzip", "alive"],
  ]) {
    const read = await request.get(path, { headers: { "accept-encoding": encoding } });
    expect(read.status()).toBe(200);
    expect(read.headers()["content-encoding"], path).toBeUndefined();
    expect(await read.json()).toHaveProperty(field);
  }
  // The simulator validates this incomplete body without changing its entry switch.
  const invalid = await request.post("/api/halt", {
    headers: { "x-astral-intent": "paper-only", "accept-encoding": "gzip" },
    data: {},
  });
  expect(invalid.status()).toBe(422);
  expect(invalid.headers()["content-encoding"]).toBeUndefined();
  expect(await invalid.json()).toHaveProperty("detail");
});

test("the server streams events without gzip buffering", async ({ baseURL }) => {
  const events = await fetch(new URL("/api/events", baseURL), {
    headers: { "accept-encoding": "gzip" },
    signal: AbortSignal.timeout(5000),
  });
  try {
    expect(events.status).toBe(200);
    expect(events.headers.get("content-type")).toContain("text/event-stream");
    expect(events.headers.get("content-encoding")).toBeNull();
  } finally {
    await events.body?.cancel();
  }
});
