"""The proposal register: each instructor's own proposal for a candidate, kept
beside the others, most senior rank first."""

from __future__ import annotations

from typing import Any, cast

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from pytest_django.fixtures import DjangoAssertNumQueries

from accounts.groups import ADMINISTRATOR_GROUP, GROUP_PERMISSIONS, INSTRUCTOR_GROUP
from accounts.models import User
from accounts.people import title_of
from accounts.services import delete_platform_user
from audit.models import AuditAction, AuditEvent
from gradings.models import (
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
    OutcomeProposal,
    StagedDecision,
)
from gradings.outcome_services import (
    can_propose,
    finalise_candidate_outcome,
    propose_for_candidate,
    stage_final_decision,
)
from gradings.services import transition_grading_session, withdraw_locked_candidate
from gradings.testing import (
    assessment,
    candidate,
    client_for,
    complete_assessment,
    grading_session,
    locked_completed_candidate,
    master,
    override_master,
    rank,
    staff,
)
from kukgrade.test_kept import _refused, _sql
from kukgrade.testing import results

pytestmark = pytest.mark.django_db

PASS = CandidateOutcome.Outcome.PASS
FAIL = CandidateOutcome.Outcome.FAIL
CONDITIONAL = CandidateOutcome.Outcome.CONDITIONAL
TABLE = OutcomeProposal._meta.db_table
# The propose answer: locks, checks, writes, audit and one read of the register.
QUERIES_TO_PROPOSE = 22


def _outcome() -> CandidateOutcome:
    built, generated = locked_completed_candidate()
    return CandidateOutcome.objects.create(
        candidate=built,
        assessment=generated,
        status=CandidateOutcome.Status.PROPOSED,
    )


def _entry(
    outcome: CandidateOutcome, account: User, proposed: str = PASS
) -> OutcomeProposal:
    return OutcomeProposal.objects.create(
        outcome=outcome,
        proposed_by=account,
        rank=account.rank,
        proposed_by_title=title_of(account),
        proposed_outcome=proposed,
        proposed_at=timezone.now(),
    )


# --------------------------------------------------------------------------
# The model
# --------------------------------------------------------------------------


def test_one_entry_per_instructor_per_outcome() -> None:
    outcome = _outcome()
    sbn = staff("one-each@example.com", rank=rank("SBN"))
    first = _entry(outcome, sbn)

    with pytest.raises(ValidationError):
        _entry(outcome, sbn, FAIL)
    # The database holds the same line, past the model's checks.
    first.pk = None
    with pytest.raises(IntegrityError), transaction.atomic():
        OutcomeProposal.objects.bulk_create([first])


def test_finalised_entries_are_kept() -> None:
    outcome = _outcome()
    entry = _entry(outcome, staff("kept-entry@example.com", rank=rank("SBN")))
    finalise_candidate_outcome(outcome, PASS, "", "", master("kept-m@example.com"))

    entry.proposal_notes = "Changed after the decision."
    with pytest.raises(ValidationError):
        entry.save()
    with pytest.raises(ValidationError):
        entry.delete()
    with pytest.raises(ValidationError):
        OutcomeProposal.objects.filter(pk=entry.pk).update(proposal_notes="y")
    _refused(f"UPDATE {TABLE} SET proposal_notes = 'y' WHERE id = %s", entry.pk)  # noqa: S608
    _refused(f"DELETE FROM {TABLE} WHERE id = %s", entry.pk)  # noqa: S608


