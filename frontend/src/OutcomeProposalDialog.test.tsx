import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";

import type { CandidateOutcome, GradingCandidate, OutcomeProposal } from "./api";
import { CHOICES } from "./appTestSupport";
import { OutcomeProposalDialog } from "./OutcomeProposalDialog";

vi.mock("./api", async () => {
  const actual = await vi.importActual<typeof import("./api")>("./api");
  return { ...actual, getChoices: async () => CHOICES };
});

const candidate = {
  id: 1,
  session: 10,
  student: 101,
  student_display_name: "Mia Ndlovu",
  student_first_name: "Mia",
  student_wksa_id: "123-4-001",
  from_rank: 2,
  from_rank_name: "Yellow Stripe",
  testing_for_rank: 3,
  testing_for_rank_name: "Yellow",
  age_band_display: "9-12",
  status: "COMPLETED",
  withdrawal_reason: "",
  withdrawal_reason_display: "",
  can_be_moved: false,
  can_be_removed: false,
  withdrawal_note: "",
} satisfies GradingCandidate;

let lastProposalId = 0;

function proposal(overrides: Partial<OutcomeProposal> = {}): OutcomeProposal {
  return {
    id: ++lastProposalId,
    proposed_outcome: "PASS",
    proposed_outcome_display: "Pass",
    proposed_by_name: "SBN Ann Example",
    proposed_at: "2026-12-11T19:40:00Z",
    proposal_notes: "",
    is_mine: false,
    ...overrides,
  };
}

function outcome(proposals: OutcomeProposal[], mine: OutcomeProposal | null): CandidateOutcome {
  return {
    id: 11,
    candidate: 1,
    status: "PROPOSED",
    status_display: "Proposed",
    proposals,
    proposals_disagree: new Set(proposals.map((entry) => entry.proposed_outcome)).size > 1,
    my_proposal: mine,
    final_outcome: null,
    final_outcome_display: null,
    decided_by_name: "",
    decided_at: null,
    decision_notes: "",
    conditional_requirements: "",
  };
}

function renderDialog(existing: CandidateOutcome | null, canPropose = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <OutcomeProposalDialog
        candidate={candidate}
        existingOutcome={existing}
        canPropose={canPropose}
        onClose={() => {}}
        onSuccess={() => {}}
      />
    </QueryClientProvider>,
  );
}

describe("OutcomeProposalDialog", () => {
  it("opens on the viewer's own proposal, not the latest one", async () => {
    const mine = proposal({
      proposed_outcome: "CONDITIONAL",
      proposed_outcome_display: "Conditional",
      proposed_by_name: "JKN Dee Example",
      proposal_notes: "Retest the second form.",
      is_mine: true,
    });
    renderDialog(outcome([proposal(), mine], mine));

    expect(await screen.findByRole("radio", { name: /Conditional/ })).toBeChecked();
    expect(screen.getByRole("textbox", { name: "Notes for the Master" })).toHaveValue("Retest the second form.");
  });

  it("starts blank for an instructor who has not proposed, while showing the others'", async () => {
    renderDialog(outcome([proposal()], null));

    expect(await screen.findByRole("radio", { name: /Pass/ })).toBeChecked();
    expect(screen.getByRole("textbox", { name: "Notes for the Master" })).toHaveValue("");
    expect(screen.getByText("SBN Ann Example")).toBeVisible();
  });

  it("shows the proposals read-only to someone who may not propose", async () => {
    renderDialog(
      outcome(
        [
          proposal(),
          proposal({ proposed_by_name: "JKN Dee Example", proposed_outcome: "FAIL", proposed_outcome_display: "Fail" }),
        ],
        null,
      ),
      false,
    );

    expect(await screen.findByText("JKN Dee Example")).toBeVisible();
    expect(screen.getByText("Instructors disagree")).toBeVisible();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.queryByRole("button", { name: "Submit proposal" })).toBeNull();
  });
});
