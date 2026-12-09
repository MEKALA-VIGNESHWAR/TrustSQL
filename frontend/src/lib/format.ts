export interface WorkspaceFormatOptions {
  locale?: string;
  currency?: string;
}

const DEFAULT_LOCALE = "en-IN";
const DEFAULT_CURRENCY = "INR";

function isValidNumber(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * Format currency using workspace locale and currency (default en-IN / INR).
 * Example: 482500 -> "₹4,82,500"
 */
export function formatCurrency(
  value: number | null | undefined,
  options?: WorkspaceFormatOptions & { maximumFractionDigits?: number }
): string {
  if (!isValidNumber(value)) {
    return "—";
  }
  const locale = options?.locale ?? DEFAULT_LOCALE;
  const currency = options?.currency ?? DEFAULT_CURRENCY;
  const hasDecimals = Math.abs(value % 1) > 1e-6;
  const maxDigits = options?.maximumFractionDigits ?? (hasDecimals ? 2 : 0);

  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    minimumFractionDigits: hasDecimals && maxDigits >= 2 ? 2 : 0,
    maximumFractionDigits: maxDigits,
  }).format(value);
}

/**
 * Compact axis formatter using Indian numbering (L = Lakh, Cr = Crore) when locale is en-IN,
 * and standard Intl compact notation for other locales.
 */
export function formatCompactCurrency(
  value: number | null | undefined,
  options?: WorkspaceFormatOptions
): string {
  if (!isValidNumber(value)) {
    return "—";
  }
  const locale = options?.locale ?? DEFAULT_LOCALE;
  const currency = options?.currency ?? DEFAULT_CURRENCY;

  if (locale.startsWith("en-IN")) {
    const sign = value < 0 ? "-" : "";
    const abs = Math.abs(value);
    const symbol = currency === "INR" ? "₹" : `${currency} `;
    if (abs >= 1e7) {
      const cr = abs / 1e7;
      const str = Number.isInteger(cr) ? String(cr) : cr.toFixed(2).replace(/\.?0+$/, "");
      return `${sign}${symbol}${str}Cr`;
    }
    if (abs >= 1e5) {
      const l = abs / 1e5;
      const str = Number.isInteger(l) ? String(l) : l.toFixed(2).replace(/\.?0+$/, "");
      return `${sign}${symbol}${str}L`;
    }
    if (abs >= 1e3) {
      const k = abs / 1e3;
      const str = Number.isInteger(k) ? String(k) : k.toFixed(1).replace(/\.0$/, "");
      return `${sign}${symbol}${str}K`;
    }
    return `${sign}${symbol}${Math.round(abs)}`;
  }

  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency,
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
}

/** Format a plain numeric value using workspace locale grouping. */
export function formatNumber(
  value: number | null | undefined,
  options?: { locale?: string; maximumFractionDigits?: number }
): string {
  if (!isValidNumber(value)) {
    return "—";
  }
  return new Intl.NumberFormat(options?.locale ?? DEFAULT_LOCALE, {
    maximumFractionDigits: options?.maximumFractionDigits ?? 2,
  }).format(value);
}

/** Compact number formatter for chart axes (L / Cr in en-IN). */
export function formatCompactNumber(
  value: number | null | undefined,
  locale = DEFAULT_LOCALE
): string {
  if (!isValidNumber(value)) {
    return "—";
  }
  if (locale.startsWith("en-IN")) {
    const sign = value < 0 ? "-" : "";
    const abs = Math.abs(value);
    if (abs >= 1e7) {
      const cr = abs / 1e7;
      return `${sign}${cr.toFixed(2).replace(/\.?0+$/, "")}Cr`;
    }
    if (abs >= 1e5) {
      const l = abs / 1e5;
      return `${sign}${l.toFixed(2).replace(/\.?0+$/, "")}L`;
    }
    if (abs >= 1e3) {
      const k = abs / 1e3;
      return `${sign}${k.toFixed(1).replace(/\.0$/, "")}K`;
    }
    return `${sign}${Math.round(abs)}`;
  }
  return new Intl.NumberFormat(locale, {
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(value);
}

/** Format a 0..1 ratio (or 0..100 percent) into a rounded percentage string. */
export function formatPercent(
  ratio: number | null | undefined,
  options?: { locale?: string; maximumFractionDigits?: number }
): string {
  if (!isValidNumber(ratio)) {
    return "—";
  }
  return new Intl.NumberFormat(options?.locale ?? DEFAULT_LOCALE, {
    style: "percent",
    maximumFractionDigits: options?.maximumFractionDigits ?? 0,
  }).format(ratio);
}

/** Format an ISO date string or Date instance using workspace locale. */
export function formatDate(
  input: string | number | Date | null | undefined,
  locale = DEFAULT_LOCALE
): string {
  if (input === null || input === undefined || input === "") {
    return "—";
  }
  const date = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return new Intl.DateTimeFormat(locale, {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

/** Format a date and time using workspace locale. */
export function formatDateTime(
  input: string | number | Date | null | undefined,
  locale = DEFAULT_LOCALE
): string {
  if (input === null || input === undefined || input === "") {
    return "—";
  }
  const date = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return new Intl.DateTimeFormat(locale, {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

/** Format execution duration from milliseconds into ms or s. */
export function formatDurationMs(ms: number | null | undefined): string {
  if (!isValidNumber(ms) || ms < 0) {
    return "—";
  }
  if (ms < 1000) {
    return `${Math.round(ms)} ms`;
  }
  return `${(ms / 1000).toFixed(1)} s`;
}
