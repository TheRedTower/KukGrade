import type { CandidateOutcome } from "./api";
import { formatShortDateTime } from "./dates";
import { DisagreeBadge, ResultBadge } from "./StatusBadge";

/**
 * Every instructor's proposal for a candidate, in the server's order: most
 * senior rank first. Nobody's proposal replaces another's.
 */
export function ProposalRegister({ outcome }: { outcome?: CandidateOutcome | null }) {
  const proposals = outcome?.proposals ?? [];
  if (proposals.length === 0) return <p className="cab-flags meta">No proposal yet.</p>;
  return (
    <>
      {outcome?.proposals_disagree && (
        <p>
          <DisagreeBadge />
        </p>
      )}
      <ul className="list-plain stack stack--2" aria-label="Proposals">
        {proposals.map((entry) => (
          <li key={entry.id} className="stack stack--1">
            <p className="row row--wrap">
              <span>{entry.proposed_by_name}</span>
              <ResultBadge result={entry.proposed_outcome}>{entry.proposed_outcome_display}</ResultBadge>
            </p>
            <p className="subtext">{formatShortDateTime(entry.proposed_at)}</p>
            {entry.proposal_notes && <p>{entry.proposal_notes}</p>}
          </li>
        ))}
      </ul>
    </>
  );
}
