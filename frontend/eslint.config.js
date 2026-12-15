import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

// Every query and mutation is named in src/queryKeys.ts, so a screen that
// reads a list and one that changes it agree on what it is called.
const QUERY_KEYS = [
  {
    selector:
      ":matches(Property[key.name=/^(queryKey|mutationKey)$/], CallExpression[callee.property.name=/^(get|set)Quer(y|ies)(Data|Defaults)$/]) > ArrayExpression",
    message: "Name the key in src/queryKeys.ts and use it from there.",
  },
];

// G4, screens ask the server (docs/development.md, review checklist 2): a
// served status is compared with its value only in a display module. A rule
// is a served field (can_*, marks_open, being_marked); a display fact is a
// named helper in src/statusFacts.ts.
// shortcut: fields are known by name, so a served code under another name (a
// check's `decision`, a choice's `value`) is not caught; key on the schema's
// enum types (type-aware lint) if one slips through.
const STATUS_FIELDS =
  "status|state|result|outcome|next_step|next_action|final_outcome|proposed_outcome|attendance_status|source|date_precision|registered|kind";
const CODE = "/^[A-Z][A-Z0-9_]+$/";
const named = (side) =>
  `:matches([${side}.property.name=/^(${STATUS_FIELDS})$/], [${side}.name=/^(${STATUS_FIELDS})$/], ` +
  `[${side}.expression.property.name=/^(${STATUS_FIELDS})$/])`;
const ASK_THE_SERVER = "A rule is a served field (can_*); a display fact is a helper in src/statusFacts.ts.";
const SCREENS_ASK_THE_SERVER = [
  { selector: `BinaryExpression[operator=/^[!=]==?$/][right.value=${CODE}]${named("left")}`, message: ASK_THE_SERVER },
  { selector: `BinaryExpression[operator=/^[!=]==?$/][left.value=${CODE}]${named("right")}`, message: ASK_THE_SERVER },
  {
    selector: `SwitchStatement${named("discriminant")}:has(SwitchCase > Literal[value=${CODE}])`,
    message: ASK_THE_SERVER,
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
  ...[
    `:matches(JSXElement, JSXFragment) > JSXExpressionContainer > MemberExpression[property.name=/^(${STATUS_FIELDS})$/]`,
    `:matches(JSXElement, JSXFragment) > JSXExpressionContainer > ChainExpression > MemberExpression[property.name=/^(${STATUS_FIELDS})$/]`,
  ].map((selector) => ({ selector, message: "Show the *_display label, not the code." })),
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
    rules: { "no-restricted-syntax": ["error", ...QUERY_KEYS, ...SCREENS_ASK_THE_SERVER, ...COPY_SHOWS_WORDS] },
  },
  {
    files: ["src/queryKeys.ts"],
    rules: { "no-restricted-syntax": ["error", ...SCREENS_ASK_THE_SERVER, ...COPY_SHOWS_WORDS] },
  },
  {
    files: DISPLAY_MODULES,
    rules: { "no-restricted-syntax": ["error", ...QUERY_KEYS, ...COPY_SHOWS_WORDS] },
  },
);
