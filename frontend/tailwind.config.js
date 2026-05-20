/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      colors: {
        board: {
          light: "#e7bc70",
          DEFAULT: "#d59b4a",
          dark: "#a86c2a",
        },
        ink: "#1f2328",
        jade: "#2f6f73",
      },
      boxShadow: {
        board: "0 22px 55px rgba(55, 37, 16, 0.20)",
      },
    },
  },
  plugins: [],
};

