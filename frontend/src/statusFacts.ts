import type {
  BulkCandidateRegistrationResponse,
  CandidateAssessment,
  CandidateAssessmentItem,
  CandidateOutcome,
  DataImportBatch,
  DataImportRow,
  GradingHistoryItem,
  GradingSession,
  HistoricalPerson,
  LegacyCheck,
  LegacySheet,
  StudentStatus,
} from "./api";

/*
 * What a served status says, for display: which badge, which words, which
 * panel. Only these facts compare a status with its value, so each is written
 * once. A rule (may this be changed, may this be decided) is never worked out
 * here: the server serves it as a field (`can_*`, `marks_open`, `being_marked`).
 */

type Result = { result?: CandidateAssessmentItem["result"] };
export const isMet = (item: Result) => item.result === "MET";
export const isNotMet = (item: Result) => item.result === "NOT_MET";
export const isMarked = (item: Result) => isMet(item) || isNotMet(item);

type AssessmentStatus = { status?: CandidateAssessment["status"] };
export const assessmentCompleted = (a: AssessmentStatus | null | undefined) => a?.status === "COMPLETED";
// A type guard: the screen that asks reads the assessment it now knows is there.
export const assessmentNotStarted = <T extends AssessmentStatus>(
  a: T | null | undefined,
): a is T & { status: "NOT_STARTED" } => a?.status === "NOT_STARTED";

export const assessmentInProgress = (a: AssessmentStatus) => a.status === "IN_PROGRESS";

export const sessionCompleted = (s: { status?: GradingSession["status"] }) => s.status === "COMPLETED";

// A type guard, so a screen that asks also knows the outcome is there.
export const outcomeFinal = <T extends { status?: CandidateOutcome["status"] }>(
  o: T | null | undefined,
): o is T & { status: "FINALISED" } => o?.status === "FINALISED";

/** The four stages a session moves through, and which it is at (-1 for a cancelled one, at none). */
export const SESSION_STAGES = ["DRAFT", "OPEN", "LOCKED", "COMPLETED"] as const;
export const sessionStage = (status: GradingSession["status"]) =>
  SESSION_STAGES.indexOf(status as (typeof SESSION_STAGES)[number]);

type Status = { status?: StudentStatus };
export const hasLeft = (s: Status) => s.status === "LEFT";
export const isActive = (s: Status) => s.status === "ACTIVE";
export const isInactive = (s: Status) => s.status === "INACTIVE";

export const importSaved = (b: Pick<DataImportBatch, "status">) => b.status === "COMMITTED";
export const importOpen = (b: Pick<DataImportBatch, "status">) => b.status === "UPLOADED";
export const importExpired = (b: Pick<DataImportBatch, "status">) => b.status === "EXPIRED";
export const isPastGradings = (b: Pick<DataImportBatch, "kind">) => b.kind === "LEGACY_GRADINGS";
export const columnsToMatch = (b: Pick<DataImportBatch, "next_step">) => b.next_step === "MATCH";

type Row = { outcome?: DataImportRow["outcome"] };
export const rowReady = (row: Row) => row.outcome === "READY";
export const rowLeftOut = (row: Row) => row.outcome === "EXCLUDED" || row.outcome === "SKIP_EXISTING";

type Answered = Pick<LegacyCheck, "decision">;
export const checkKept = (check: Answered) => check.decision === "KEEP";
export const checkAnsweredByLeavingOut = (check: Answered) => check.decision === "LEAVE_OUT";

export const sheetChanged = (sheet: Pick<LegacySheet, "state">) => sheet.state === "CHANGED";

type Person = Pick<HistoricalPerson, "state">;
export const personLinked = (p: Person) => p.state === "LINKED";
export const personNotAStudent = (p: Person) => p.state === "NOT_A_STUDENT";
export const personLater = (p: Person) => p.state === "LATER";
export const personDecided = (p: Person) => p.state !== "PROPOSED";

export const registeredHere = (
  registered: BulkCandidateRegistrationResponse["already_registered"][string] | undefined,
) => registered === "THIS_SESSION";

export const fromImport = (item: Pick<GradingHistoryItem, "source">) => item.source === "LEGACY";
export const fromKukGrade = (item: Pick<GradingHistoryItem, "source">) => item.source === "KUKGRADE";
export const knownToTheDay = (item: Pick<GradingHistoryItem, "date_precision">) => item.date_precision === "DAY";
export const didNotAttend = (item: Pick<GradingHistoryItem, "attendance_status">) =>
  item.attendance_status === "DID_NOT_ATTEND";
