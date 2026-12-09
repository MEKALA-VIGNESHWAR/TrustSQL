export type ThemeMode = "system" | "light" | "dark";

export const THEME_STORAGE_KEY = "trustsql-theme";

/** Read persisted theme preference; defaults to "system" when unset or invalid. */
export function getStoredThemeMode(): ThemeMode {
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (raw === "light" || raw === "dark" || raw === "system") {
      return raw;
    }
  } catch {
    // Ignore storage errors in restricted contexts
  }
  return "system";
}

/** Resolve whether dark mode should be active for a given ThemeMode. */
export function resolveIsDark(mode: ThemeMode): boolean {
  if (mode === "dark") {
    return true;
  }
  if (mode === "light") {
    return false;
  }
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  }
  return false;
}

/** Apply .dark class to <html> and persist the selected ThemeMode. */
export function applyThemeMode(mode: ThemeMode): boolean {
  const isDark = resolveIsDark(mode);
  if (typeof document !== "undefined") {
    document.documentElement.classList.toggle("dark", isDark);
  }
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode);
  } catch {
    // Ignore storage errors
  }
  return isDark;
}
