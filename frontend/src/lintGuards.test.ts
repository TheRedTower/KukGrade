import { ESLint } from "eslint";
import { beforeAll, describe, expect, it } from "vitest";

// The tests run from the frontend folder, where eslint.config.js is.
const eslint = new ESLint({ cwd: process.cwd() });
// The typed guards need a file TypeScript knows; lintText lints the given text in its place.
const SCREEN = "src/ImportChecks.tsx";

async function flagged(code: string, file = SCREEN): Promise<string[]> {
  const [result] = await eslint.lintText(code, { filePath: file });
  const broken = result.messages.find((m) => m.fatal);
  if (broken) throw new Error(broken.message);
  return result.messages.map((m) => m.message);
}

// The first typed lint builds the TypeScript program, which takes longer than one test is given.
beforeAll(() => flagged("export {};"), 60_000);

const ASK = "A rule is a served field (can_*); a display fact is a helper in src/statusFacts.ts.";
const DISPLAY = "Show the *_display label, not the code.";
// The screens' types come from the generated contract, as a real screen's do.
const CONTRACT = 'import type { components } from "./api/schema";\ntype S = components["schemas"];\n';

describe("G4: screens ask the server", () => {
  it.each([
    ["plain", 'export const a = (x: S["GradingSession"]) => x.status === "LOCKED";'],
    ["not equal", 'export const a = (x: S["HistoricalPerson"]) => x.state !== "LINKED";'],
    ["optional chain", 'export const a = (x?: S["CandidateAssessment"]) => x?.status === "COMPLETED";'],
    ["literal first", 'export const a = (x: S["CandidateAssessmentItem"]) => "MET" === x.result;'],
    ["loose equal", 'export const a = (x: S["GradingSession"]) => x.status == "OPEN";'],
    ["template literal", 'export const a = (x: S["GradingSession"]) => x.status === `OPEN`;'],
    ["any field name", 'export const a = (x: S["CandidateOutcome"]) => x.final_outcome === "CONDITIONAL";'],
    ["a variable", 'export const a = (x: S["GradingSession"]) => { const s = x.status; return s === "OPEN"; };'],
    ["destructured", 'export const a = ({ status }: S["GradingSession"]) => status === "OPEN";'],
    ["a typed parameter", 'export const a = (o: S["CandidateOutcomeOutcomeEnum"]) => o === "PASS";'],
    [
      "a state hook",
      'import { useState } from "react";\nexport function A() { const [o] = useState<S["CandidateOutcomeOutcomeEnum"]>("PASS"); return o === "FAIL"; }',
    ],
    [
      "a function's result",
      'declare function f(): S["GradingSession"]["status"];\nexport const a = () => f() === "OPEN";',
    ],
    ["a field that may be blank", 'export const a = (x: S["GradingCandidate"]) => x.withdrawal_reason === "OTHER";'],
    ["a cast", 'export const a = (x: S["GradingSession"]) => (x.status as string) === "OPEN";'],
    [
      "a named set",
      'const OPEN = new Set(["OPEN", "LOCKED"]);\nexport const a = (x: S["GradingSession"]) => OPEN.has(x.status);',
    ],
    [
      "an imported list",
      'import { SESSION_STAGES } from "./statusFacts";\nexport const a = (x: S["GradingSession"]) => SESSION_STAGES.includes(x.status as never);',
    ],
    ["a named code", 'const OPEN = "OPEN";\nexport const a = (x: S["GradingSession"]) => x.status === OPEN;'],
    [
      "a code from a list",
      'export const a = (x: S["GradingSession"]) => (["OPEN", "LOCKED"] as const).some((s) => s === x.status);',
    ],
    [
      "a read-only set",
      'const OPEN: ReadonlySet<string> = new Set(["OPEN"]);\nexport const a = (x: S["GradingSession"]) => OPEN.has(x.status);',
    ],
    [
      "an optional list",
      'export const a = (x: S["GradingSession"], xs?: ("OPEN" | "LOCKED")[]) => xs?.includes(x.status as never);',
    ],
    [
      "a prop typed with some of the codes",
      'export const a = ({ status }: { status: Exclude<S["GradingSessionStatusEnum"], "CANCELLED"> }) => status === "OPEN";',
    ],
    [
      "a field of props typed with some of the codes",
      'export function A(props: { status: Exclude<S["GradingSessionStatusEnum"], "CANCELLED"> }) { return props.status === "OPEN"; }',
    ],
    [
      "props typed by their component",
      'import type { FC } from "react";\nexport const A: FC<{ status: Exclude<S["GradingSessionStatusEnum"], "CANCELLED"> }> = ({ status }) => <p>{status === "OPEN" ? "a" : "b"}</p>;',
    ],
    ["includes", 'export const a = (x: S["GradingSession"]) => ["OPEN", "LOCKED"].includes(x.status);'],
    [
      "switch",
      'export function a(x: S["GradingSession"]) { switch (x.status) { case "OPEN": return 1; default: return 0; } }',
    ],
  ])("catches a served status compared with its value in a screen (%s)", async (_form, code) => {
    expect(await flagged(CONTRACT + code)).toContain(ASK);
  });

  it("keeps a display module showing words", async () => {
    expect(
      await flagged(
        CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{x.status}</p>;',
        "src/StatusBadge.tsx",
      ),
    ).toContain(DISPLAY);
  });

  it("lets two served statuses be compared, and a served list be read for what it allows", async () => {
    expect(
      await flagged(
        CONTRACT + 'export const a = (x: S["GradingSession"], y: S["GradingSession"]) => x.status === y.status;',
      ),
    ).toEqual([]);
  });

  it("lets a display module compare, and a screen compare its own words", async () => {
    expect(
      await flagged(
        CONTRACT + 'export const a = (x: S["GradingSession"]) => x.status === "LOCKED";',
        "src/statusFacts.ts",
      ),
    ).toEqual([]);
    // A screen's own type, though its field shares a served field's name.
    expect(await flagged('export const a = (x: { action: "DELETE" | "OPEN" }) => x.action === "DELETE";')).toEqual([]);
    expect(await flagged('export const a = (x: { status: string }) => x.status === "LOCKED";')).toEqual([]);
  });

  it("keeps the query-key guard in screens and display modules", async () => {
    const code = 'export const q = { queryKey: ["students"] };';
    expect(await flagged(code)).toContain("Name the key in src/queryKeys.ts and use it from there.");
    expect(await flagged(code, "src/statusFacts.ts")).toContain(
      "Name the key in src/queryKeys.ts and use it from there.",
    );
  });
});

