import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

// The tests run from the frontend folder, where eslint.config.js is.
const eslint = new ESLint({ cwd: process.cwd() });

async function flagged(code: string, file = "src/SomeScreen.tsx"): Promise<string[]> {
  const [result] = await eslint.lintText(code, { filePath: file });
  return result.messages.filter((m) => m.ruleId === "no-restricted-syntax").map((m) => m.message);
}

const ASK = "A rule is a served field (can_*); a display fact is a helper in src/statusFacts.ts.";

describe("G4: screens ask the server", () => {
  it.each([
    ["plain", 'export const a = (x: { status: string }) => x.status === "LOCKED";'],
    ["not equal", 'export const a = (x: { state: string }) => x.state !== "LINKED";'],
    ["optional chain", 'export const a = (x?: { status: string }) => x?.status === "COMPLETED";'],
    ["literal first", 'export const a = (x: { result: string }) => "MET" === x.result;'],
    ["bare name", 'export const a = (status: string) => status === "OPEN";'],
    ["loose equal", 'export const a = (x: { status: string }) => x.status == "OPEN";'],
    ["an outcome", 'export const a = (x: { final_outcome: string }) => x.final_outcome === "CONDITIONAL";'],
    [
      "switch",
      'export function a(x: { status: string }) { switch (x.status) { case "OPEN": return 1; default: return 0; } }',
    ],
  ])("catches a status compared with its value in a screen (%s)", async (_form, code) => {
    expect(await flagged(code)).toContain(ASK);
  });

  it("lets a display module compare, and a screen compare its own words", async () => {
    expect(
      await flagged('export const a = (x: { status: string }) => x.status === "LOCKED";', "src/statusFacts.ts"),
    ).toEqual([]);
    expect(await flagged('export const a = (x: { mode: string }) => x.mode === "EDIT";')).toEqual([]);
    expect(
      await flagged(
        'export function a(x: { kind: string }) { switch (x.kind) { case "session": return 1; default: return 0; } }',
      ),
    ).toEqual([]);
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
    ["export const a = (x: { status: string }) => <p>{x.status}</p>;", "Show the *_display label, not the code."],
    ["export const a = (x?: { status: string }) => <p>{x?.status}</p>;", "Show the *_display label, not the code."],
    ["export const a = (x: { status: string }) => <>{x.status}</>;", "Show the *_display label, not the code."],
  ])("catches %s", async (code, message) => {
    expect(await flagged(code)).toContain(message);
  });

  it("lets a code travel as a prop, and plain words and WKSA through", async () => {
    expect(await flagged("export const a = (x: { status: string }) => <b data-s={x.status}>Open</b>;")).toEqual([]);
    expect(await flagged("export const a = () => <p>Search name or WKSA ID…</p>;")).toEqual([]);
  });
});
