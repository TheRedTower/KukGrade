from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone

from accounts.models import User
from accounts.people import title_of
from accounts.permissions import (
    AUTHORITY_REFUSALS,
    FINAL_GRADING_DECISION_PERMISSION,
    PROMOTE_STUDENT_PERMISSION,
)
from audit.models import AuditAction
from audit.recording import changes, grading_context, record, student_label
from gradings.locking import (
    lock_assessment,
    lock_candidate,
    lock_outcome,
    lock_sessions_of,
    lock_student,
    lock_students,
    require_pinned,
)
from gradings.models import (
    CONDITIONS_BLANK_MESSAGE,
    CONDITIONS_REQUIRED_MESSAGE,
    PROMOTION_SAME_RANK_MESSAGE,
    STRIPE_NOT_PROMOTED_MESSAGE,
    CandidateAssessment,
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
    OutcomeProposal,
    Promotion,
    StagedDecision,
)
from gradings.service_support import (
    each_independently,
    register_entries,
    unique_violation_on,
)
from gradings.services import NO_NEXT_RANK_MESSAGE, get_next_active_rank
from ranks.models import Rank
from students import wksa_ids
from students.models import Student

PROMOTION_SESSION_STATUSES = {
    GradingSession.Status.LOCKED,
    GradingSession.Status.COMPLETED,
}


def _outcome_label(outcome: str | None) -> str:
    """An outcome as the screens name it ("Pass"), for an audit summary."""
    return str(CandidateOutcome.Outcome(outcome).label) if outcome else "none"


@dataclass(frozen=True)
class PromotionEligibilityFacts:
    """One request's promotion and rank facts; never cached across requests."""

    promoted_outcomes: frozenset[int]
    promoted_candidates: frozenset[int]
    # Each rank's next active rank, by id (Rank.objects.next_rank_ids).
    next_rank_ids: dict[int, int | None]


def validate_outcome_assessment_state(outcome: CandidateOutcome) -> None:
    if outcome.assessment.status != CandidateAssessment.Status.COMPLETED:
        raise ValidationError(
            {"assessment": ["Candidate assessment must remain completed."]},
        )
    if outcome.candidate.status != GradingCandidate.Status.COMPLETED:
        raise ValidationError(
            {"candidate": ["Grading candidate must remain completed."]},
        )


def validate_candidate_outcome_creation(candidate: GradingCandidate) -> None:
    if candidate.session.status != GradingSession.Status.LOCKED:
        raise ValidationError(
            {"session": ["Candidate outcomes can only be created in locked sessions."]},
        )
    if candidate.is_withdrawn:
        raise ValidationError(
            {"candidate": ["Cannot create an outcome for a withdrawn candidate."]},
        )
    if candidate.status != GradingCandidate.Status.COMPLETED:
        raise ValidationError(
            {"candidate": ["Candidate must be completed before outcome creation."]},
        )
    assessment = getattr(candidate, "assessment", None)
    if assessment is None:
        raise ValidationError(
            {
                "assessment": [
                    "Candidate must have an assessment before outcome creation.",
                ],
            },
        )
    if assessment.status != CandidateAssessment.Status.COMPLETED:
        raise ValidationError(
            {"assessment": ["Assessment must be completed before outcome creation."]},
        )


# Only an instructor proposes: the register is ordered by the rank each
# proposer held (owner, 2026-12-10); an administrator account has none.
# Adding one's proposal and revising it are one grant (accounts.groups).
PROPOSE_PERMISSIONS = (
    "gradings.add_outcomeproposal",
    "gradings.change_outcomeproposal",
)
INSTRUCTOR_ONLY_MESSAGE = "Only an instructor can propose an outcome."


