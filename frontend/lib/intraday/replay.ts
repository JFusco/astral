// Fixed, fictional USD session for the chart only. No account or quote input.
import { assets } from "../assets";

export type Bar = {
  start: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
};
export type Marker = {
  side: "buy" | "sell";
  time: number;
  price: number;
  quantity: number;
};
export const start = Date.UTC(2026, 0, 14, 14, 30);
export const minute = 60_000;
const moves = [
  -14, 7, -22, -9, 13, -6, 20, 9, -8, 26, 15, -5, 11, 7, -16, -8, 7, 19, 27, -10, 19, 9, -5, 4, 25, 9, -15,
  -9, 5, -18, -9, 17, -5, 14, 10, 5,
];

export function example(symbol: string) {
  const seed = assets.findIndex((asset) => asset.symbol === symbol);
  if (seed < 0) return null;
  let cents = 10_000 + seed * 317;
  const bars = moves.map((move, index): Bar => {
    const open = cents;
    const step = (index + 1) * (seed + 3);
    cents += move + (step % 13) - 6;
    return {
      start: start + index * 5 * minute,
      open: open / 100,
      high: (Math.max(open, cents) + 3 + (step % 9)) / 100,
      low: (Math.min(open, cents) - 4 - (step % 7)) / 100,
      close: cents / 100,
      volume: 1500 + ((step * 673) % 4300) + Math.abs(move) * 290,
    };
  });
  function marker(index: number, side: Marker["side"]): Marker {
    const bar = bars[index];
    return {
      time: bar.start + 2 * minute + 30_000,
      price: Math.round((bar.open + bar.close) * 50) / 100,
      side,
      quantity: 2,
    };
  }
  return { bars, markers: [marker(7, "buy"), marker(25, "sell")] };
}

export function candles(bars: Bar[], interval: 5 | 15): Bar[] {
  if (interval === 5) return bars;
  const result: Bar[] = [];
  for (let i = 0; i < bars.length; i += 3) {
    const group = bars.slice(i, i + 3);
    result.push({
      start: group[0].start,
      open: group[0].open,
      close: group[2].close,
      high: Math.max(...group.map((bar) => bar.high)),
      low: Math.min(...group.map((bar) => bar.low)),
      volume: group.reduce((total, bar) => total + bar.volume, 0),
    });
  }
  return result;
}

export function candleIndex(time: number, interval: 5 | 15) {
  return Math.floor((time - start) / (interval * minute));
}
