import type {
  CandidateAssessment,
  Choices,
  CandidateOutcome,
  CandidateOutcomeOutcome,
  GradingCandidateRoster,
  KeptStagedDecision,
} from "./api";

/** A decision on its way to being recorded: staged on the board, and kept on the server. */
export type StagedDecision = {
  outcome: CandidateOutcomeOutcome;
  notes: string;
  conditionalRequirements: string;
};

/** A candidate with their assessment and outcome, and whether the Master may decide now. */
export type BoardRow = {
  candidate: GradingCandidateRoster;
  assessment?: CandidateAssessment;
  outcome?: CandidateOutcome;
  decidable: boolean;
};

/** The decisions still staged; one taken off is listed only for its revision. */
export function fromServer(rows: KeptStagedDecision[]): Record<number, StagedDecision> {
  return Object.fromEntries(
    rows.flatMap((row) =>
      row.discarded || row.final_outcome === ""
        ? []
        : [
            [
              row.outcome,
              {
                outcome: row.final_outcome,
                notes: row.decision_notes ?? "",
                conditionalRequirements: row.conditional_requirements ?? "",
              },
            ] as const,
          ],
    ),
  );
}

export function without<T>(map: Record<number, T>, key: number): Record<number, T> {
  const next = { ...map };
  delete next[key];
  return next;
}

/**
 * Whether a decision of this outcome must say what is still required: the
 * server's answer, per outcome. Until the outcomes have loaded the answer is
 * no, and nothing can be recorded (see outcomesLoaded).
 */
export function requirementsRequired(outcomes: Choices["outcomes"], value: string | null | undefined): boolean {
  if (!value) return false;
  return outcomes.find((choice) => choice.value === value)?.requirements_required ?? false;
}

/** Recording waits for the outcomes, so no decision is sent before the server has said what it needs. */
export function outcomesLoaded(outcomes: Choices["outcomes"]): boolean {
  return outcomes.length > 0;
}

export function missingRequirements(outcomes: Choices["outcomes"], decision: StagedDecision): boolean {
  return requirementsRequired(outcomes, decision.outcome) && !decision.conditionalRequirements.trim();
}

/** The board's rows: every candidate still in the session, open for decision once the server says so. */
export function buildRows(candidates: GradingCandidateRoster[]): BoardRow[] {
  return candidates.map((candidate) => ({
    candidate,
    assessment: candidate.assessment ?? undefined,
    outcome: candidate.outcome ?? undefined,
    decidable: candidate.can_be_finalised,
  }));
}