def validate_can_propose(candidate: GradingCandidate, actor: User) -> None:
    """The one statement of whether `actor` may propose for `candidate` now:
    the service asks it before writing and the screens through `can_propose`."""
    if actor.role != User.Role.INSTRUCTOR or not actor.has_perms(PROPOSE_PERMISSIONS):
        raise ValidationError({"actor": [INSTRUCTOR_ONLY_MESSAGE]})
    outcome = getattr(candidate, "outcome", None)
    if outcome is None:
        validate_candidate_outcome_creation(candidate)
        return
    validate_outcome_assessment_state(outcome)
    if outcome.status == CandidateOutcome.Status.FINALISED:
        raise ValidationError(
            {"status": ["A final decision cannot be proposed again."]},
        )
    # As for the first proposal: once the session is cancelled or completed,
    # nothing about its outcomes moves.
    if candidate.session.status != GradingSession.Status.LOCKED:
        raise ValidationError(
            {"session": ["Outcomes can only be proposed in locked sessions."]},
        )


def can_propose(candidate: GradingCandidate, actor: User) -> bool:
    try:
        validate_can_propose(candidate, actor)
    except ValidationError:
        return False
    return True


@transaction.atomic
def propose_for_candidate(
    candidate: GradingCandidate,
    proposed_outcome: str,
    proposal_notes: str,
    actor: User,
) -> CandidateOutcome:
    """Propose an outcome for a candidate, or revise your own proposal.

    Each instructor has their own entry in the candidate's register; nobody's
    replaces another's. The outcome record is born with the first entry,
    under the session lock, so two proposals arriving together cannot both
    try to open it. A record never exists without an entry.
    """
    locked_candidate = lock_candidate(candidate.pk)
    validate_can_propose(locked_candidate, actor)
    _validate_outcome_choice(proposed_outcome, "proposed_outcome")
    outcome = getattr(locked_candidate, "outcome", None) or _open_outcome(
        locked_candidate, actor
    )
    entry = outcome.proposals.filter(proposed_by=actor).first()
    before = _proposal_facts(entry)
    if entry is None:
        entry = OutcomeProposal(outcome=outcome, proposed_by=actor)
    entry.proposed_outcome = proposed_outcome
    entry.proposal_notes = proposal_notes
    # The same normalising clean() that save() runs, so notes resent with only
    # surrounding whitespace still count as unchanged.
    entry.clean()
    if _proposal_facts(entry) == before:
        # Sent again as it is (a double click, a retry): nothing to revise, so
        # the entry keeps its rank, as after any promotion it was not revised for.
        return outcome
    # The rank they hold now orders the register; a later promotion does not.
    entry.rank = actor.rank
    entry.proposed_by_title = title_of(actor)
    entry.proposed_at = timezone.now()
    entry.save()
    _record_proposal(outcome, before, _proposal_facts(entry), actor)
    return outcome


def _open_outcome(candidate: GradingCandidate, actor: User) -> CandidateOutcome:
    try:
        outcome = CandidateOutcome.objects.create(
            candidate=candidate,
            assessment=candidate.assessment,
            status=CandidateOutcome.Status.PROPOSED,
        )
    except IntegrityError as exc:
        if not unique_violation_on(exc, CandidateOutcome):
            raise
        raise ValidationError(
            {"candidate": ["Candidate already has an outcome."]},
        ) from exc
    record(
        AuditAction.OUTCOME_CREATED,
        outcome,
        f"Outcome record opened for {student_label(candidate.student)}.",
        actor=actor,
        metadata=grading_context(candidate),
    )
    return outcome


def _validate_outcome_choice(value: str, field_name: str) -> None:
    if value not in CandidateOutcome.Outcome.values:
        raise ValidationError({field_name: ["That is not a valid outcome."]})


def _proposal_facts(entry: OutcomeProposal | None) -> dict[str, str | None]:
    if entry is None:
        return {"proposed_outcome": None, "proposal_notes": "", "proposed_by": None}
    return {
        "proposed_outcome": entry.proposed_outcome,
        "proposal_notes": entry.proposal_notes,
        "proposed_by": str(entry.proposed_by_id),
    }


