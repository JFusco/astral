import { describe, expect, it } from "vitest";
import type { Fill } from "../lib/contracts";
import { recorded } from "../lib/intraday/executions";
import { candles, candleIndex, example, minute, start } from "../lib/intraday/replay";

describe("intraday replay", () => {
  it("preserves the opening, extremes, close and volume through a change of interval", () => {
    const bars = [
      { start, open: 101, high: 104, low: 97, close: 99, volume: 5 },
      { start: start + 5 * minute, open: 99, high: 111, low: 98, close: 107, volume: 10 },
      { start: start + 10 * minute, open: 107, high: 108, low: 101, close: 103, volume: 20 },
    ];
    expect(candles(bars, 15)).toEqual([{ start, open: 101, high: 111, low: 97, close: 103, volume: 35 }]);
    expect(candleIndex(start + 15 * minute - 1, 15)).toBe(0);
    expect(candleIndex(start + 15 * minute, 15)).toBe(1);
  });

  it("places examples inside a traded price range at either interval without fabricating an unknown symbol", () => {
    expect(example("UNKNOWN")).toBeNull();
    for (const symbol of ["SPY", "BTC"]) {
      const { bars, markers } = example(symbol)!;
      for (const interval of [5, 15] as const) {
        for (const mark of markers) {
          const bar = candles(bars, interval)[candleIndex(mark.time, interval)];
          expect(mark.time).toBeGreaterThanOrEqual(bar.start);
          expect(mark.time).toBeLessThan(bar.start + interval * minute);
          expect(mark.price).toBeGreaterThanOrEqual(bar.low);
          expect(mark.price).toBeLessThanOrEqual(bar.high);
          expect(mark.quantity).toBeLessThanOrEqual(bar.volume);
        }
      }
    }
  });
});

const cutoff = "2026-01-14T16:10:00Z";
const fill: Fill = {
  symbol: "SPY",
  at: "2026-01-14T10:30:00-05:00",
  id: "a",
  quantity: "0.3",
  side: "buy",
  price: "98.25",
  fee: null,
};

describe("recent simulator executions", () => {
  it("keeps simultaneous partials distinct and excludes other tickers and older records", () => {
    const other = Array.from({ length: 28 }, (_, i) => ({ ...fill, id: String(i), symbol: "BTC" }));
    const rows = [fill, { ...fill, id: "b" }, ...other, { ...fill, id: "evicted" }];
    const { entries } = recorded(rows, "SPY", cutoff);
    expect(entries.map((e) => e.fill.id)).toEqual(["a", "b"]);
    expect(entries.map((e) => e.point)).toEqual(
      Array(2).fill({
        time: Date.parse("2026-01-14T15:30:00Z"),
        price: 98.25,
      }),
    );
  });

  it.each([
    ["future", { at: "2026-01-14T16:11:00Z" }],
    ["missing zone", { at: "2026-01-14T09:00:00" }],
    ["impossible date", { at: "2026-02-30T09:00:00Z" }],
    ["negative price", { price: -1 }],
    ["absent quantity", { quantity: 0 }],
    ["non-decimal", { price: "0x52" }],
  ])("keeps the %s fill out of the plot", (_, changes) => {
    const rows = recorded([{ ...fill, ...changes }], "SPY", cutoff);
    expect(rows.entries[0].point).toBeNull();
  });

  it("does not choose a winner when a fill identifier carries conflicting prices", () => {
    const rows = recorded([fill, { ...fill, price: 105 }], "SPY", cutoff);
    expect(rows.entries.map((e) => e.point)).toEqual([null, null]);
  });
});
