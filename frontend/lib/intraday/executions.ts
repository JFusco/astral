import { z } from "zod";
import type { Fill } from "../contracts";

const timestamp = z.iso.datetime({ offset: true });
const positive = z
  .union([
    z.number(),
    z
      .string()
      .regex(/^\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/)
      .transform(Number),
  ])
  .pipe(z.number().finite().positive());

// The readback is a bounded window, never a full trade history. Keep every
// distinct execution, including equal-time partials. Never infer a pair.
export function recorded(fills: Fill[], symbol: string, serverTime: string) {
  const cutoff = timestamp.safeParse(serverTime).success ? Date.parse(serverTime) : NaN;
  const window = fills.slice(0, 30);
  const entries = window
    .filter((fill) => fill.symbol === symbol)
    .map((fill) => {
      const time = Date.parse(fill.at);
      const price = positive.safeParse(fill.price);
      const valid =
        timestamp.safeParse(fill.at).success &&
        time <= cutoff &&
        price.success &&
        positive.safeParse(fill.quantity).success &&
        fill.id.trim() &&
        window.filter((row) => row.id === fill.id).length === 1;
      return { fill, point: valid && price.success ? { time, price: price.data } : null };
    });
  return { entries, size: window.length };
}