def _record_proposal(
    outcome: CandidateOutcome,
    before: dict[str, str | None],
    after: dict[str, str | None],
    actor: User,
) -> None:
    # The proposer's own entry before and after: what they said earlier stays
    # visible in the log; the note is recorded only as changed.
    now = _outcome_label(after["proposed_outcome"])
    if before["proposed_outcome"] == after["proposed_outcome"]:
        summary = f"Proposal kept as {now}, its notes changed."
    elif before["proposed_outcome"]:
        earlier = _outcome_label(before["proposed_outcome"])
        summary = f"Outcome proposed as {now}, revising their earlier {earlier}."
    else:
        summary = f"Outcome proposed as {now}."
    record(
        AuditAction.OUTCOME_PROPOSED,
        outcome,
        summary,
        actor=actor,
        metadata={**changes(before, after), **grading_context(outcome.candidate)},
    )


def validate_final_decision_actor(actor: User) -> None:
    if not actor.has_perm(FINAL_GRADING_DECISION_PERMISSION):
        raise ValidationError(
            {"actor": [AUTHORITY_REFUSALS[FINAL_GRADING_DECISION_PERMISSION]]},
        )


def validate_promotion_actor(actor: User) -> None:
    if not actor.has_perm(PROMOTE_STUDENT_PERMISSION):
        raise ValidationError(
            {"actor": [AUTHORITY_REFUSALS[PROMOTE_STUDENT_PERMISSION]]},
        )


def validate_outcome_can_be_finalised(outcome: CandidateOutcome) -> None:
    """The rules about the outcome itself, whoever is deciding it."""
    validate_outcome_assessment_state(outcome)
    if outcome.status != CandidateOutcome.Status.PROPOSED:
        raise ValidationError(
            {"status": ["Only proposed candidate outcomes can be finalised."]},
        )
    if outcome.candidate.session.status != GradingSession.Status.LOCKED:
        raise ValidationError(
            {"session": ["Final decisions can only be made in locked sessions."]},
        )
    # Read from the prefetched register when there is one.
    if not outcome.proposals.all():
        raise ValidationError(
            {"proposed_outcome": ["Proposed outcome is required before finalisation."]},
        )


def outcome_can_be_finalised(outcome: CandidateOutcome) -> bool:
    try:
        validate_outcome_can_be_finalised(outcome)
    except ValidationError:
        return False
    return True


@transaction.atomic
def finalise_candidate_outcome(
    outcome: CandidateOutcome,
    final_outcome: str,
    decision_notes: str,
    conditional_requirements: str,
    actor: User,
) -> CandidateOutcome:
    validate_final_decision_actor(actor)
    locked_outcome = lock_outcome(outcome.pk)
    validate_outcome_can_be_finalised(locked_outcome)
    _validate_outcome_choice(final_outcome, "final_outcome")

    cleaned_conditions = (conditional_requirements or "").strip()
    if final_outcome == CandidateOutcome.Outcome.CONDITIONAL:
        if not cleaned_conditions:
            raise ValidationError(
                {"conditional_requirements": [CONDITIONS_REQUIRED_MESSAGE]},
            )
    elif cleaned_conditions:
        raise ValidationError(
            {"conditional_requirements": [CONDITIONS_BLANK_MESSAGE]},
        )

    # Recorded, so nobody's staged copy of this decision is wanted any more.
    StagedDecision.objects.filter(outcome=locked_outcome).delete()
    locked_outcome.final_outcome = final_outcome
    locked_outcome.decision_notes = decision_notes
    locked_outcome.conditional_requirements = cleaned_conditions
    locked_outcome.decided_by = actor
    locked_outcome.decided_by_title = title_of(actor)
    locked_outcome.decided_at = timezone.now()
    locked_outcome.status = CandidateOutcome.Status.FINALISED
    locked_outcome.save()
    proposals = register_entries(locked_outcome)
    agreeing = sum(entry["outcome"] == final_outcome for entry in proposals)
    record(
        AuditAction.OUTCOME_FINALISED,
        locked_outcome,
        (
            f"Final decision {_outcome_label(final_outcome)} recorded for "
            f"{student_label(locked_outcome.candidate.student)}"
            + (
                f", as {agreeing} of {len(proposals)} "
                f"proposal{'' if len(proposals) == 1 else 's'}."
                if agreeing
                else ", overriding every proposal."
            )
        ),
        actor=actor,
        metadata={
            "proposals": proposals,
            "final_outcome": final_outcome,
            "overrode_proposal": not agreeing,
            **grading_context(locked_outcome.candidate),
        },
    )
    return locked_outcome