def test_a_proposal_never_moves_to_another_outcome_or_proposer() -> None:
    """An undecided entry cannot be carried onto a recorded decision, nor
    handed to another instructor: the register a decision rests on only
    grows by proposing, and only before the decision."""
    decided = _outcome()
    _entry(decided, staff("move-kept@example.com", rank=rank("SBN")))
    finalise_candidate_outcome(decided, PASS, "", "", master("move-m@example.com"))
    open_one = _outcome()
    mover = staff("move-me@example.com", rank=rank("JKN"))
    entry = _entry(open_one, mover)
    other = staff("move-other@example.com", rank=rank("KSN"))

    _refused(
        f"UPDATE {TABLE} SET outcome_id = %s WHERE id = %s",  # noqa: S608
        decided.pk,
        entry.pk,
    )
    _refused(
        f"UPDATE {TABLE} SET proposed_by_id = %s WHERE id = %s",  # noqa: S608
        str(other.pk),
        entry.pk,
    )
    entry.refresh_from_db()
    assert (entry.outcome_id, entry.proposed_by_id) == (open_one.pk, mover.pk)
    assert decided.proposals.count() == 1


def test_entries_before_the_decision_change_freely() -> None:
    outcome = _outcome()
    entry = _entry(outcome, staff("free-entry@example.com", rank=rank("SBN")))

    entry.proposal_notes = "Revised."
    entry.save()
    _sql(f"UPDATE {TABLE} SET proposal_notes = 'y' WHERE id = %s", entry.pk)  # noqa: S608
    _sql(f"DELETE FROM {TABLE} WHERE id = %s", entry.pk)  # noqa: S608
    assert not OutcomeProposal.objects.filter(pk=entry.pk).exists()


def test_register_order() -> None:
    outcome = _outcome()
    jkn = _entry(outcome, staff("order-jkn@example.com", rank=rank("JKN")))
    sbn = _entry(outcome, staff("order-sbn@example.com", rank=rank("SBN")))
    unranked = _entry(outcome, staff("order-none@example.com", rank=None))
    ksn_first = _entry(outcome, staff("order-ksn1@example.com", rank=rank("KSN")))
    ksn_second = _entry(outcome, staff("order-ksn2@example.com", rank=rank("KSN")))

    assert list(outcome.proposals.in_register_order()) == [
        sbn,
        ksn_first,
        ksn_second,
        jkn,
        unranked,
    ]


def test_only_instructors_hold_propose() -> None:
    instructor = GROUP_PERMISSIONS[INSTRUCTOR_GROUP]
    administrator = GROUP_PERMISSIONS[ADMINISTRATOR_GROUP]

    assert ("gradings", "add_outcomeproposal") in instructor
    assert ("gradings", "change_outcomeproposal") in instructor
    assert ("gradings", "add_outcomeproposal") not in administrator
    assert ("gradings", "change_outcomeproposal") not in administrator
    # Recording and promoting still change the outcome, for both roles.
    assert ("gradings", "change_candidateoutcome") in administrator
    assert ("gradings", "change_candidateoutcome") in instructor
    assert ("gradings", "add_candidateoutcome") not in instructor
    assert ("gradings", "add_candidateoutcome") not in administrator


# --------------------------------------------------------------------------
# Proposing
# --------------------------------------------------------------------------


def _candidate() -> GradingCandidate:
    return locked_completed_candidate()[0]


def _entry_of(candidate: GradingCandidate, account: User) -> OutcomeProposal:
    return OutcomeProposal.objects.get(
        outcome__candidate=candidate, proposed_by=account
    )


def test_second_instructor_joins_the_register() -> None:
    built = _candidate()
    sbn = staff("join-sbn@example.com", rank=rank("SBN"))
    jkn = staff("join-jkn@example.com", rank=rank("JKN"))

    first = propose_for_candidate(built, PASS, "Strong forms.", sbn)
    second = propose_for_candidate(built, FAIL, "", jkn)

    assert first.pk == second.pk
    assert second.proposals.count() == 2
    kept = _entry_of(built, sbn)
    assert (kept.proposed_outcome, kept.proposal_notes) == (PASS, "Strong forms.")
    assert second.status == CandidateOutcome.Status.PROPOSED


