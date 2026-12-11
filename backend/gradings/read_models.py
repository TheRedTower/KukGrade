from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import date
from typing import Any, TypedDict

from django.db import models
from django.db.models import (
    Case,
    CharField,
    Count,
    F,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce, NullIf

from gradings.assessment_services import assessment_can_complete, holds_final_decision
from gradings.models import (
    AssessmentItemComment,
    AssessmentItemResultChange,
    CandidateAssessment,
    CandidateAssessmentItem,
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
    LegacyAttendance,
    LegacyDatePrecision,
    LegacyGradingRecord,
    Promotion,
)
from gradings.services import unsettled_registrations
from ranks.models import Rank
from students.models import Student
from syllabus.models import CATEGORY_ORDER
from syllabus.services import rank_has_syllabus


class GradingStage(models.TextChoices):
    """Where a registration that has not reached its result has got to."""

    REGISTERED = "REGISTERED", "Registered"
    BEING_ASSESSED = "BEING_ASSESSED", "Being assessed"
    ASSESSED = "ASSESSED", "Assessed"
    AWAITING_DECISION = "AWAITING_DECISION", "Awaiting final decision"
    AWAITING_PROMOTION = "AWAITING_PROMOTION", "Passed, awaiting promotion"


class GradingHistorySource(models.TextChoices):
    """Where an entry in a student's grading history comes from."""

    KUKGRADE = "KUKGRADE", "A grading in KukGrade"
    LEGACY = "LEGACY", "A historical record"


class CandidateNextAction(models.TextChoices):
    """What a candidate's row on the session page offers next. The server
    names it from where their assessment and outcome stand and who is asking;
    the page only decides how to word and link it."""

    PREPARE_ASSESSMENT = "PREPARE_ASSESSMENT", "Prepare assessment"
    START_ASSESSMENT = "START_ASSESSMENT", "Start assessment"
    CONTINUE_ASSESSMENT = "CONTINUE_ASSESSMENT", "Continue assessment"
    VIEW_ASSESSMENT = "VIEW_ASSESSMENT", "View the assessment record"
    PROPOSE_OUTCOME = "PROPOSE_OUTCOME", "Propose an outcome"
    REVIEW_PROPOSAL = "REVIEW_PROPOSAL", "Review the proposals"
    REVIEW_DECISION = "REVIEW_DECISION", "Review the decision"
    VIEW_DECISION = "VIEW_DECISION", "View the final decision"
    PROMOTION_LEDGER = "PROMOTION_LEDGER", "Promotion ledger"
    NONE = "NONE", "No further action"


def candidate_next_action(
    candidate: GradingCandidate,
    *,
    can_make_final_decision: bool,
    may_propose: bool,
    has_own_entry: bool,
) -> str:
    """`may_propose` is outcome_services.can_propose for the viewer, and
    `has_own_entry` whether the register already holds their proposal."""
    # A withdrawal ends the candidate's grading: their row offers nothing more.
    if candidate.is_withdrawn:
        return CandidateNextAction.NONE
    assessment = getattr(candidate, "assessment", None)
    outcome = getattr(candidate, "outcome", None)
    finalised = holds_final_decision(candidate)
    # A cancelled or completed session moves no further: what was recorded can
    # be looked at, and nothing else is offered.
    if not finalised and candidate.session.status in {
        GradingSession.Status.CANCELLED,
        GradingSession.Status.COMPLETED,
    }:
        return (
            CandidateNextAction.NONE
            if assessment is None
            else CandidateNextAction.VIEW_ASSESSMENT
        )
    if assessment is None:
        return CandidateNextAction.PREPARE_ASSESSMENT
    if assessment.status == CandidateAssessment.Status.IN_PROGRESS:
        return CandidateNextAction.CONTINUE_ASSESSMENT
    if assessment.status != CandidateAssessment.Status.COMPLETED:
        return CandidateNextAction.START_ASSESSMENT
    if outcome is not None and finalised:
        if (
            outcome.final_outcome == CandidateOutcome.Outcome.PASS
            and not candidate.is_stripe_grading
        ):
            return CandidateNextAction.PROMOTION_LEDGER
        return CandidateNextAction.VIEW_DECISION
    if outcome is not None and outcome.status == CandidateOutcome.Status.PROPOSED:
        if can_make_final_decision:
            return CandidateNextAction.REVIEW_DECISION
        if may_propose and not has_own_entry:
            return CandidateNextAction.PROPOSE_OUTCOME
        return CandidateNextAction.REVIEW_PROPOSAL
    # An outcome can only be opened once the session is locked, by someone who
    # may propose; until then the completed record can still be looked at.
    if may_propose:
        return CandidateNextAction.PROPOSE_OUTCOME
    return CandidateNextAction.VIEW_ASSESSMENT


def _grading_stage() -> Case:
    # Latest step first. Only unsettled registrations are staged, so a
    # finalised outcome here is always a Pass not yet promoted.
    return Case(
        When(
            outcome__status=CandidateOutcome.Status.FINALISED,
            then=Value(GradingStage.AWAITING_PROMOTION),
        ),
        When(
            outcome__status=CandidateOutcome.Status.PROPOSED,
            then=Value(GradingStage.AWAITING_DECISION),
        ),
        When(
            assessment__status=CandidateAssessment.Status.COMPLETED,
            then=Value(GradingStage.ASSESSED),
        ),
        When(
            assessment__status=CandidateAssessment.Status.IN_PROGRESS,
            then=Value(GradingStage.BEING_ASSESSED),
        ),
        default=Value(GradingStage.REGISTERED),
        output_field=CharField(),
    )


def with_current_grading(students: QuerySet[Student]) -> QuerySet[Student]:
    """Annotate each student's registration that has not reached its result.

    One grading at a time means there is at most one; a double registration
    made before that rule shows the earlier grading. Each annotation is None
    for a student with none: `current_grading_session`, `_title`, `_stage`.
    """
    current = (
        unsettled_registrations()
        .filter(student=OuterRef("pk"))
        .order_by("session__grading_date", "session_id")
    )
    return students.annotate(
        current_grading_session=Subquery(current.values("session_id")[:1]),
        current_grading_title=Subquery(current.values("session__title")[:1]),
        current_grading_stage=Subquery(
            current.annotate(stage=_grading_stage()).values("stage")[:1],
        ),
    )


def with_next_rank(students: QuerySet[Student]) -> QuerySet[Student]:
    """Annotate the rank each student would be graded for next: their next
    active rank (Rank.objects.next_active_after, the rule registration
    holds them to), and whether its syllabus is recorded yet - a rank whose
    charts are not in the app is not offered (`next_rank_pk`,
    `next_rank_name`, `next_rank_has_syllabus`)."""
    following = Rank.objects.next_active_after(OuterRef("current_rank__order"))
    return students.annotate(
        next_rank_pk=Subquery(following.values("pk")[:1]),
        next_rank_name=Subquery(following.values("name")[:1]),
    ).annotate(
        next_rank_has_syllabus=rank_has_syllabus(rank=OuterRef("next_rank_pk")),
    )


# The share of the cumulative syllabus through JKN a DBN must meet before
# their first national testing (owner, 2026-12-09: a warning, never a block;
# work/specs/black-belt-testing.md).
READINESS_PERCENT = 75


# Stripes are counted exactly, but read "5+" past this (owner, 2026-12-10).
SHOWN_STRIPES = 5

# A passed grading taken as DBN: a stripe, never a promotion. A DBN pass
# promoted before stripes existed stays counted as its rank, as the summary
# counts it.
_STRIPE = Q(
    from_rank__category=Rank.Category.BLACK_BELT_CANDIDATE,
    outcome__status=CandidateOutcome.Status.FINALISED,
    outcome__final_outcome=CandidateOutcome.Outcome.PASS,
    promotion__isnull=True,
)


def stripes_label(count: int) -> str:
    """How a DBN's stripes read on every screen: "1 stripe" to "5 stripes",
    then "5+ stripes"."""
    if count == 0:
        return "No stripes yet"
    if count > SHOWN_STRIPES:
        return f"{SHOWN_STRIPES}+ stripes"
    return "1 stripe" if count == 1 else f"{count} stripes"


def stripe_name(candidate: GradingCandidate) -> str:
    """The stripe a passed grading taken as DBN made, as the PDFs name it:
    "Stripe 3", or "Stripe 5+" past five. Counted in the order the stripes
    were decided, so a pass recorded later for an earlier date never
    renumbers a stripe already awarded. Numbered on from the stripes the
    student earned before KukGrade."""
    decided = candidate.outcome.decided_at
    # shortcut: one query per passed DBN on a PDF; a grading holds a handful,
    # annotate the candidates if one ever holds dozens.
    number = (
        GradingCandidate.objects.filter(_STRIPE, student=candidate.student_id)
        .filter(
            Q(outcome__decided_at__lt=decided)
            | Q(outcome__decided_at=decided, pk__lte=candidate.pk)
        )
        .count()
    ) + candidate.student.stripes_before
    return f"Stripe {SHOWN_STRIPES}+" if number > SHOWN_STRIPES else f"Stripe {number}"


def met_percent(met: int, total: int) -> int | None:
    """The share of a grading's items met, rounded down; None with none."""
    return met * 100 // total if total else None


def short_of_readiness(percent: int | None) -> bool:
    """Under READINESS_PERCENT: a warning, never a block."""
    return percent is not None and percent < READINESS_PERCENT


def with_stripes(students: QuerySet[Student]) -> QuerySet[Student]:
    """Annotate `stripes`: the stripes each student earned before KukGrade
    and the passed gradings they took as DBN - a stripe each, never a
    promotion."""
    passes = (
        GradingCandidate.objects.filter(_STRIPE, student=OuterRef("pk"))
        .order_by()
        .values("student")
        .annotate(count=Count("pk"))
        .values("count")
    )
    return students.annotate(
        stripes=Coalesce(Subquery(passes), 0) + F("stripes_before")
    )


def with_readiness(students: QuerySet[Student]) -> QuerySet[Student]:
    """Annotate `readiness`: the share of the syllabus met at each student's
    latest finalised grading taken as DBN - the grading history's latest
    `syllabus_met_percent`, worked out in the database for the list. Null
    with no such grading."""
    latest = (
        GradingCandidate.objects.filter(
            student=OuterRef("pk"),
            from_rank__category=Rank.Category.BLACK_BELT_CANDIDATE,
            outcome__status=CandidateOutcome.Status.FINALISED,
        )
        .annotate(
            items_total=Count("assessment__items"),
            items_met=Count(
                "assessment__items",
                filter=Q(assessment__items__result=CandidateAssessmentItem.Result.MET),
            ),
        )
        .order_by("-session__grading_date", "-pk")
        # Whole numbers, so the database rounds down as met_percent does; no
        # items reads as no percentage, as in the history.
        .values(percent=F("items_met") * 100 / NullIf(F("items_total"), 0))[:1]
    )
    return students.annotate(readiness=Subquery(latest, output_field=IntegerField()))


class OverallAssessmentSummary(TypedDict):
    total: int
    required: int
    met: int
    not_met: int
    not_assessed: int
    required_met: int
    required_not_assessed: int
    all_required_assessed: bool


class CategoryAssessmentSummary(OverallAssessmentSummary):
    category: str


class CandidateAssessmentSummary(TypedDict):
    overall: OverallAssessmentSummary
    categories: list[CategoryAssessmentSummary]
    can_complete: bool


class StudentRankTimeline(TypedDict):
    promotions: list[Promotion]


class GradingHistoryItem(TypedDict):
    source: GradingHistorySource
    record_id: int
    date: date | None
    cycle_year: int | None
    cycle_month: int | None
    date_precision: str  # LegacyDatePrecision
    testing_for_rank_name: str | None
    source_testing_for_rank_text: str
    outcome: str | None
    attendance_status: str
    comments: str
    # Anything else a historical sheet said beside the record; blank for a
    # KukGrade grading.
    note: str
    # What a KukGrade grading still requires of a Conditional result, the
    # rank and age band it was assessed at, and where its record is. Blank or
    # null on a historical record, which carries none of these.
    conditional_requirements: str
    from_rank_name: str | None
    age_band: str | None
    age_band_display: str
    session_id: int | None
    candidate_id: int | None
    # A grading taken as DBN: the share of its items met, and whether that is
    # short of READINESS_PERCENT. None and False on any other grading.
    syllabus_met_percent: int | None
    short_of_readiness: bool


class StudentGradingHistory(TypedDict):
    items: list[GradingHistoryItem]


def student_rank_timeline(student: Student) -> StudentRankTimeline:
    promotions = list(
        Promotion.objects.filter(student=student)
        .select_related("grading_candidate__session", "from_rank", "to_rank")
        .order_by("-effective_date", "-promoted_at", "-pk"),
    )
    return {"promotions": promotions}


def unified_student_grading_history(student: Student) -> StudentGradingHistory:
    """Native finalised outcomes + linked, non-voided legacy records,
    source-labelled and date-precision-explicit.

    Deliberately separate from student_rank_timeline / `/rank-history/`,
    which stays Promotion-only - this is a read model for
    display, not a second claim about rank history. A native item's rank at
    the time is the candidate's own `from_rank`, recorded at registration, so
    it is read from there and never guessed from promotion history.
    """
    dated_items: list[tuple[date, GradingHistoryItem]] = []

    finalised_outcomes = (
        CandidateOutcome.objects.filter(
            candidate__student=student,
            status=CandidateOutcome.Status.FINALISED,
        )
        .select_related(
            "candidate__session",
            "candidate__testing_for_rank",
            "candidate__from_rank",
        )
        .annotate(
            items_total=Count("candidate__assessment__items"),
            items_met=Count(
                "candidate__assessment__items",
                filter=Q(
                    candidate__assessment__items__result=CandidateAssessmentItem.Result.MET
                ),
            ),
        )
    )
    for outcome in finalised_outcomes:
        session = outcome.candidate.session
        testing_for_rank = outcome.candidate.testing_for_rank
        percent = (
            met_percent(outcome.items_met, outcome.items_total)  # type: ignore[attr-defined]
            if outcome.candidate.is_stripe_grading
            else None
        )
        native_item: GradingHistoryItem = {
            "source": GradingHistorySource.KUKGRADE,
            "record_id": outcome.pk,
            "date": session.grading_date,
            "cycle_year": session.grading_date.year,
            "cycle_month": session.grading_date.month,
            "date_precision": LegacyDatePrecision.DAY,
            "testing_for_rank_name": testing_for_rank.name,
            "source_testing_for_rank_text": "",
            "outcome": outcome.final_outcome,
            "attendance_status": LegacyAttendance.ATTENDED,
            "comments": outcome.decision_notes,
            "note": "",
            "conditional_requirements": outcome.conditional_requirements,
            "from_rank_name": outcome.candidate.from_rank.name,
            "age_band": outcome.candidate.age_band,
            "age_band_display": outcome.candidate.get_age_band_display(),
            "session_id": session.pk,
            "candidate_id": outcome.candidate.pk,
            "syllabus_met_percent": percent,
            "short_of_readiness": short_of_readiness(percent),
        }
        dated_items.append((session.grading_date, native_item))

    legacy_records = LegacyGradingRecord.objects.filter(
        student=student,
        is_void=False,
    ).select_related("testing_for_rank")
    for legacy in legacy_records:
        sort_date = legacy.grading_date or date(
            legacy.cycle_year,
            legacy.cycle_month,
            1,
        )
        legacy_item: GradingHistoryItem = {
            "source": GradingHistorySource.LEGACY,
            "record_id": legacy.pk,
            "date": legacy.grading_date,
            "cycle_year": legacy.cycle_year,
            "cycle_month": legacy.cycle_month,
            "date_precision": legacy.date_precision,
            "testing_for_rank_name": (
                legacy.testing_for_rank.name if legacy.testing_for_rank else None
            ),
            "source_testing_for_rank_text": legacy.source_testing_for_rank_text,
            "outcome": legacy.outcome,
            "attendance_status": legacy.attendance_status,
            "comments": legacy.comments,
            "note": legacy.admin_note,
            "conditional_requirements": "",
            "from_rank_name": None,
            "age_band": None,
            "age_band_display": "",
            "session_id": None,
            "candidate_id": None,
            "syllabus_met_percent": None,
            "short_of_readiness": False,
        }
        dated_items.append((sort_date, legacy_item))

    dated_items.sort(key=lambda pair: pair[0], reverse=True)
    return {"items": [item for _sort_date, item in dated_items]}


def item_remarks() -> tuple[Prefetch[Any], ...]:
    """What is written on an item - its comments and its mark changes, each
    with who wrote it - read once for every item fetched."""
    return (
        Prefetch(
            "comments",
            queryset=AssessmentItemComment.objects.select_related("author"),
        ),
        Prefetch(
            "changes",
            queryset=AssessmentItemResultChange.objects.select_related("changed_by"),
        ),
    )


def _summary_from_tally(tally: Mapping[str, int]) -> OverallAssessmentSummary:
    """The one place a count of items becomes a summary.

    Fed by the in-Python tally below and by the database annotations of
    `with_overall_counts`, so an assessment list and its summary endpoint
    cannot disagree about what "required and not assessed" means.
    """
    total = tally.get("total", 0)
    met = tally.get("met", 0)
    not_met = tally.get("not_met", 0)
    required_not_assessed = tally.get("required_not_assessed", 0)
    return {
        "total": total,
        "required": tally.get("required", 0),
        "met": met,
        "not_met": not_met,
        "not_assessed": total - met - not_met,
        "required_met": tally.get("required_met", 0),
        "required_not_assessed": required_not_assessed,
        "all_required_assessed": required_not_assessed == 0,
    }


def with_overall_counts(
    assessments: QuerySet[CandidateAssessment],
) -> QuerySet[CandidateAssessment]:
    """Annotate each assessment with the counts `assessment_overall` serves.

    A list of assessments only needs the overall counts, so they are counted
    in the database rather than by loading every item of every assessment.
    """
    result = CandidateAssessmentItem.Result
    required = Q(items__required=True)
    met = Q(items__result=result.MET)
    return assessments.annotate(
        tally_total=Count("items"),
        tally_required=Count("items", filter=required),
        tally_met=Count("items", filter=met),
        tally_not_met=Count(
            "items",
            filter=Q(items__result=CandidateAssessmentItem.Result.NOT_MET),
        ),
        tally_required_met=Count("items", filter=required & met),
        tally_required_not_assessed=Count(
            "items",
            filter=required
            & Q(items__result=CandidateAssessmentItem.Result.NOT_ASSESSED),
        ),
    )


def assessment_overall(assessment: CandidateAssessment) -> OverallAssessmentSummary:
    if hasattr(assessment, "tally_total"):
        return _summary_from_tally(
            {
                name: getattr(assessment, f"tally_{name}")
                for name in (
                    "total",
                    "required",
                    "met",
                    "not_met",
                    "required_met",
                    "required_not_assessed",
                )
            },
        )
    return _summary_from_tally(sum(_category_tallies(assessment).values(), Counter()))


def grading_readiness(candidate: GradingCandidate) -> int | None:
    """The share of the syllabus met at a grading taken as DBN, as the
    grading history reads it; None for any other grading."""
    assessment = getattr(candidate, "assessment", None)
    if not candidate.is_stripe_grading or assessment is None:
        return None
    overall = assessment_overall(assessment)
    return met_percent(overall["met"], overall["total"])


def _category_tallies(assessment: CandidateAssessment) -> dict[str, Counter[str]]:
    # Unordered, so a list view's prefetched items are used as they are; the
    # counts do not depend on order and the categories are sorted below.
    tallies: dict[str, Counter[str]] = {}
    for item in assessment.items.all():
        tally = tallies.setdefault(item.category, Counter())
        tally["total"] += 1
        tally["required"] += item.required
        if item.result == CandidateAssessmentItem.Result.MET:
            tally["met"] += 1
            tally["required_met"] += item.required
        elif item.result == CandidateAssessmentItem.Result.NOT_MET:
            tally["not_met"] += 1
        else:
            tally["required_not_assessed"] += item.required
    return tallies


def candidate_assessment_summary(
    assessment: CandidateAssessment,
) -> CandidateAssessmentSummary:
    tallies = _category_tallies(assessment)
    categories: list[CategoryAssessmentSummary] = [
        {**_summary_from_tally(tally), "category": category}
        for category, tally in tallies.items()
    ]
    overall = _summary_from_tally(sum(tallies.values(), Counter()))
    return {
        "overall": overall,
        "can_complete": assessment_can_complete(
            assessment,
            required_not_assessed=overall["required_not_assessed"],
        ),
        "categories": sorted(
            categories,
            key=lambda summary: (
                CATEGORY_ORDER.get(summary["category"], len(CATEGORY_ORDER)),
                summary["category"],
            ),
        ),
    }
