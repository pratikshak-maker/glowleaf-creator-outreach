/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        leaf: { 50: "#f1f6f1", 100: "#e1ecdf", 200: "#c3d9bf", 300: "#9cbf96", 400: "#73a16d", 500: "#55864f", 600: "#416b3d", 700: "#355533", 800: "#2c452b", 900: "#253a25" },
        cream: { 50: "#fbfaf6", 100: "#f6f3ec", 200: "#ebe6da" },
        ink: { 400: "#7c857e", 500: "#5d665f", 700: "#334036", 900: "#1c2620" },
      },
      fontFamily: { sans: ["Inter", "ui-sans-serif", "system-ui", "Segoe UI", "sans-serif"] },
      boxShadow: { card: "0 1px 2px rgba(28,38,32,.04), 0 1px 3px rgba(28,38,32,.06)" },
    },
  },
  plugins: [],
};
