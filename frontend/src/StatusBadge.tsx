import type { ReactNode } from "react";

import type {
  CandidateAssessment,
  CandidateOutcome,
  CandidateOutcomeOutcome,
  DataImportBatch,
  GradingSessionStatus,
  StudentStatus,
} from "./api";
import { Badge } from "./Badge";
import { type BadgeTone, outcomeTone } from "./badgeClass";
import { CheckIcon, CrossIcon, LockIcon, WarningIcon, XCircleIcon } from "./Icons";
import { assessmentCompleted, assessmentInProgress, outcomeFinal } from "./statusFacts";

/**
 * A grading session's status. The one way to show it: its colour and mark come
 * from here, so it cannot look different on two screens. The label is the
 * server's name for the status.
 */
export function SessionStatusBadge({ status, label }: { status?: GradingSessionStatus; label: string }) {
  if (!status) return null;
  const tone = status.toLowerCase() as Lowercase<GradingSessionStatus>;
  switch (status) {
    case "LOCKED":
      return (
        <Badge tone={tone} icon={<LockIcon size={13} />}>
          {label}
        </Badge>
      );
    case "COMPLETED":
      return (
        <Badge tone={tone} icon={<CheckIcon size={13} />}>
          {label}
        </Badge>
      );
    case "CANCELLED":
      return (
        <Badge tone={tone} icon={<XCircleIcon size={13} />}>
          {label}
        </Badge>
      );
    default:
      return (
        <Badge tone={tone} dot>
          {label}
        </Badge>
      );
  }
}

const STUDENT_STATUS_TONES: Record<StudentStatus, BadgeTone> = {
  ACTIVE: "success",
  INACTIVE: "warning",
  LEFT: "danger",
};

/** A student's status: the one way to show it, so Left is red and Inactive amber on every screen. */
export function StudentStatusBadge({ status, label }: { status?: StudentStatus; label: string }) {
  if (!status) return null;
  return (
    <Badge tone={STUDENT_STATUS_TONES[status]} dot>
      {label}
    </Badge>
  );
}

/** A candidate's assessment: not prepared, not started, in progress or completed. */
export function AssessmentBadge({ assessment }: { assessment?: CandidateAssessment }) {
  if (!assessment) return <Badge tone="neutral">Not prepared</Badge>;
  const label = assessment.status_display;
  if (assessmentCompleted(assessment))
    return (
      <Badge tone="success" icon={<CheckIcon size={12} />}>
        {label}
      </Badge>
    );
  if (assessmentInProgress(assessment))
    return (
      <Badge tone="info" dot>
        {label}
      </Badge>
    );
  return <Badge tone="neutral">{label}</Badge>;
}

const OUTCOME_ICONS = {
  PASS: <CheckIcon size={12} />,
  CONDITIONAL: <WarningIcon size={12} />,
  FAIL: <CrossIcon size={12} />,
} as const;

/**
 * A grading result: Pass, Conditional or Fail. The one way every screen draws
 * one: its colour and mark come from the result, its words from the server.
 * `absent` is a grading the student did not attend, which has no result.
 */
export function ResultBadge({
  result,
  absent = false,
  children,
}: {
  result: CandidateOutcomeOutcome | null | undefined;
  absent?: boolean;
  children: ReactNode;
}) {
  if (absent) return <Badge tone="neutral">{children}</Badge>;
  return (
    <Badge tone={outcomeTone(result)} icon={result ? OUTCOME_ICONS[result] : undefined}>
      {children}
    </Badge>
  );
}

/** Said beside the register when its proposals name more than one outcome. */
export function DisagreeBadge({ children = "Instructors disagree" }: { children?: string }) {
  return (
    <Badge tone="warning" icon={<WarningIcon size={13} />}>
      {children}
    </Badge>
  );
}

/**
 * A candidate's outcome: proposed by an instructor, or finalised by the Master.
 * While it is open, a register whose proposals differ is flagged.
 */
export function OutcomeBadge({ outcome }: { outcome?: CandidateOutcome | null }) {
  if (!outcome) return <Badge tone="neutral">Not proposed</Badge>;
  const finalised = outcomeFinal(outcome);
  // The most senior proposal: the first the server lists.
  const lead = outcome.proposals[0];
  const result = finalised ? outcome.final_outcome : (lead?.proposed_outcome ?? null);
  if (!result) return <Badge tone="neutral">{finalised ? "Finalised" : "Not proposed"}</Badge>;
  const label = finalised ? outcome.final_outcome_display : lead?.proposed_outcome_display;
  const badge = (
    <ResultBadge result={result}>
      {outcome.status_display}: {label}
    </ResultBadge>
  );
  if (finalised || !outcome.proposals_disagree) return badge;
  return (
    <span className="row row--wrap row--1">
      {badge}
      <DisagreeBadge>Disagree</DisagreeBadge>
    </span>
  );
}

const IMPORT_TONES = { UPLOADED: "warning", COMMITTED: "success", CANCELLED: "neutral", EXPIRED: "neutral" } as const;

/** Where an import stands: waiting to be finished, imported, or ended with nothing saved. */
export function ImportStatusBadge({ status, label }: { status: DataImportBatch["status"]; label: string }) {
  return (
    <Badge dot tone={IMPORT_TONES[status]}>
      {label}
    </Badge>
  );
}

/** Whether a syllabus item must be assessed: the same pill on every screen that lists items. */
export function RequirementBadge({ required }: { required: boolean }) {
  return required ? <Badge tone="success">Required</Badge> : <Badge tone="neutral">Optional</Badge>;
}
