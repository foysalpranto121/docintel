import { describe, expect, it } from "vitest";
import { confidenceLevel, formatMoney, formatMs, splitHighlights, validateFile } from "../lib/format";

describe("validateFile", () => {
  it("accepts supported types", () => {
    expect(validateFile({ name: "Invoice.PDF", size: 10 })).toBeNull();
    expect(validateFile({ name: "ledger.xlsx", size: 10 })).toBeNull();
  });
  it("rejects unsupported, empty and oversized files", () => {
    expect(validateFile({ name: "virus.exe", size: 10 })).toMatch(/Unsupported/);
    expect(validateFile({ name: "a.pdf", size: 0 })).toMatch(/empty/);
    expect(validateFile({ name: "a.pdf", size: 201 * 1024 * 1024 })).toMatch(/Larger/);
  });
});

describe("formatting", () => {
  it("formats money and missing values", () => {
    expect(formatMoney("1234.5", "USD")).toBe("USD 1,234.50");
    expect(formatMoney(null)).toBe("—");
  });
  it("formats durations", () => {
    expect(formatMs(850)).toBe("850 ms");
    expect(formatMs(2500)).toBe("2.5 s");
    expect(formatMs(125_000)).toBe("2m 5s");
  });
  it("maps confidence to levels", () => {
    expect(confidenceLevel(0.97)).toBe("high");
    expect(confidenceLevel(0.7)).toBe("medium");
    expect(confidenceLevel(0.2)).toBe("low");
    expect(confidenceLevel(undefined)).toBe("none");
  });
});

describe("splitHighlights", () => {
  it("splits highlight markers without producing HTML", () => {
    expect(splitHighlights("pay <<Acme>> now <<x>>")).toEqual([
      { text: "pay ", hit: false },
      { text: "Acme", hit: true },
      { text: " now ", hit: false },
      { text: "x", hit: true },
    ]);
    expect(splitHighlights("<script>alert(1)</script>")).toEqual([{ text: "<script>alert(1)</script>", hit: false }]);
  });
});