STALE_STAGED_CHANGE_MESSAGE = "A newer change to this decision has already been saved."


def _newer_staged_change(
    outcome: CandidateOutcome,
    actor: User,
    revision: int,
) -> StagedDecision | None:
    """The actor's staged row for this outcome, locked, or None if there is
    none; refuses a change no newer than the one it holds."""
    staged = (
        StagedDecision.objects.select_for_update()
        .filter(outcome=outcome, author=actor)
        .first()
    )
    if staged is not None and revision <= staged.revision:
        raise ValidationError({"revision": [STALE_STAGED_CHANGE_MESSAGE]})
    return staged


@transaction.atomic
def stage_final_decision(
    outcome: CandidateOutcome,
    final_outcome: str,
    decision_notes: str,
    conditional_requirements: str,
    actor: User,
    revision: int,
) -> StagedDecision:
    """Keep the actor's chosen decision, unrecorded, until they record it.

    `revision` only goes up: a change no newer than the kept one is refused,
    so a save that arrives after a later one cannot undo it.

    Not audited: it decides nothing and changes no record. Recording it is
    what is audited, by finalise_candidate_outcome.
    """
    validate_final_decision_actor(actor)
    locked_outcome = lock_outcome(outcome.pk)
    if not outcome_can_be_finalised(locked_outcome):
        raise ValidationError(
            {"status": ["This candidate's decision can no longer be staged."]},
        )
    _validate_outcome_choice(final_outcome, "final_outcome")
    staged = _newer_staged_change(locked_outcome, actor, revision)
    if staged is None:
        staged = StagedDecision(outcome=locked_outcome, author=actor)
    staged.final_outcome = final_outcome
    staged.decision_notes = decision_notes
    staged.conditional_requirements = conditional_requirements
    staged.revision = revision
    staged.discarded = False
    staged.save()
    return staged


@transaction.atomic
def discard_staged_decision(
    outcome: CandidateOutcome,
    actor: User,
    revision: int,
) -> None:
    """Take the actor's staged decision for this outcome off.

    The row stays, marked discarded and carrying `revision`, so an older save
    still on its way is refused when it arrives instead of bringing the
    decision back.
    """
    validate_final_decision_actor(actor)
    locked_outcome = lock_outcome(outcome.pk)
    if not outcome_can_be_finalised(locked_outcome):
        # Nothing can be staged here any more, so no late save can land: as
        # before, whatever is left simply goes.
        StagedDecision.objects.filter(outcome=locked_outcome, author=actor).delete()
        return
    staged = _newer_staged_change(locked_outcome, actor, revision)
    if staged is None:
        staged = StagedDecision(outcome=locked_outcome, author=actor)
    staged.final_outcome = ""
    staged.decision_notes = ""
    staged.conditional_requirements = ""
    staged.revision = revision
    staged.discarded = True
    staged.save()


def staged_decisions_for_session(
    session_id: int,
    actor: User,
) -> QuerySet[StagedDecision]:
    """
    The actor's own staged decisions in a session that can still be recorded,
    with those taken off (`discarded`), whose revisions still count.
    """
    validate_final_decision_actor(actor)
    return StagedDecision.objects.filter(
        author=actor,
        outcome__candidate__session_id=session_id,
        outcome__in=CandidateOutcome.objects.can_be_finalised(),
    ).order_by("outcome_id")


