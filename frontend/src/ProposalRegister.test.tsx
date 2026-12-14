import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CandidateOutcome, OutcomeProposal } from "./api";
import { ProposalRegister } from "./ProposalRegister";

const entry = (id: number, proposed_outcome: "PASS" | "FAIL", display: string): OutcomeProposal => ({
  id,
  proposed_outcome,
  proposed_outcome_display: display,
  proposed_by_name: "Unnamed account",
  proposed_at: "2026-12-11T19:40:00Z",
  proposal_notes: "",
  is_mine: false,
});

describe("ProposalRegister", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lists two entries that share a name and a time as two", () => {
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const outcome = {
      proposals: [entry(1, "PASS", "Pass"), entry(2, "FAIL", "Fail")],
      proposals_disagree: true,
    } as CandidateOutcome;

    render(<ProposalRegister outcome={outcome} />);

    expect(within(screen.getByRole("list", { name: "Proposals" })).getAllByRole("listitem")).toHaveLength(2);
    expect(errors.mock.calls.flat().join(" ")).not.toContain("same key");
  });
});
