/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        "bg-app": "var(--bg-app)",
        surface: "var(--surface)",
        ink: "var(--ink)",
        "ink-muted": "var(--ink-muted)",
        accent: "var(--accent)",
        "accent-soft": "var(--accent-soft)",
        border: "var(--border)",
        danger: "var(--danger)",
        success: "var(--success)",
      },
      boxShadow: { soft: "0 10px 30px rgba(11, 31, 58, .06)" },
    },
  },
  plugins: [],
};
