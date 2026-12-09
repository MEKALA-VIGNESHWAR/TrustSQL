import { describe, expect, it } from "vitest";
import {
  formatCompactCurrency,
  formatCompactNumber,
  formatCurrency,
  formatDate,
  formatDateTime,
  formatDurationMs,
  formatNumber,
  formatPercent,
} from "@/lib/format";

describe("Workspace formatters (en-IN / INR)", () => {
  it("formats INR currency with Indian grouping", () => {
    expect(formatCurrency(482500)).toBe("₹4,82,500");
    expect(formatCurrency(1234.5)).toBe("₹1,234.50");
    expect(formatCurrency(0)).toBe("₹0");
    expect(formatCurrency(null)).toBe("—");
    expect(formatCurrency(Number.NaN)).toBe("—");
  });

  it("formats compact currency using L and Cr in en-IN", () => {
    expect(formatCompactCurrency(150000)).toBe("₹1.5L");
    expect(formatCompactCurrency(482500)).toBe("₹4.83L");
    expect(formatCompactCurrency(12500000)).toBe("₹1.25Cr");
    expect(formatCompactCurrency(2500)).toBe("₹2.5K");
    expect(formatCompactCurrency(-500000)).toBe("-₹5L");
    expect(formatCompactCurrency(undefined)).toBe("—");
  });

  it("formats numbers and compact numbers", () => {
    expect(formatNumber(1234567)).toBe("12,34,567");
    expect(formatCompactNumber(250000)).toBe("2.5L");
    expect(formatCompactNumber(30000000)).toBe("3Cr");
    expect(formatNumber(null)).toBe("—");
  });

  it("formats percentages, dates, and durations safely", () => {
    expect(formatPercent(0.84)).toBe("84%");
    expect(formatPercent(null)).toBe("—");

    expect(formatDate("2026-03-15T10:30:00Z")).toMatch(/15\s+Mar\s+2026/);
    expect(formatDate("not-a-date")).toBe("—");
    expect(formatDate("")).toBe("—");
    expect(formatDateTime("2026-03-15T10:30:00Z")).toMatch(/2026/);

    expect(formatDurationMs(420)).toBe("420 ms");
    expect(formatDurationMs(1850)).toBe("1.9 s");
    expect(formatDurationMs(-5)).toBe("—");
  });
});
