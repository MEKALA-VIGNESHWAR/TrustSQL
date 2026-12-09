/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ["class"],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          '"Inter Variable"',
          "system-ui",
          "-apple-system",
          '"Segoe UI"',
          "Roboto",
          '"Noto Sans Telugu"',
          '"Noto Sans Devanagari"',
          "sans-serif",
        ],
        mono: [
          '"JetBrains Mono"',
          "ui-monospace",
          "SFMono-Regular",
          "monospace",
        ],
      },
      fontSize: {
        caption: ["12px", { lineHeight: "16px" }],
        small: ["13px", { lineHeight: "20px" }],
        body: ["14px", { lineHeight: "22px" }],
        lead: ["16px", { lineHeight: "24px" }],
        h3: ["18px", { lineHeight: "26px" }],
        h2: ["22px", { lineHeight: "30px" }],
        h1: ["28px", { lineHeight: "36px" }],
        kpi: ["36px", { lineHeight: "40px", letterSpacing: "-0.02em" }],
      },
      colors: {
        /* Exact design tokens */
        bg: "var(--bg)",
        surface: "var(--surface)",
        "surface-2": "var(--surface-2)",
        border: "var(--border)",
        text: "var(--text)",
        "text-muted": "var(--text-muted)",
        primary: {
          DEFAULT: "var(--primary)",
          hover: "var(--primary-hover)",
          soft: "var(--primary-soft)",
          foreground: "var(--on-primary)",
        },
        "on-primary": "var(--on-primary)",
        accent: {
          DEFAULT: "var(--accent)",
          foreground: "var(--on-primary)",
        },
        success: {
          DEFAULT: "var(--success)",
          soft: "var(--success-soft)",
        },
        warning: {
          DEFAULT: "var(--warning)",
          soft: "var(--warning-soft)",
        },
        danger: {
          DEFAULT: "var(--danger)",
          soft: "var(--danger-soft)",
        },
        info: {
          DEFAULT: "var(--info)",
          soft: "var(--info-soft)",
        },

        /* Compatibility bridge for existing components until U2/U3 */
        input: "var(--border)",
        ring: "var(--primary)",
        background: "var(--bg)",
        foreground: "var(--text)",
        canvas: "var(--bg)",
        card: {
          DEFAULT: "var(--surface)",
          foreground: "var(--text)",
        },
        elevated: {
          DEFAULT: "var(--surface)",
        },
        secondary: {
          DEFAULT: "var(--surface-2)",
          foreground: "var(--text)",
        },
        muted: {
          DEFAULT: "var(--surface-2)",
          foreground: "var(--text-muted)",
        },
        forest: {
          DEFAULT: "hsl(var(--forest))",
          hover: "hsl(var(--forest-hover))",
          foreground: "hsl(var(--forest-foreground))",
        },
        mint: {
          DEFAULT: "var(--accent)",
          pale: "var(--primary-soft)",
        },
      },
      borderRadius: {
        sm: "8px",
        md: "8px",
        lg: "12px",
        xl: "16px",
        full: "9999px",
      },
      boxShadow: {
        card: "none",
        elevated: "none",
        drawer: "var(--shadow-drawer)",
      },
      transitionDuration: {
        fast: "120ms",
        normal: "180ms",
      },
      spacing: {
        rail: "var(--rail-width)",
      },
    },
  },
  plugins: [],
};