def test_revising_changes_only_your_own_entry() -> None:
    built = _candidate()
    sbn = staff("revise-sbn@example.com", rank=rank("SBN"))
    ksn = staff("revise-ksn@example.com", rank=rank("KSN"))
    propose_for_candidate(built, PASS, "", sbn)
    propose_for_candidate(built, FAIL, "Weak stances.", ksn)
    before = _entry_of(built, sbn)

    propose_for_candidate(built, CONDITIONAL, "Retest one form.", sbn)

    after = _entry_of(built, sbn)
    assert after.proposed_outcome == CONDITIONAL
    assert after.created_at == before.created_at
    assert after.proposed_at > before.proposed_at
    other = _entry_of(built, ksn)
    assert (other.proposed_outcome, other.proposal_notes) == (FAIL, "Weak stances.")


def test_sending_the_same_proposal_again_changes_and_records_nothing() -> None:
    built = _candidate()
    ksn = staff("resend-ksn@example.com", rank=rank("KSN"))
    propose_for_candidate(built, PASS, "Strong forms.", ksn)
    before = _entry_of(built, ksn)
    events = AuditEvent.objects.count()

    ksn.rank = rank("SBN")
    ksn.save()
    propose_for_candidate(built, PASS, " Strong forms. ", ksn)

    after = _entry_of(built, ksn)
    assert (after.proposed_at, after.rank, after.proposed_by_title) == (
        before.proposed_at,
        rank("KSN"),
        "KSN",
    )
    assert AuditEvent.objects.count() == events


def test_notes_are_kept_tidied() -> None:
    built = _candidate()
    sbn = staff("tidy-sbn@example.com", rank=rank("SBN"))

    propose_for_candidate(built, PASS, " Strong forms. ", sbn)

    assert _entry_of(built, sbn).proposal_notes == "Strong forms."


def test_new_notes_alone_revise_the_proposal() -> None:
    built = _candidate()
    sbn = staff("notes-sbn@example.com", rank=rank("SBN"))
    propose_for_candidate(built, PASS, "Strong forms.", sbn)
    events = AuditEvent.objects.count()

    propose_for_candidate(built, PASS, "Strong forms and kicks.", sbn)

    assert _entry_of(built, sbn).proposal_notes == "Strong forms and kicks."
    assert AuditEvent.objects.count() == events + 1
    event = _events(AuditAction.OUTCOME_PROPOSED)[-1]
    assert event.summary == "Proposal kept as Pass, its notes changed."


def test_revising_after_promotion_takes_the_new_rank() -> None:
    built = _candidate()
    instructor = staff("promoted@example.com", rank=rank("KSN"))
    propose_for_candidate(built, PASS, "", instructor)
    assert _entry_of(built, instructor).proposed_by_title == "KSN"

    instructor.rank = rank("SBN")
    instructor.save()
    propose_for_candidate(built, FAIL, "", instructor)

    entry = _entry_of(built, instructor)
    assert (entry.rank, entry.proposed_by_title) == (rank("SBN"), "SBN")


def test_promotion_without_revision_keeps_the_register_order() -> None:
    built = _candidate()
    ksn = staff("still-ksn@example.com", rank=rank("KSN"))
    jkn = staff("later-sbn@example.com", rank=rank("JKN"))
    propose_for_candidate(built, PASS, "", ksn)
    outcome = propose_for_candidate(built, FAIL, "", jkn)

    jkn.rank = rank("SBN")
    jkn.save()

    served = [entry.proposed_by for entry in outcome.proposals.in_register_order()]
    assert served == [ksn, jkn]
    assert _entry_of(built, jkn).rank == rank("JKN")


def test_proposing_needs_both_propose_permissions() -> None:
    """Adding and revising one's own proposal are one grant: an instructor
    holding only one of the two is refused, here and on the screens."""
    from django.contrib.auth.models import Permission

    built = _candidate()
    instructor = staff("half-grant@example.com", rank=rank("KSN"))
    instructor.groups.clear()
    instructor.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="gradings", codename="add_outcomeproposal"
        )
    )
    instructor = User.objects.get(pk=instructor.pk)

    assert can_propose(built, instructor) is False
    with pytest.raises(ValidationError, match="Only an instructor can propose"):
        propose_for_candidate(built, PASS, "", instructor)


