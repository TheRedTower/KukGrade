import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OutcomeBadge, ResultBadge, SessionStatusBadge, StudentStatusBadge } from "./StatusBadge";

describe("SessionStatusBadge", () => {
  it("shows the label the server sent, in the tone of its status", () => {
    render(<SessionStatusBadge status="LOCKED" label="Locked for decisions" />);
    expect(screen.getByText("Locked for decisions")).toHaveClass("badge");
    expect(screen.getByText("Locked for decisions")).toHaveAttribute("data-tone", "locked");
  });
});

describe("StudentStatusBadge", () => {
  it("shows the label the server sent, in the tone of its status", () => {
    render(<StudentStatusBadge status="LEFT" label="Left the club" />);
    expect(screen.getByText("Left the club")).toHaveClass("badge");
    expect(screen.getByText("Left the club")).toHaveAttribute("data-tone", "danger");
  });
});

describe("ResultBadge", () => {
  it("shows the served words in the tone of the result", () => {
    render(<ResultBadge result="FAIL">Not yet</ResultBadge>);
    expect(screen.getByText("Not yet").closest(".badge")).toHaveAttribute("data-tone", "danger");
  });

  it("draws a grading the student missed as neutral, whatever the result", () => {
    render(
      <ResultBadge result={null} absent>
        Did not attend
      </ResultBadge>,
    );
    expect(screen.getByText("Did not attend").closest(".badge")).toHaveAttribute("data-tone", "neutral");
  });

  it("reads a result KukGrade does not know as a caution", () => {
    render(<ResultBadge result={null}>Unresolved</ResultBadge>);
    expect(screen.getByText("Unresolved").closest(".badge")).toHaveAttribute("data-tone", "warning");
  });
});

describe("OutcomeBadge", () => {
  const proposal = (proposed_outcome: "PASS" | "FAIL", display: string) => ({
    id: proposed_outcome === "PASS" ? 1 : 2,
    proposed_outcome,
    proposed_outcome_display: display,
    proposed_by_name: "SBN Ann Example",
    proposed_at: "2026-12-11T19:40:00Z",
    proposal_notes: "",
    is_mine: false,
  });
  const outcome = {
    id: 1,
    candidate: 1,
    status: "PROPOSED" as const,
    status_display: "Proposed",
    proposals_disagree: true,
    my_proposal: null,
    final_outcome: null,
    final_outcome_display: null,
    decided_by_name: "",
    decided_at: null,
    decision_notes: "",
    conditional_requirements: "",
  };

  it("shows the most senior proposal, the first the server lists", () => {
    render(<OutcomeBadge outcome={{ ...outcome, proposals: [proposal("FAIL", "Fail"), proposal("PASS", "Pass")] }} />);
    expect(screen.getByText("Proposed: Fail").closest(".badge")).toHaveAttribute("data-tone", "danger");
  });

  it("flags instructors who disagree while the decision is open", () => {
    render(<OutcomeBadge outcome={{ ...outcome, proposals: [proposal("FAIL", "Fail"), proposal("PASS", "Pass")] }} />);
    expect(screen.getByText("Disagree")).toBeVisible();
  });

  it("drops the flag once the decision is recorded", () => {
    render(
      <OutcomeBadge
        outcome={{
          ...outcome,
          status: "FINALISED",
          status_display: "Finalised",
          final_outcome: "PASS",
          final_outcome_display: "Pass",
          proposals: [proposal("FAIL", "Fail"), proposal("PASS", "Pass")],
        }}
      />,
    );
    expect(screen.getByText("Finalised: Pass")).toBeVisible();
    expect(screen.queryByText("Disagree")).toBeNull();
  });

  it("says not proposed while the register is empty", () => {
    render(<OutcomeBadge outcome={{ ...outcome, proposals: [] }} />);
    expect(screen.getByText("Not proposed")).toBeVisible();
  });
});