def validate_promotion_eligibility(
    *,
    outcome: CandidateOutcome,
    candidate: GradingCandidate,
    assessment: CandidateAssessment,
    student: Student,
    facts: PromotionEligibilityFacts | None = None,
) -> tuple[Rank, Rank]:
    if (
        outcome.pk in facts.promoted_outcomes
        if facts is not None
        else Promotion.objects.filter(outcome=outcome).exists()
    ):
        raise ValidationError({"outcome": ["Outcome already has a promotion."]})
    if (
        candidate.pk in facts.promoted_candidates
        if facts is not None
        else Promotion.objects.filter(grading_candidate=candidate).exists()
    ):
        raise ValidationError(
            {"grading_candidate": ["Grading candidate already has a promotion."]},
        )
    if outcome.status != CandidateOutcome.Status.FINALISED:
        raise ValidationError(
            {"status": ["Only finalised candidate outcomes can be promoted."]},
        )
    if outcome.final_outcome != CandidateOutcome.Outcome.PASS:
        raise ValidationError({"final_outcome": ["Only a pass can be promoted."]})
    if candidate.is_stripe_grading:
        raise ValidationError({"candidate": [STRIPE_NOT_PROMOTED_MESSAGE]})
    if candidate.is_withdrawn:
        raise ValidationError(
            {"candidate": ["Withdrawn candidates cannot be promoted."]},
        )
    if candidate.status != GradingCandidate.Status.COMPLETED:
        raise ValidationError(
            {"candidate": ["Candidate must be completed before promotion."]},
        )
    if assessment.status != CandidateAssessment.Status.COMPLETED:
        raise ValidationError(
            {"assessment": ["Assessment must be completed before promotion."]},
        )
    if candidate.session.status not in PROMOTION_SESSION_STATUSES:
        raise ValidationError(
            {"session": ["Promotions require a locked or completed grading session."]},
        )

    from_rank = student.current_rank
    to_rank = candidate.testing_for_rank
    if from_rank == to_rank:
        raise ValidationError(
            {"to_rank": [PROMOTION_SAME_RANK_MESSAGE]},
        )
    if facts is not None:
        next_rank_id = facts.next_rank_ids.get(from_rank.pk)
    else:
        next_rank = get_next_active_rank(from_rank)
        next_rank_id = next_rank.pk if next_rank is not None else None
    if next_rank_id is None:
        raise ValidationError({"to_rank": [NO_NEXT_RANK_MESSAGE]})
    if to_rank.pk != next_rank_id:
        raise ValidationError(
            {
                "to_rank": [
                    "Candidate testing-for rank is no longer the next active "
                    "rank after the student's current rank.",
                ],
            },
        )
    # The promotion writes the rank directly, past Student.clean(), so the
    # rule that a black belt holds a black belt ID is checked here too: the
    # ID WKSA handed out at the national grading is recorded first.
    if (
        to_rank.category == Rank.Category.BLACK_BELT
        and wksa_ids.form_of(student.wksa_id) is not wksa_ids.BLACK_BELT_ID
    ):
        raise ValidationError(
            {
                "student": [
                    f"Record {student.first_name} {student.last_name}'s black "
                    "belt ID, such as A-20819, before promoting them to "
                    f"{to_rank.name}.",
                ],
            },
        )
    return from_rank, to_rank


def promotion_eligibility_for_session(session_id: int) -> list[dict[str, object]]:
    """Use command-time policy for the ledger, with bounded query count."""
    candidates = GradingCandidate.objects.filter(session_id=session_id).select_related(
        "session",
        "student__current_rank",
        "from_rank",
        "testing_for_rank",
        "assessment",
        "outcome",
    )
    promoted = list(
        Promotion.objects.filter(grading_candidate__session_id=session_id).values_list(
            "outcome_id", "grading_candidate_id"
        )
    )
    facts = PromotionEligibilityFacts(
        promoted_outcomes=frozenset(outcome_id for outcome_id, _ in promoted),
        promoted_candidates=frozenset(candidate_id for _, candidate_id in promoted),
        next_rank_ids=Rank.objects.next_rank_ids(),
    )
    answer: list[dict[str, object]] = []
    for candidate in candidates:
        outcome = getattr(candidate, "outcome", None)
        assessment = getattr(candidate, "assessment", None)
        reason = ""
        if outcome is None:
            reason = "Outcome pending finalisation."
        elif assessment is None:
            reason = "Candidate has no assessment."
        else:
            try:
                validate_promotion_eligibility(
                    outcome=outcome,
                    candidate=candidate,
                    assessment=assessment,
                    student=candidate.student,
                    facts=facts,
                )
            except ValidationError as exc:
                reason = next(iter(exc.message_dict.values()))[0]
        answer.append(
            {
                "candidate": candidate.pk,
                "outcome": outcome.pk if outcome is not None else None,
                "eligible": not reason,
                "reason": reason,
            }
        )
    return answer