def test_administrator_cannot_propose() -> None:
    built = _candidate()
    administrator = staff("no-propose@example.com", role=User.Role.ADMINISTRATOR)

    with pytest.raises(ValidationError, match="Only an instructor can propose"):
        propose_for_candidate(built, PASS, "", administrator)

    assert not CandidateOutcome.objects.filter(candidate=built).exists()
    assert can_propose(built, administrator) is False


def test_can_propose_while_the_session_is_locked_and_undecided() -> None:
    built = _candidate()
    instructor = staff("may-propose@example.com", rank=rank("KSN"))

    def fresh() -> GradingCandidate:
        return GradingCandidate.objects.get(pk=built.pk)

    assert can_propose(fresh(), instructor) is True
    outcome = propose_for_candidate(built, PASS, "", instructor)
    assert can_propose(fresh(), instructor) is True

    finalise_candidate_outcome(outcome, PASS, "", "", master("may-m@example.com"))
    assert can_propose(fresh(), instructor) is False


def test_proposal_refused_once_final() -> None:
    built = _candidate()
    propose_for_candidate(
        built, PASS, "", staff("final-a@example.com", rank=rank("SBN"))
    )
    finalise_candidate_outcome(
        built.outcome, PASS, "", "", master("final-m@example.com")
    )

    with pytest.raises(ValidationError, match="A final decision cannot be proposed"):
        propose_for_candidate(
            built, FAIL, "", staff("final-b@example.com", rank=rank("JKN"))
        )
    assert built.outcome.proposals.count() == 1


def test_finalise_needs_an_entry() -> None:
    outcome = _outcome()

    with pytest.raises(
        ValidationError, match="Proposed outcome is required before finalisation."
    ):
        finalise_candidate_outcome(
            outcome, PASS, "", "", master("no-entry-m@example.com")
        )


# --------------------------------------------------------------------------
# What the log keeps
# --------------------------------------------------------------------------


def _events(action: str) -> list[AuditEvent]:
    return list(AuditEvent.objects.filter(action=action).order_by("pk"))


def test_proposal_event_names_only_that_instructor() -> None:
    built = _candidate()
    sbn = staff("event-sbn@example.com", rank=rank("SBN"))
    jkn = staff("event-jkn@example.com", rank=rank("JKN"))
    propose_for_candidate(built, PASS, "", sbn)

    propose_for_candidate(built, FAIL, "Missed the second form.", jkn)

    event = _events(AuditAction.OUTCOME_PROPOSED)[-1]
    assert event.actor == jkn
    assert event.metadata["before"]["proposed_outcome"] is None
    assert event.metadata["after"]["proposed_outcome"] == FAIL
    assert event.metadata["after"]["proposed_by"] == str(jkn.pk)
    assert "proposal_notes" in event.metadata["changed_fields"]
    assert "Missed the second form" not in str(event.metadata) + event.summary
    assert event.summary == "Outcome proposed as Fail."

    propose_for_candidate(built, CONDITIONAL, "", jkn)

    revised = _events(AuditAction.OUTCOME_PROPOSED)[-1]
    assert revised.metadata["before"]["proposed_outcome"] == FAIL
    assert revised.summary.endswith(", revising their earlier Fail.")


def _three_proposals() -> tuple[GradingCandidate, list[User]]:
    built = _candidate()
    sbn = staff("three-sbn@example.com", rank=rank("SBN"))
    ksn = staff("three-ksn@example.com", rank=rank("KSN"))
    jkn = staff("three-jkn@example.com", rank=rank("JKN"))
    # Proposed junior first: the event lists them senior first.
    propose_for_candidate(built, PASS, "", jkn)
    propose_for_candidate(built, FAIL, "", ksn)
    propose_for_candidate(built, PASS, "", sbn)
    return built, [sbn, ksn, jkn]


