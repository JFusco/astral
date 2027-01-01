"use client";

import { memo, useState } from "react";
import { money, quantity, utc } from "@/lib/format";
import { candleIndex, candles, example, minute, start } from "@/lib/intraday/replay";
import { ui } from "@/lib/ui";
import { CandlePlot } from "./candle-plot";

const time = (ms: number) => utc(new Date(ms).toISOString());

export const ExampleReplay = memo(function ExampleReplay({ symbol }: { symbol: string }) {
  const session = example(symbol);
  const [interval, setIntervalMinutes] = useState<5 | 15>(5);
  const [cursor, setCursor] = useState(start + 179 * minute);
  if (!session) return null;
  const bars = candles(session.bars, interval);
  const index = candleIndex(cursor, interval);
  const bar = bars[index];
  const stats = [
    ["Open", money(bar.open)],
    ["High", money(bar.high)],
    ["Low", money(bar.low)],
    ["Close", money(bar.close)],
    ["Volume", quantity(bar.volume)],
  ];
  const fills = session.markers.filter((m) => candleIndex(m.time, interval) === index);
  const description = [
    time(bar.start),
    ...stats.map((s) => s.join(" ")),
    ...fills.map((m) => `Example ${m.side} at ${time(m.time)} for ${money(m.price)}`),
  ].join(", ");
  function select(next: number) {
    setCursor(bars[Math.max(0, Math.min(next, bars.length - 1))].start);
  }
  return (
    <section className={ui.panel} aria-label={`${symbol} intraday replay`}>
      <header className={ui.panelHeading}>
        <div>
          <h2 className={ui.sectionTitle}>{symbol} · Intraday replay</h2>
          <p className="mt-1 text-caption text-muted">Jan 14, 2026 · Fictional prices, volume and trades</p>
        </div>
        <div
          className="flex gap-1 rounded-lg border border-line p-1"
          role="group"
          aria-label="Candle interval"
        >
          {([5, 15] as const).map((length) => (
            <button
              type="button"
              key={length}
              aria-pressed={interval === length}
              className="min-h-9 min-w-16 cursor-pointer rounded px-3 text-caption text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-cyan aria-pressed:bg-surface-raised aria-pressed:text-cyan"
              onClick={() => setIntervalMinutes(length)}
            >
              {length} min
            </button>
          ))}
        </div>
      </header>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 px-5 pt-4 text-caption tabular-nums">
        <span className="text-cyan">{time(bar.start)}</span>
        {stats.map(([name, value]) => (
          <span key={name}>
            <span className="mr-1.5 text-muted">{name}</span>
            {value}
          </span>
        ))}
      </div>
      <div className="mx-5 mb-10 mt-9 pr-16">
        <div
          role="slider"
          tabIndex={0}
          aria-label={`${symbol} example candles, ${interval} minutes`}
          aria-valuemin={1}
          aria-valuemax={bars.length}
          aria-valuenow={index + 1}
          aria-valuetext={description}
          aria-describedby="candle-help"
          className="relative h-80 cursor-crosshair touch-manipulation focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-cyan md:h-96"
          onPointerMove={(event) => {
            if (event.pointerType !== "mouse") return;
            const bounds = event.currentTarget.getBoundingClientRect();
            select(Math.floor(((event.clientX - bounds.left) / bounds.width) * bars.length));
          }}
          onClick={(event) => {
            const bounds = event.currentTarget.getBoundingClientRect();
            select(Math.floor(((event.clientX - bounds.left) / bounds.width) * bars.length));
          }}
          onKeyDown={(event) => {
            const keys = new Map([
              ["ArrowLeft", index - 1],
              ["ArrowDown", index - 1],
              ["ArrowRight", index + 1],
              ["ArrowUp", index + 1],
              ["Home", 0],
              ["End", bars.length - 1],
            ]);
            const next = keys.get(event.key);
            if (next !== undefined) {
              event.preventDefault();
              select(next);
            }
          }}
        >
          <CandlePlot bars={bars} markers={session.markers} selected={index} />
        </div>
      </div>
      <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3">
        <div className="flex flex-wrap gap-2">
          {session.markers.map((m) => (
            <button
              key={m.time}
              type="button"
              className={ui.button + " flex-wrap aria-pressed:border-cyan/70"}
              onClick={() => setCursor(m.time)}
              aria-pressed={candleIndex(m.time, interval) === index}
            >
              <strong className={m.side === "buy" ? "text-accent" : "text-status-down"}>
                {m.side === "buy" ? "▲ Buy" : "▼ Sell"}
              </strong>
              <span className="sr-only">example</span>
              {time(m.time)} · {quantity(m.quantity)} @ {money(m.price)}
            </button>
          ))}
        </div>
        <p className="text-caption text-muted" id="candle-help">
          Hover, tap or use arrow keys to inspect a candle.
        </p>
      </footer>
    </section>
  );
});
