/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#132238",
        canvas: "#f4f7fb",
        teal: "#1d8f82",
        amber: "#d58c2f",
        coral: "#d56767",
      },
      boxShadow: {
        soft: "0 18px 50px rgba(19,34,56,0.08)",
      },
    },
  },
  plugins: [],
};
