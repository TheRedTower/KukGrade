import { describe, expect, it } from "vitest";

import * as facts from "./statusFacts";

describe("status facts", () => {
  it("read each status as the server serves it", () => {
    expect([facts.isMet({ result: "MET" }), facts.isMet({ result: "NOT_MET" })]).toEqual([true, false]);
    expect([facts.isNotMet({ result: "NOT_MET" }), facts.isNotMet({ result: "MET" })]).toEqual([true, false]);
    expect([facts.isMarked({ result: "MET" }), facts.isMarked({ result: "NOT_ASSESSED" })]).toEqual([true, false]);
    expect([facts.assessmentCompleted({ status: "COMPLETED" }), facts.assessmentCompleted(null)]).toEqual([
      true,
      false,
    ]);
    expect([
      facts.assessmentNotStarted({ status: "NOT_STARTED" }),
      facts.assessmentNotStarted({ status: "IN_PROGRESS" }),
    ]).toEqual([true, false]);
    expect([
      facts.assessmentInProgress({ status: "IN_PROGRESS" }),
      facts.assessmentInProgress({ status: "COMPLETED" }),
    ]).toEqual([true, false]);
    expect([facts.personLater({ state: "LATER" }), facts.personLater({ state: "LINKED" })]).toEqual([true, false]);
    expect([facts.sessionCompleted({ status: "COMPLETED" }), facts.sessionCompleted({ status: "LOCKED" })]).toEqual([
      true,
      false,
    ]);
    expect([facts.outcomeFinal({ status: "FINALISED" }), facts.outcomeFinal(undefined)]).toEqual([true, false]);
    expect([facts.hasLeft({ status: "LEFT" }), facts.hasLeft({ status: "ACTIVE" })]).toEqual([true, false]);
    expect([
      facts.isActive({ status: "ACTIVE" }),
      facts.isInactive({ status: "INACTIVE" }),
      facts.isActive({ status: "LEFT" }),
    ]).toEqual([true, true, false]);
    expect([
      facts.importSaved({ status: "COMMITTED" }),
      facts.importOpen({ status: "UPLOADED" }),
      facts.importExpired({ status: "EXPIRED" }),
      facts.importExpired({ status: "CANCELLED" }),
    ]).toEqual([true, true, true, false]);
    expect([
      facts.isPastGradings({ kind: "LEGACY_GRADINGS" }),
      facts.isPastGradings({ kind: "STUDENT_ROSTER" }),
    ]).toEqual([true, false]);
    expect([facts.columnsToMatch({ next_step: "MATCH" }), facts.columnsToMatch({ next_step: "REVIEW" })]).toEqual([
      true,
      false,
    ]);
    expect([
      facts.rowNeedsReview({ outcome: "REVIEW_REQUIRED" }),
      facts.rowReady({ outcome: "READY" }),
      facts.rowLeftOut({ outcome: "SKIP_EXISTING" }),
      facts.rowLeftOut({ outcome: "READY" }),
    ]).toEqual([true, true, true, false]);
    expect([facts.sheetChanged({ state: "CHANGED" }), facts.sheetChanged({ state: "NEW" })]).toEqual([true, false]);
    expect([
      facts.personLinked({ state: "LINKED" }),
      facts.personNotAStudent({ state: "NOT_A_STUDENT" }),
      facts.personDecided({ state: "PROPOSED" }),
    ]).toEqual([true, true, false]);
    expect([facts.registeredHere("THIS_SESSION"), facts.registeredHere(undefined)]).toEqual([true, false]);
    expect([
      facts.fromImport({ source: "LEGACY" }),
      facts.fromKukGrade({ source: "KUKGRADE" }),
      facts.fromImport({ source: "KUKGRADE" }),
    ]).toEqual([true, true, false]);
    expect([
      facts.knownToTheDay({ date_precision: "DAY" }),
      facts.didNotAttend({ attendance_status: "DID_NOT_ATTEND" }),
    ]).toEqual([true, true]);
  });
});
