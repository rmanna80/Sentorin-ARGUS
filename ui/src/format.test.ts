import { describe, expect, it } from "vitest";
import { clock, fixed, niceRange, pct, runs, signed, MINUS } from "./format";

describe("signed changes", () => {
  it("keeps direction: 60 against 70 is −10", () => {
    expect(signed(60 - 70, 0)).toBe(MINUS + "10");
    expect(signed(60 - 70, 1)).toBe(MINUS + "10.0");
    expect(signed(5.17, 1)).toBe("+5.2");
  });
  it("never turns a missing value into a number", () => {
    for (const v of [null, undefined, NaN, Infinity]) {
      expect(signed(v as number, 1)).toBe("—");
      expect(fixed(v as number, 1)).toBe("—");
    }
    expect(pct(null)).toBe("—");
  });
  it("does not print a signed zero", () => {
    expect(signed(-0.0004, 3)).toBe("±0.000");
    expect(fixed(-0.0004, 3)).toBe("0.000");
    expect(signed(0, 1)).toBe("±0.0");
  });
});

describe("clock", () => {
  it("formats and clamps", () => {
    expect(clock(0)).toBe("00:00");
    expect(clock(125.9)).toBe("02:05");
    expect(clock(-3)).toBe("00:00");
    expect(clock(null)).toBe("--:--");
  });
});

describe("trace runs preserve gaps", () => {
  it("breaks on nulls and on time gaps", () => {
    const t = [0, 0.5, 1, 1.5, 2, 6, 6.5];
    const v = [1, 2, null, 4, 5, 6, 7];
    const r = runs(t, v, 1.2);
    expect(r.map((x) => x.map((p) => p[1]))).toEqual([[1, 2], [4, 5], [6, 7]]);
  });
  it("returns nothing for an all-missing series", () => {
    expect(runs([0, 1], [null, null], 1)).toEqual([]);
  });
});

describe("niceRange", () => {
  it("falls back when there is no data and includes the baseline", () => {
    expect(niceRange([null], [40, 120])).toEqual([40, 120]);
    const [lo, hi] = niceRange([70, 72], [40, 120], 60);
    expect(lo).toBeLessThan(60);
    expect(hi).toBeGreaterThan(72);
  });
});
