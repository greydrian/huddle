import js from "@eslint/js";
import globals from "globals";

// The files in app/static/js are plain browser scripts, not modules.
export default [
  js.configs.recommended,
  {
    languageOptions: {
      sourceType: "script",
      globals: { ...globals.browser, htmx: "readonly", GridStack: "readonly" },
    },
    // `catch (err) { /* why it's fine */ }` is the pattern used here.
    rules: { "no-unused-vars": ["error", { caughtErrors: "none" }] },
  },
];