@transaction.atomic
def promote_candidate(
    outcome: CandidateOutcome,
    actor: User,
    notes: str = "",
) -> Promotion:
    """Promote a candidate whose outcome was a finalised PASS, dated the
    grading it came from."""
    validate_promotion_actor(actor)
    locked_outcome = lock_outcome(outcome.pk)
    locked_candidate = lock_candidate(locked_outcome.candidate_id)
    locked_assessment = lock_assessment(locked_outcome.assessment_id)
    locked_student = lock_student(locked_candidate.student_id)
    candidate_effective_date = locked_candidate.session.grading_date
    from_rank, to_rank = validate_promotion_eligibility(
        outcome=locked_outcome,
        candidate=locked_candidate,
        assessment=locked_assessment,
        student=locked_student,
    )

    try:
        promotion = Promotion.objects.create(
            student=locked_student,
            outcome=locked_outcome,
            grading_candidate=locked_candidate,
            from_rank=from_rank,
            to_rank=to_rank,
            promoted_by=actor,
            effective_date=candidate_effective_date,
            notes=notes,
        )
    except IntegrityError as exc:
        if not unique_violation_on(exc, Promotion):
            raise
        raise ValidationError(
            {"promotion": ["Outcome or grading candidate already has a promotion."]},
        ) from exc

    Student.objects.filter(pk=locked_student.pk).update(current_rank=to_rank)
    locked_student.current_rank = to_rank
    record(
        AuditAction.PROMOTION_RECORDED,
        promotion,
        (
            f"{student_label(locked_student, first=True)} promoted from "
            f"{from_rank.name} to {to_rank.name}."
        ),
        actor=actor,
        metadata={
            "from_rank": from_rank.code,
            "to_rank": to_rank.code,
            "effective_date": str(candidate_effective_date),
            "outcome": str(locked_outcome.pk),
            **grading_context(locked_candidate),
        },
    )
    return Promotion.objects.select_related(
        "student__current_rank",
        "outcome",
        "grading_candidate__session",
        "from_rank",
        "to_rank",
        "promoted_by",
    ).get(pk=promotion.pk)


@transaction.atomic
def bulk_promote_candidates(
    *,
    outcomes: Sequence[CandidateOutcome],
    actor: User,
) -> tuple[list[Promotion], dict[str, list[str]]]:
    """Promote every outcome, independently of the others.

    Built for a Master clearing a whole cohort at once: any number of
    finalised PASS outcomes, from one to an entire session, promoted in a
    single request. One outcome that is not eligible (not finalised, not a
    PASS, already promoted) does not block the rest.

    Every session and student is locked before the first row: taken row by
    row, the students would be locked in row order, which is how two
    batches - or a batch and a session cleanup - came to hold each other's
    students.
    """
    pinned = lock_sessions_of(
        CandidateOutcome,
        [outcome.pk for outcome in outcomes],
        "candidate__session_id",
    )
    lock_students(
        CandidateOutcome.objects.filter(pk__in=pinned).values_list(
            "candidate__student_id",
            flat=True,
        ),
    )

    def promote(outcome: CandidateOutcome) -> Promotion:
        require_pinned(outcome.pk, pinned, "outcome")
        return promote_candidate(outcome, actor=actor)

    return each_independently(outcomes, promote, key=lambda outcome: outcome.pk)