def test_finalise_event_lists_the_register() -> None:
    built, (sbn, ksn, jkn) = _three_proposals()

    finalise_candidate_outcome(
        built.outcome, PASS, "", "", master("register-m@example.com")
    )

    event = _events(AuditAction.OUTCOME_FINALISED)[-1]
    assert event.metadata["proposals"] == [
        {"proposed_by": str(sbn.pk), "outcome": PASS},
        {"proposed_by": str(ksn.pk), "outcome": FAIL},
        {"proposed_by": str(jkn.pk), "outcome": PASS},
    ]
    assert event.metadata["overrode_proposal"] is False
    assert event.summary.endswith("as 2 of 3 proposals.")


def test_a_proposal_after_the_master_starts_deciding_arrives_quietly() -> None:
    """Owner, 2026-12-13: a proposal made while the Master is deciding is kept
    and neither refuses nor holds up the decision, which stands regardless;
    the decision's audit event names every proposal held when it was made."""
    built = _candidate()
    sbn = staff("late-sbn@example.com", rank=rank("SBN"))
    jkn = staff("late-jkn@example.com", rank=rank("JKN"))
    deciding = master("late-m@example.com")
    outcome = propose_for_candidate(built, PASS, "", sbn)
    stage_final_decision(outcome, PASS, "", "", deciding, revision=1)

    propose_for_candidate(built, FAIL, "Weak stances.", jkn)
    staged = StagedDecision.objects.get(outcome=outcome, author=deciding)
    assert (staged.final_outcome, staged.revision, staged.discarded) == (PASS, 1, False)
    finalise_candidate_outcome(outcome, PASS, "", "", deciding)

    outcome.refresh_from_db()
    assert outcome.final_outcome == PASS
    event = _events(AuditAction.OUTCOME_FINALISED)[-1]
    assert event.metadata["proposals"] == [
        {"proposed_by": str(sbn.pk), "outcome": PASS},
        {"proposed_by": str(jkn.pk), "outcome": FAIL},
    ]


def test_finalise_event_says_when_it_overrides_every_proposal() -> None:
    built, _ = _three_proposals()

    finalise_candidate_outcome(
        built.outcome, CONDITIONAL, "", "Retest.", master("override-m@example.com")
    )

    event = _events(AuditAction.OUTCOME_FINALISED)[-1]
    assert event.metadata["overrode_proposal"] is True
    assert event.summary.endswith(", overriding every proposal.")


def test_withdrawal_lists_discarded_proposals() -> None:
    built = _candidate()
    sbn = staff("withdraw-sbn@example.com", rank=rank("SBN"))
    jkn = staff("withdraw-jkn@example.com", rank=rank("JKN"))
    propose_for_candidate(built, FAIL, "", jkn)
    propose_for_candidate(built, PASS, "", sbn)

    withdraw_locked_candidate(
        built,
        GradingCandidate.WithdrawalReason.INJURY,
        "",
        override_master("withdraw-m@example.com"),
    )

    event = _events(AuditAction.CANDIDATE_WITHDRAWN)[-1]
    assert event.metadata["discarded_proposals"] == [
        {"proposed_by": str(sbn.pk), "outcome": PASS},
        {"proposed_by": str(jkn.pk), "outcome": FAIL},
    ]
    assert not CandidateOutcome.objects.filter(candidate=built).exists()
    assert not OutcomeProposal.objects.filter(proposed_by__in=[sbn, jkn]).exists()


# --------------------------------------------------------------------------
# What the API serves
# --------------------------------------------------------------------------


def _roster_row(built: GradingCandidate, viewer: User) -> dict[str, Any]:
    url = f"/api/gradings/candidates/?session={built.session_id}"
    [row] = results(client_for(viewer).get(url))
    return cast(dict[str, Any], row)


