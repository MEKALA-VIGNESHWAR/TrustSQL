import { afterEach, describe, expect, it } from "vitest";
import {
  applyThemeMode,
  getStoredThemeMode,
  resolveIsDark,
  THEME_STORAGE_KEY,
} from "@/lib/theme";

declare const __TOKENS_CSS__: string;
const TOKENS_CSS = __TOKENS_CSS__;

type TokenMap = Record<string, string>;

function parseBlock(css: string, selector: ":root" | ".dark"): TokenMap {
  const escaped = selector.replace(".", "\\.");
  const match = css.match(new RegExp(`${escaped}\\s*\\{([\\s\\S]*?)\\}`, "m"));
  if (!match) {
    throw new Error(`Missing ${selector} block in tokens.css`);
  }
  const tokens: TokenMap = {};
  const varRegex = /--([a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})\s*;/g;
  for (const m of match[1].matchAll(varRegex)) {
    tokens[m[1]] = m[2].toLowerCase();
  }
  return tokens;
}

function relativeLuminance(hex: string): number {
  const rgb = [
    parseInt(hex.slice(1, 3), 16) / 255,
    parseInt(hex.slice(3, 5), 16) / 255,
    parseInt(hex.slice(5, 7), 16) / 255,
  ].map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
}

function contrastRatio(fg: string, bg: string): number {
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

describe("Design tokens & WCAG 2.2 AA contrast", () => {
  const light = parseBlock(TOKENS_CSS, ":root");
  const dark = parseBlock(TOKENS_CSS, ".dark");

  it("defines all required light and dark color tokens", () => {
    const required = [
      "bg",
      "surface",
      "surface-2",
      "border",
      "text",
      "text-muted",
      "primary",
      "primary-hover",
      "primary-soft",
      "on-primary",
      "accent",
      "success",
      "success-soft",
      "warning",
      "warning-soft",
      "danger",
      "danger-soft",
      "info",
      "info-soft",
    ];
    for (const key of required) {
      expect(light[key], `light --${key}`).toMatch(/^#[0-9a-f]{6}$/);
      expect(dark[key], `dark --${key}`).toMatch(/^#[0-9a-f]{6}$/);
    }
  });

  it("meets >= 4.5:1 contrast for all text pairs in light and dark modes", () => {
    const pairs = (t: TokenMap): [string, string, string][] => [
      ["text on bg", t["text"], t["bg"]],
      ["text on surface", t["text"], t["surface"]],
      ["text on surface-2", t["text"], t["surface-2"]],
      ["text-muted on bg", t["text-muted"], t["bg"]],
      ["text-muted on surface", t["text-muted"], t["surface"]],
      ["text-muted on surface-2", t["text-muted"], t["surface-2"]],
      ["on-primary on primary", t["on-primary"], t["primary"]],
      ["on-primary on primary-hover", t["on-primary"], t["primary-hover"]],
      ["primary on bg", t["primary"], t["bg"]],
      ["primary on surface", t["primary"], t["surface"]],
      ["primary on primary-soft", t["primary"], t["primary-soft"]],
      ["success on surface", t["success"], t["surface"]],
      ["success on success-soft", t["success"], t["success-soft"]],
      ["warning on surface", t["warning"], t["surface"]],
      ["warning on warning-soft", t["warning"], t["warning-soft"]],
      ["danger on surface", t["danger"], t["surface"]],
      ["danger on danger-soft", t["danger"], t["danger-soft"]],
      ["info on surface", t["info"], t["surface"]],
      ["info on info-soft", t["info"], t["info-soft"]],
    ];

    for (const [label, fg, bg] of pairs(light)) {
      expect(
        contrastRatio(fg, bg),
        `light ${label} (${fg} on ${bg})`
      ).toBeGreaterThanOrEqual(4.5);
    }
    for (const [label, fg, bg] of pairs(dark)) {
      expect(
        contrastRatio(fg, bg),
        `dark ${label} (${fg} on ${bg})`
      ).toBeGreaterThanOrEqual(4.5);
    }
  });

  it("meets >= 3:1 contrast for icon and accent pairs in light and dark modes", () => {
    const iconPairs = (t: TokenMap): [string, string, string][] => [
      ["accent on bg", t["accent"], t["bg"]],
      ["accent on surface", t["accent"], t["surface"]],
      ["primary on surface-2", t["primary"], t["surface-2"]],
      ["text-muted icon on bg", t["text-muted"], t["bg"]],
    ];

    for (const [label, fg, bg] of iconPairs(light)) {
      expect(
        contrastRatio(fg, bg),
        `light ${label}`
      ).toBeGreaterThanOrEqual(3);
    }
    for (const [label, fg, bg] of iconPairs(dark)) {
      expect(
        contrastRatio(fg, bg),
        `dark ${label}`
      ).toBeGreaterThanOrEqual(3);
    }
  });
});

describe("Theme mode persistence", () => {
  afterEach(() => {
    document.documentElement.classList.remove("dark");
    if (typeof window.localStorage?.clear === "function") {
      window.localStorage.clear();
    }
  });

  it("applies light and dark classes and persists preference", () => {
    expect(getStoredThemeMode()).toBe("system");
    expect(resolveIsDark("dark")).toBe(true);
    expect(resolveIsDark("light")).toBe(false);

    applyThemeMode("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    if (typeof window.localStorage?.getItem === "function") {
      expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    }

    applyThemeMode("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });
});
