import { money, utc } from "@/lib/format";
import { minute, start, type Bar, type Marker } from "@/lib/intraday/replay";

type Props = {
  bars: Bar[];
  markers: Marker[];
  selected: number;
};

export function CandlePlot({ bars, markers, selected }: Props) {
  const low = Math.min(...bars.map((bar) => bar.low));
  const high = Math.max(...bars.map((bar) => bar.high));
  const peak = Math.max(...bars.map((bar) => bar.volume));
  const y = (price: number) => 16 + ((high - price) / (high - low)) * 68;
  const step = 100 / bars.length;
  const width = step * 0.62;
  const ticks = [0, 1, 2, 3, 4];
  return (
    <div
      className="pointer-events-none absolute inset-0 select-none text-xxs tabular-nums text-muted"
      aria-hidden="true"
    >
      <div className="absolute inset-x-0 top-0 bottom-1/4">
        {ticks.map((n) => {
          const value = high - ((high - low) * n) / 4;
          return (
            <div
              key={n}
              className="absolute w-full border-t border-dashed border-line"
              style={{ top: y(value) + "%" }}
            >
              <span className="absolute -right-16 w-16 -translate-y-1/2 text-right text-caption">
                {money(value)}
              </span>
            </div>
          );
        })}
        <span className="absolute left-0 -top-5 tracking-widest text-violet">SIMULATOR EXAMPLE</span>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 size-full">
          {bars.map((bar, i) => {
            const x = (i + 0.5) * step;
            const up = bar.close >= bar.open;
            return (
              <g key={bar.start} className={up ? "text-cyan" : "text-status-down"}>
                <line
                  x1={x}
                  x2={x}
                  y1={y(bar.high)}
                  y2={y(bar.low)}
                  vectorEffect="non-scaling-stroke"
                  stroke="currentColor"
                  strokeWidth="1.25"
                />
                <rect
                  x={x - width / 2}
                  y={y(Math.max(bar.open, bar.close))}
                  width={width}
                  height={Math.max(0.6, Math.abs(y(bar.open) - y(bar.close)))}
                  fill={up ? "var(--color-surface)" : "currentColor"}
                  vectorEffect="non-scaling-stroke"
                  stroke="currentColor"
                  strokeWidth="1.4"
                />
              </g>
            );
          })}
        </svg>
        {markers.map((mark) => {
          const buy = mark.side === "buy";
          return (
            <div
              key={mark.time}
              className={`absolute ${buy ? "text-accent" : "text-status-down"}`}
              style={{ left: ((mark.time - start) / (180 * minute)) * 100 + "%", top: y(mark.price) + "%" }}
            >
              <span className="absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-current ring-2 ring-app" />
              <span className={`absolute h-6 border-l border-current ${buy ? "top-1" : "bottom-1"}`} />
              <b
                className={`absolute -translate-x-1/2 whitespace-nowrap rounded border border-current bg-app px-1.5 py-0.5 tracking-wider ${buy ? "top-7" : "bottom-7"}`}
              >
                {buy ? "▲ BUY" : "▼ SELL"}
              </b>
            </div>
          );
        })}
      </div>
      <div className="absolute inset-x-0 bottom-0 h-1/4 border-t border-line">
        <span className="absolute top-1 -right-16 w-16 text-right">VOLUME</span>
        {bars.map((bar, i) => (
          <span
            key={bar.start}
            className={`absolute bottom-0 ${bar.close >= bar.open ? "bg-cyan/65" : "bg-status-down/65"}`}
            style={{
              left: step * i + (step - width) / 2 + "%",
              width: width + "%",
              height: (bar.volume / peak) * 82 + "%",
            }}
          />
        ))}
      </div>
      {ticks.map((n) => (
        <div key={n} className="absolute inset-y-0 border-l border-line/40" style={{ left: n * 25 + "%" }}>
          <span
            className={`absolute -bottom-6 text-caption ${n % 2 ? "hidden sm:block" : ""} ${n === 0 ? "" : "-translate-x-1/2"}`}
          >
            {utc(new Date(start + 45 * n * minute).toISOString()).slice(0, 5)}
          </span>
        </div>
      ))}
      <span className="absolute -right-16 -bottom-6">UTC</span>
      <span
        className="absolute inset-y-0 border-x border-cyan/50 bg-cyan/10"
        style={{ left: selected * step + "%", width: step + "%" }}
      />
    </div>
  );
}