def test_register_served_senior_first() -> None:
    built = _candidate()
    jkn = staff("served-jkn@example.com", rank=rank("JKN"), first_name="Dee")
    sbn = staff("served-sbn@example.com", rank=rank("SBN"), first_name="Ann")
    propose_for_candidate(built, PASS, "Ready.", jkn)
    propose_for_candidate(built, FAIL, "", sbn)

    outcome = _roster_row(built, jkn)["outcome"]

    names = [entry["proposed_by_name"] for entry in outcome["proposals"]]
    assert names == ["SBN Ann Smith", "JKN Dee Smith"]
    assert [entry["is_mine"] for entry in outcome["proposals"]] == [False, True]
    assert outcome["proposals"][1]["proposal_notes"] == "Ready."
    assert outcome["proposals"][1]["proposed_outcome_display"] == "Pass"
    assert outcome["proposals_disagree"] is True
    assert outcome["my_proposal"]["proposed_by_name"] == "JKN Dee Smith"
    assert (
        _roster_row(built, master("served-m@example.com"))["outcome"]["my_proposal"]
        is None
    )

    propose_for_candidate(built, PASS, "", sbn)
    assert _roster_row(built, jkn)["outcome"]["proposals_disagree"] is False


def test_rankless_instructor_sorts_last() -> None:
    built = _candidate()
    propose_for_candidate(built, PASS, "", staff("last-none@example.com", rank=None))
    propose_for_candidate(
        built, PASS, "", staff("last-jkn@example.com", rank=rank("JKN"))
    )

    proposals = _roster_row(built, master("last-m@example.com"))["outcome"]["proposals"]

    assert [entry["proposed_by_name"] for entry in proposals] == [
        "JKN Jane Smith",
        "Jane Smith",
    ]


def test_closed_proposer_still_named() -> None:
    built = _candidate()
    proposer = staff("closed@example.com", rank=rank("KSN"), first_name="Bo")
    propose_for_candidate(built, PASS, "", proposer)
    delete_platform_user(
        proposer, actor=staff("closer@example.com", role="administrator")
    )

    [entry] = _roster_row(built, master("closed-m@example.com"))["outcome"]["proposals"]

    assert entry["proposed_by_name"] == "KSN Bo Smith"


def test_next_action_by_viewer() -> None:
    built = _candidate()
    proposer = staff("next-sbn@example.com", rank=rank("SBN"))
    other = staff("next-jkn@example.com", rank=rank("JKN"))
    administrator = staff("next-admin@example.com", role="administrator")
    decider = master("next-m@example.com")

    row = _roster_row(built, administrator)
    assert (row["next_action"], row["can_propose"]) == ("VIEW_ASSESSMENT", False)
    row = _roster_row(built, other)
    assert (row["next_action"], row["can_propose"]) == ("PROPOSE_OUTCOME", True)

    propose_for_candidate(built, PASS, "", proposer)

    assert _roster_row(built, other)["next_action"] == "PROPOSE_OUTCOME"
    row = _roster_row(built, proposer)
    assert (row["next_action"], row["can_propose"]) == ("REVIEW_PROPOSAL", True)
    row = _roster_row(built, decider)
    assert (row["next_action"], row["can_propose"]) == ("REVIEW_DECISION", True)
    row = _roster_row(built, administrator)
    assert (row["next_action"], row["can_propose"]) == ("REVIEW_PROPOSAL", False)


def test_administrator_refused_propose_api() -> None:
    built = _candidate()
    administrator = staff("api-admin@example.com", role="administrator")

    response = client_for(administrator).post(
        f"/api/gradings/candidates/{built.pk}/propose-outcome/",
        {"proposed_outcome": PASS},
        format="json",
    )

    assert response.status_code == 403
    assert not CandidateOutcome.objects.filter(candidate=built).exists()


