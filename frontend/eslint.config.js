import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

import servedCodes from "./eslint-rules/servedCodes.js";

// Every query and mutation is named in src/queryKeys.ts, so a screen that
// reads a list and one that changes it agree on what it is called.
const QUERY_KEYS = [
  {
    selector:
      ":matches(Property[key.name=/^(queryKey|mutationKey)$/], CallExpression[callee.property.name=/^(get|set)Quer(y|ies)(Data|Defaults)$/]) > ArrayExpression",
    message: "Name the key in src/queryKeys.ts and use it from there.",
  },
];

// G5, copy shows words (review checklist 13).
const COPY_SHOWS_WORDS = [
  {
    selector:
      ":matches(JSXText[value=/Failed to/], Literal[value=/^Failed to/], TemplateElement[value.raw=/^Failed to/])",
    message: 'Say what went wrong in plain words, not "Failed to".',
  },
  {
    selector:
      ":matches(JSXText[value=/\\.\\.\\./], Literal[value=/\\.\\.\\./], TemplateElement[value.raw=/\\.\\.\\./])",
    message: "Use the ellipsis character (…), not three dots.",
  },
  { selector: "JSXText[value=/\\b[A-Z]+_[A-Z_]+\\b/]", message: "Show words, not a code." },
];

// The display modules: the facts and the badge, tone and next-step label maps,
// the only files that compare a served status with its value.
// appTestSupport.ts stands in for the server.
const DISPLAY_MODULES = [
  "src/statusFacts.ts",
  "src/StatusBadge.tsx",
  "src/badgeClass.ts",
  "src/sessionDetail.ts",
  "src/appTestSupport.ts",
];
const TESTS = ["src/**/*.test.{ts,tsx}"];

export default tseslint.config(
  { ignores: ["dist"] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      "react-hooks": reactHooks,
      "react-refresh": reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
    },
  },
  // One block per set of files: a later block's no-restricted-syntax replaces
  // an earlier one's, it does not add to it.
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: [...TESTS, "src/queryKeys.ts", ...DISPLAY_MODULES],
    rules: { "no-restricted-syntax": ["error", ...QUERY_KEYS, ...COPY_SHOWS_WORDS] },
  },
  {
    files: ["src/queryKeys.ts"],
    rules: { "no-restricted-syntax": ["error", ...COPY_SHOWS_WORDS] },
  },
  // G4, screens ask the server (docs/development.md, review checklist 2), and
  // G5's codes shown as text: what is a served code is TypeScript's answer
  // (eslint-rules/servedCodes.js), so a new field is guarded the day `make
  // types` adds it. They read types, so only the files they cover pay for it.
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: TESTS,
    languageOptions: { parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname } },
    plugins: { kukgrade: servedCodes },
    rules: { "kukgrade/ask-the-server": "error", "kukgrade/show-words": "error" },
  },
  // A display module compares codes, but still shows words.
  { files: DISPLAY_MODULES, rules: { "kukgrade/ask-the-server": "off" } },
  {
    files: DISPLAY_MODULES,
    rules: { "no-restricted-syntax": ["error", ...QUERY_KEYS, ...COPY_SHOWS_WORDS] },
  },
);
