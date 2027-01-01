"use client";

import { useState } from "react";
import type { Fill } from "@/lib/contracts";
import { money, quantity, utc } from "@/lib/format";
import { recorded } from "@/lib/intraday/executions";
import { ui } from "@/lib/ui";

type Props = { symbol: string; fills: Fill[]; serverTime: string };
const stamp = (time: number) => {
  const iso = new Date(time).toISOString();
  const clock = time % 1000 ? iso.slice(11, 23) + " UTC" : utc(iso);
  return `${iso.slice(0, 10)} · ${clock}`;
};

const subCent = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 8,
});
const minimumDisplayPrice = 0.00000001;
const priceLabel = (price: number) => {
  if (price >= 0.01) return money(price);
  if (price < minimumDisplayPrice) return "<" + subCent.format(minimumDisplayPrice);
  return subCent.format(price);
};
const units = (value: Fill["quantity"]) =>
  Number(Number(value).toFixed(9)) === Number(value) ? quantity(value) : String(value);

export function RecordedFills({ symbol, fills, serverTime }: Props) {
  const { entries, size } = recorded(fills, symbol, serverTime);
  const [chosen, setChosen] = useState<string | null>(null);
  const points = entries.flatMap(({ fill, point }) => (point ? [{ ...point, fill }] : []));
  const active = points.find((p) => p.fill.id === chosen) ?? points[0];
  const times = points.map((p) => p.time);
  const prices = points.map((p) => p.price);
  const first = Math.min(...times);
  const last = Math.max(...times);
  const high = Math.max(...prices);
  const low = Math.min(...prices);
  const markers = new Map<string, { time: number; price: number; buy: number; sell: number; selected: boolean }>();
  for (const point of points) {
    const { time, price, fill } = point;
    const key = `${time}:${price}`;
    const marker = markers.get(key) ?? { time, price, buy: 0, sell: 0, selected: false };
    marker[fill.side]++;
    marker.selected ||= point === active;
    markers.set(key, marker);
  }
  return (
    <section aria-label={`${symbol} recorded simulator fills`} className={ui.panel}>
      <header className={ui.panelHeading}>
        <h2 className={ui.sectionTitle}>{symbol} · Recorded simulator fills</h2>
        <span className="text-caption text-muted">{size} recent across all symbols · Up to 30</span>
      </header>
      {!entries.length ? (
        <p className="px-5 py-4 text-caption text-muted">No {symbol} fills in the latest readback.</p>
      ) : (
        <div className="grid gap-5 p-5 text-caption tabular-nums lg:grid-cols-2">
          {active ? (
            <div>
              <div className="flex flex-wrap justify-between gap-1">
                <strong className="text-ink">
                  {active.fill.side.toUpperCase()} · {units(active.fill.quantity)} @{" "}
                  {priceLabel(active.price)}
                </strong>
                <span className="text-muted">{stamp(active.time)}</span>
              </div>
              <div aria-hidden="true" className="relative my-3 h-36 rounded border border-line bg-app">
                <span className={`absolute left-2 text-muted ${high === low ? "top-1/2 -translate-y-1/2" : "top-1"}`}>
                  {priceLabel(high)}
                </span>
                {high !== low && <span className="absolute bottom-1 left-2 text-muted">{priceLabel(low)}</span>}
                <div className="absolute inset-y-5 right-6 left-24 border-y border-dashed border-line">
                  <div className="absolute inset-x-0 top-1/2 border-t border-dashed border-line" />
                  {[...markers].map(([key, { time, price, buy, sell, selected }]) => (
                    <span
                      key={key}
                      className={`absolute flex -translate-x-1/2 -translate-y-1/2 gap-1 whitespace-nowrap rounded-full bg-app px-1 ${selected ? "z-10 ring-2 ring-cyan" : ""}`}
                      style={{
                        left: (last === first ? 50 : ((time - first) / (last - first)) * 100) + "%",
                        top: (high === low ? 50 : ((high - price) / (high - low)) * 100) + "%",
                      }}
                    >
                      {buy > 0 && <span className="text-accent">▲{buy > 1 ? " ×" + buy : ""}</span>}
                      {sell > 0 && <span className="text-status-down">▼{sell > 1 ? " ×" + sell : ""}</span>}
                    </span>
                  ))}
                </div>
              </div>
              <div className={`flex flex-wrap gap-2 text-muted ${first === last ? "mr-6 ml-24 justify-center text-center" : "justify-between"}`}>
                <span>{stamp(first)}</span>
                {first !== last && <span>{stamp(last)}</span>}
              </div>
            </div>
          ) : null}
          <ul className="max-h-52 space-y-1 overflow-y-auto p-1" aria-label="Simulator executions">
            {entries.map(({ fill, point }, i) => (
              <li key={point ? fill.id : "invalid-" + i}>
                {point ? (
                  <button
                    type="button"
                    aria-pressed={active?.fill.id === fill.id}
                    onClick={() => setChosen(fill.id)}
                    className="flex min-h-11 w-full cursor-pointer flex-wrap items-center justify-between gap-2 rounded px-2 text-left hover:bg-surface-raised focus-visible:outline-2 focus-visible:outline-cyan aria-pressed:bg-surface-raised"
                  >
                    <span className={fill.side === "buy" ? "text-accent" : "text-status-down"}>
                      {fill.side === "buy" ? "▲ Buy" : "▼ Sell"}
                    </span>
                    <span>
                      {units(fill.quantity)} @ {priceLabel(point.price)}
                    </span>
                    <span className="text-muted">{stamp(point.time)}</span>
                  </button>
                ) : (
                  <span className="text-status-unknown">
                    {fill.side.toUpperCase()} · Incomplete or conflicting fill, left off the plot.
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
