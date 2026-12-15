import { describe, expect, it } from "vitest";

import { missingRequirements, outcomesLoaded, requirementsRequired, type StagedDecision } from "./adjudicationBoard";
import type { Choices } from "./api";

const outcomes: Choices["outcomes"] = [
  { value: "PASS", label: "Pass", requirements_required: false },
  { value: "CONDITIONAL", label: "Conditional", requirements_required: false },
  { value: "FAIL", label: "Fail", requirements_required: true },
];

const staged = (outcome: StagedDecision["outcome"], conditionalRequirements = ""): StagedDecision => ({
  outcome,
  notes: "",
  conditionalRequirements,
});

describe("requirements", () => {
  it("are asked for by the server's flag on the outcome, not by its name", () => {
    expect(requirementsRequired(outcomes, "FAIL")).toBe(true);
    expect(requirementsRequired(outcomes, "CONDITIONAL")).toBe(false);
    expect(requirementsRequired(outcomes, null)).toBe(false);
  });

  it("are not asked for before the outcomes have loaded, and nothing is recorded until then", () => {
    expect(requirementsRequired([], "CONDITIONAL")).toBe(false);
    expect(missingRequirements([], staged("CONDITIONAL"))).toBe(false);
    expect(outcomesLoaded([])).toBe(false);
    expect(outcomesLoaded(outcomes)).toBe(true);
  });

  it("are missing only where the outcome needs them and none are written", () => {
    expect(missingRequirements(outcomes, staged("FAIL"))).toBe(true);
    expect(missingRequirements(outcomes, staged("FAIL", "  Retest forms. "))).toBe(false);
    expect(missingRequirements(outcomes, staged("CONDITIONAL"))).toBe(false);
  });
});