def test_propose_api_returns_the_register() -> None:
    built = _candidate()
    sbn = staff("api-sbn@example.com", rank=rank("SBN"))
    propose_for_candidate(built, FAIL, "", sbn)
    jkn = staff("api-jkn@example.com", rank=rank("JKN"))

    response = client_for(jkn).post(
        f"/api/gradings/candidates/{built.pk}/propose-outcome/",
        {"proposed_outcome": PASS, "proposal_notes": "Good."},
        format="json",
    )

    assert response.status_code == 200, response.json()
    body = response.json()
    assert [entry["proposed_outcome"] for entry in body["proposals"]] == [FAIL, PASS]
    assert body["my_proposal"]["proposal_notes"] == "Good."
    assert body["my_proposal"]["id"] == _entry_of(built, jkn).pk
    assert [entry["id"] for entry in body["proposals"]] == [
        _entry_of(built, sbn).pk,
        _entry_of(built, jkn).pk,
    ]


def test_propose_api_sent_twice_records_once() -> None:
    built = _candidate()
    sbn = staff("twice-sbn@example.com", rank=rank("SBN"))
    url = f"/api/gradings/candidates/{built.pk}/propose-outcome/"
    client_for(sbn).post(url, {"proposed_outcome": PASS}, format="json")
    events = AuditEvent.objects.count()

    again = client_for(sbn).post(
        url, {"proposed_outcome": PASS, "proposal_notes": " "}, format="json"
    )

    assert again.status_code == 200, again.json()
    assert [entry["proposed_outcome"] for entry in again.json()["proposals"]] == [PASS]
    assert AuditEvent.objects.count() == events