describe("G5: copy shows words", () => {
  it.each([
    [
      "export const a = () => <p>Failed to save the student.</p>;",
      'Say what went wrong in plain words, not "Failed to".',
    ],
    ['export const a = () => "Failed to save";', 'Say what went wrong in plain words, not "Failed to".'],
    ["export const a = () => <p>Saving...</p>;", "Use the ellipsis character (…), not three dots."],
    ['export const a = () => "Saving...";', "Use the ellipsis character (…), not three dots."],
    ["export const a = () => <p>Status: NOT_STARTED</p>;", "Show words, not a code."],
    [CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{x.status}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (x?: S["GradingSession"]) => <p>{x?.status}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (x: S["GradingSession"]) => <>{x.status}</>;', DISPLAY],
    [CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{`Now ${x.status}`}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{x.status ?? "-"}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{x.status.toLowerCase()}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (x?: S["GradingSession"]) => <p>{x?.status.toLowerCase()}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{x.status.split("_").join(" ")}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{"Now " + x.status}</p>;', DISPLAY],
    [CONTRACT + 'export const a = (xs: S["GradingSession"]["status"][]) => <p>{xs}</p>;', DISPLAY],
    [
      CONTRACT + 'export const a = (x: S["GradingSession"]) => { const t = `Now ${x.status}`; return <p>{t}</p>; };',
      DISPLAY,
    ],
    [
      CONTRACT +
        'export const a = (x: S["GradingSession"]) => <p>{[x.name, x.status].filter(Boolean).join(" · ")}</p>;',
      DISPLAY,
    ],
    [
      CONTRACT +
        'export const a = (x: S["HistoricalPerson"]) => <p>{x.decisions.map((d) => d.toLowerCase()).join(", ")}</p>;',
      DISPLAY,
    ],
    [
      CONTRACT + 'export const a = (xs: S["GradingSession"][]) => <p>{xs.map((x) => x.status).join(", ")}</p>;',
      DISPLAY,
    ],
    [CONTRACT + 'export const a = (x: S["GradingSession"], y: boolean) => <p>{y ? x.status : ""}</p>;', DISPLAY],
  ])("catches %s", async (code, message) => {
    expect(await flagged(code)).toContain(message);
  });

  it("lets a code be tested, or a list of codes drawn as elements", async () => {
    expect(
      await flagged(
        CONTRACT +
          'const L = new Map<S["GradingSessionStatusEnum"], string>();\nexport const a = (x: S["GradingSession"]) => <p>{L.get(x.status)}</p>;',
      ),
    ).toEqual([]);
    expect(
      await flagged(
        CONTRACT +
          "const L: Record<string, string> = {};\nconst label = (d: string) => L[d];\n" +
          'export const a = (x: S["HistoricalPerson"]) => <p>{x.decisions.map((d) => L[d]).join(", ")}{x.decisions.map(label).join(", ")}</p>;',
      ),
    ).toEqual([]);
    expect(
      await flagged(CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{x.status && <b>Open</b>}</p>;'),
    ).toEqual([]);
    expect(
      await flagged(
        CONTRACT +
          'export const a = (xs: S["GradingSession"]["status"][]) => <ul>{xs.map((s) => <li key={s}>x</li>)}</ul>;',
      ),
    ).toEqual([]);
  });

  it("lets a code travel as a prop, and plain words and WKSA through", async () => {
    expect(
      await flagged(CONTRACT + 'export const a = (x: S["GradingSession"]) => <b data-s={x.status}>Open</b>;'),
    ).toEqual([]);
    expect(await flagged(CONTRACT + 'export const a = (x: S["GradingSession"]) => <p>{x.status_display}</p>;')).toEqual(
      [],
    );
    expect(await flagged("export const a = () => <p>Search name or WKSA ID…</p>;")).toEqual([]);
  });
});
