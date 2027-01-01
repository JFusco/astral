"use client";

import { assets } from "@/lib/assets";
import { useDashboard } from "../../provider";
import { useSelection } from "../selection";
import { ExampleReplay } from "./example-replay";
import { RecordedFills } from "./recorded-fills";

export function IntradayPanel() {
  const { selected, setSelected } = useSelection();
  const { snapshot } = useDashboard();
  const { state } = snapshot;
  if (state?.mode !== "simulator" || snapshot.seeded || !snapshot.connected || !state.connected)
    return null;
  return (
    <div className="mb-6 space-y-4">
      <div
        role="group"
        aria-label="Watchlist"
        className="grid grid-cols-4 items-center gap-2 sm:flex sm:flex-wrap"
      >
        <span className="col-span-full mr-2 text-caption font-medium text-muted">Watchlist</span>
        {assets.map(({ symbol }) => (
          <button
            type="button"
            key={symbol}
            aria-pressed={selected === symbol}
            className="min-h-10 cursor-pointer rounded-lg border border-line bg-surface px-1 text-caption font-medium text-muted hover:text-ink focus-visible:outline-2 focus-visible:outline-cyan aria-pressed:border-cyan/60 aria-pressed:bg-cyan/10 aria-pressed:text-cyan sm:min-w-14 sm:px-3"
            onClick={() => setSelected(symbol)}
          >
            {symbol}
          </button>
        ))}
      </div>
      <ExampleReplay key={selected} symbol={selected} />
      <RecordedFills
        key={"fills-" + selected}
        symbol={selected}
        fills={state.fills}
        serverTime={state.server_time}
      />
    </div>
  );
}