def test_propose_answer_costs_no_query_per_entry(
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    built = _candidate()
    for code in ("SBN", "KSN", "JKN"):
        propose_for_candidate(
            built, PASS, "", staff(f"answer-{code}@example.com", rank=rank(code))
        )
    last = staff("answer-last@example.com", rank=rank("KSN"))
    client = client_for(last)
    url = f"/api/gradings/candidates/{built.pk}/propose-outcome/"
    client.post(url, {"proposed_outcome": PASS}, format="json")

    with django_assert_max_num_queries(QUERIES_TO_PROPOSE):
        response = client.post(url, {"proposed_outcome": FAIL}, format="json")

    assert len(response.json()["proposals"]) == 4


def test_the_roster_asks_once_per_row_whether_the_viewer_may_propose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = grading_session(status=GradingSession.Status.OPEN)
    for _ in range(3):
        complete_assessment(assessment(candidate=candidate(session=session)))
    transition_grading_session(session, GradingSession.Status.LOCKED)
    viewer = staff("asks-once@example.com", rank=rank("KSN"))
    asked: list[int] = []

    def counting(candidate: GradingCandidate, user: User) -> bool:
        asked.append(candidate.pk)
        return can_propose(candidate, user)

    monkeypatch.setattr("gradings.serializers.can_propose", counting)
    response = client_for(viewer).get(f"/api/gradings/candidates/?session={session.pk}")

    assert len(results(response)) == 3
    assert len(asked) == 3


def test_the_roster_costs_no_query_per_entry(
    django_assert_max_num_queries: DjangoAssertNumQueries,
) -> None:
    session = grading_session(status=GradingSession.Status.OPEN)
    built = [candidate(session=session) for _ in range(5)]
    for each in built:
        complete_assessment(assessment(candidate=each))
    transition_grading_session(session, GradingSession.Status.LOCKED)
    proposers = [
        staff(f"cost-{code}@example.com", rank=rank(code)) for code in ("SBN", "JKN")
    ]
    for each in built:
        for proposer in proposers:
            propose_for_candidate(each, PASS, "Ready.", proposer)
    client = client_for(proposers[1])
    url = f"/api/gradings/candidates/?session={session.pk}"
    client.get(url)

    with django_assert_max_num_queries(13):
        response = client.get(url)

    assert all(len(row["outcome"]["proposals"]) == 2 for row in results(response))


def test_features_promises_the_register() -> None:
    """docs/features.md, step 5: nobody's proposal replaces another's, and
    everyone who can open the grading, administrators too, sees every
    proposal, most senior rank first."""
    from accounts.permissions_table import FEATURES_DOC

    text = " ".join(FEATURES_DOC.read_text().split())
    assert "nobody's proposal replaces another's" in text
    assert "most senior rank first" in text
    assert "Everyone who can open the grading" in text
    assert "is kept but holds nothing up" in text

    built = _candidate()
    sbn = staff("promise-sbn@example.com", rank=rank("SBN"))
    jkn = staff("promise-jkn@example.com", rank=rank("JKN"))
    propose_for_candidate(built, PASS, "", sbn)
    outcome = propose_for_candidate(built, FAIL, "", jkn)

    assert _entry_of(built, sbn).proposed_outcome == PASS
    served = [entry.proposed_by for entry in outcome.proposals.in_register_order()]
    assert served == [sbn, jkn]
    administrator = staff("promise-admin@example.com", role="administrator")
    roster = client_for(administrator).get(
        f"/api/gradings/candidates/?session={built.session_id}"
    )
    assert roster.status_code == 200, roster.json()
    row = next(row for row in results(roster) if row["id"] == built.pk)
    assert [entry["proposed_outcome"] for entry in row["outcome"]["proposals"]] == [
        PASS,
        FAIL,
    ]


def test_api_md_names_the_register_fields() -> None:
    """docs/api.md tells an integrator that each call keeps the caller's own entry
    and which fields serve the register."""
    from pathlib import Path

    from gradings.serializers import CandidateOutcomeSerializer

    api = Path(__file__).resolve().parents[2] / "docs" / "api.md"
    text = " ".join(api.read_text().split())
    served = CandidateOutcomeSerializer().fields
    for field in ("proposals", "proposals_disagree", "my_proposal"):
        assert field in served
        assert f"`{field}`" in text
    assert "`can_propose`" in text
    assert "a later call revises it" not in text


def test_deleting_an_assessment_lists_the_proposals_it_discards() -> None:
    from gradings.assessment_services import delete_candidate_assessment

    built = _candidate()
    sbn = staff("deleted-sbn@example.com", rank=rank("SBN"))
    jkn = staff("deleted-jkn@example.com", rank=rank("JKN"))
    propose_for_candidate(built, PASS, "Strong.", sbn)
    outcome = propose_for_candidate(built, FAIL, "", jkn)
    admin = staff("deleted-admin@example.com", role=User.Role.ADMINISTRATOR)

    delete_candidate_assessment(outcome.assessment, admin)

    event = AuditEvent.objects.get(action=AuditAction.ASSESSMENT_DELETED)
    assert event.metadata["discarded_proposals"] == [
        {"proposed_by": str(sbn.pk), "outcome": PASS},
        {"proposed_by": str(jkn.pk), "outcome": FAIL},
    ]
    assert "Strong." not in str(event.metadata)


def test_deleting_a_session_lists_each_candidates_discarded_proposals() -> None:
    from gradings.services import delete_grading_session

    built = _candidate()
    sbn = staff("gone-sbn@example.com", rank=rank("SBN"))
    jkn = staff("gone-jkn@example.com", rank=rank("JKN"))
    propose_for_candidate(built, PASS, "", jkn)
    propose_for_candidate(built, CONDITIONAL, "Retest.", sbn)
    admin = staff("gone-admin@example.com", role=User.Role.ADMINISTRATOR)

    delete_grading_session(built.session, actor=admin)

    event = AuditEvent.objects.get(action=AuditAction.SESSION_DELETED)
    (removed,) = event.metadata["cascaded_candidates"]
    assert removed["id"] == built.pk
    assert removed["discarded_proposals"] == [
        {"proposed_by": str(sbn.pk), "outcome": CONDITIONAL},
        {"proposed_by": str(jkn.pk), "outcome": PASS},
    ]
    assert "Retest." not in str(event.metadata)
