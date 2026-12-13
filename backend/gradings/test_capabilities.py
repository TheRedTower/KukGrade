"""What the server says may be done now, so the screens hold no lifecycle
rules of their own (audit 5.1-5.3): each flag follows the same rule the write
it stands for checks."""

from __future__ import annotations

import itertools
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from gradings.assessment_services import generate_candidate_assessment
from gradings.models import (
    CandidateAssessment,
    CandidateAssessmentItem,
    GradingCandidate,
    GradingSession,
)
from gradings.services import apply_candidate_update, session_may_move_to
from gradings.testing import (
    assessment,
    auth_client,
    candidate,
    complete_assessment,
    grading_session,
    locked_completed_candidate,
    override_master,
    start_assessment,
    student,
    user,
)
from kukgrade.testing import results

pytestmark = pytest.mark.django_db

Status = GradingSession.Status
MOVES = ("can_open", "can_lock", "can_complete", "can_cancel")
_readers = itertools.count()


def reader() -> Any:
    return auth_client(f"capability-reader-{next(_readers)}@example.com")


def session_as_served(session: GradingSession, client: Any = None) -> dict[str, Any]:
    client = client or reader()
    response = client.get(f"/api/gradings/sessions/{session.pk}/")
    assert response.status_code == 200
    return dict(response.json())


@pytest.mark.parametrize(
    ("status", "moves", "roster_open", "marking_open"),
    [
        (Status.DRAFT, {"can_open", "can_cancel"}, True, False),
        (Status.OPEN, {"can_lock", "can_cancel"}, True, True),
        (Status.LOCKED, {"can_complete"}, False, False),
        (Status.COMPLETED, set(), False, False),
        (Status.CANCELLED, set(), False, False),
    ],
)
def test_a_session_serves_the_moves_its_status_allows(
    status: str,
    moves: set[str],
    roster_open: bool,
    marking_open: bool,
) -> None:
    served = session_as_served(grading_session(status=status))

    assert {move for move in MOVES if served[move]} == moves
    assert served["roster_open"] is roster_open
    assert served["marking_open"] is marking_open
    assert served["decisions_open"] is (status == Status.LOCKED)
    assert served["cancel_reason_required"] is (status == Status.LOCKED)
    assert served["marking_begun"] is (status != Status.DRAFT)
    assert served["results_open"] is (status in {Status.LOCKED, Status.COMPLETED})


def test_a_session_serves_whether_work_is_recorded_in_it() -> None:
    session = grading_session(status=Status.OPEN)
    registered = candidate(session=session)
    prepared = assessment(candidate=registered)

    assert session_as_served(session)["has_recorded_work"] is False

    start_assessment(prepared)

    assert session_as_served(session)["has_recorded_work"] is True


def test_cancelling_a_locked_session_is_served_only_to_the_override() -> None:
    session = grading_session(status=Status.LOCKED)
    master = auth_client("plain-viewer@example.com")
    override = auth_client("override-viewer@example.com")
    override.force_authenticate(user=override_master("override@example.com"))

    assert session_as_served(session, master)["can_cancel"] is False
    assert session_as_served(session, override)["can_cancel"] is True


def test_no_move_is_offered_to_someone_who_may_not_change_sessions() -> None:
    session = grading_session(status=Status.OPEN)
    closed = user("closed-viewer@example.com", is_active=False)

    assert not any(
        session_may_move_to(session, target, closed) for target in Status.values
    )


def test_a_session_serves_how_many_were_withdrawn() -> None:
    session = grading_session(status=Status.OPEN)
    candidate(session=session)
    candidate(session=session, status=GradingCandidate.Status.WITHDRAWN)

    served = session_as_served(session)

    assert (served["candidate_count"], served["withdrawn_count"]) == (1, 1)


def roster(session: GradingSession, **query: object) -> list[dict[str, Any]]:
    client = reader()
    response = client.get("/api/gradings/candidates/", {"session": session.pk, **query})
    assert response.status_code == 200
    return results(response)


def test_the_roster_filters_withdrawn_candidates_in_the_query() -> None:
    session = grading_session(status=Status.OPEN)
    staying = candidate(session=session)
    gone = candidate(session=session, status=GradingCandidate.Status.WITHDRAWN)

    assert [row["id"] for row in roster(session, withdrawn="false")] == [staying.pk]
    assert [row["id"] for row in roster(session, withdrawn="true")] == [gone.pk]


def test_the_roster_filters_where_each_candidate_stands_in_the_query() -> None:
    """A withdrawn candidate counts as withdrawn whatever their assessment
    says, and one with no assessment yet as not started."""
    session = grading_session(status=Status.OPEN)
    unprepared = candidate(session=session)
    prepared = candidate(session=session, student=student(last_name="Okafor"))
    assessment(candidate=prepared)
    marking = candidate(session=session)
    start_assessment(assessment(candidate=marking))
    marked = candidate(session=session)
    complete_assessment(assessment(candidate=marked))
    absent = candidate(session=session)
    assessment(candidate=absent)
    apply_candidate_update(
        absent,
        status=GradingCandidate.Status.WITHDRAWN,
        withdrawal_reason=GradingCandidate.WithdrawalReason.ABSENT,
        actor=user("withdrawing@example.com", is_superuser=True),
    )

    def standing(progress: str) -> set[int]:
        return {row["id"] for row in roster(session, progress=progress)}

    assert standing("NOT_STARTED") == {unprepared.pk, prepared.pk}
    assert standing("IN_PROGRESS") == {marking.pk}
    assert standing("COMPLETED") == {marked.pk}
    assert standing("WITHDRAWN") == {absent.pk}
    assert standing("SOMEWHERE") == set()
    # With the words too, a candidate must fit both.
    named = {
        row["id"] for row in roster(session, progress="NOT_STARTED", search="okafor")
    }
    assert named == {prepared.pk}
    served = {row["id"]: row["is_withdrawn"] for row in roster(session)}
    assert served == {
        unprepared.pk: False,
        prepared.pk: False,
        marking.pk: False,
        marked.pk: False,
        absent.pk: True,
    }


def test_a_candidate_row_serves_their_first_name() -> None:
    session = grading_session()
    candidate(session=session, student=student(first_name="Morgan", last_name="Lee"))

    [row] = roster(session)

    assert row["student_first_name"] == "Morgan"


def test_who_can_be_marked_absent_and_prepared_follows_the_writes() -> None:
    session = grading_session(status=Status.OPEN)
    unprepared = candidate(session=session)
    prepared = assessment(candidate=candidate(session=session)).candidate
    started = start_assessment(assessment(candidate=candidate(session=session)))
    withdrawn = candidate(session=session, status=GradingCandidate.Status.WITHDRAWN)

    rows = {row["id"]: row for row in roster(session)}

    absent = {pk for pk, row in rows.items() if row["can_be_marked_absent"]}
    preparable = {pk for pk, row in rows.items() if row["can_prepare_assessment"]}
    assert absent == {unprepared.pk, prepared.pk}
    assert preparable == {unprepared.pk}
    assert started.candidate_id not in absent
    assert withdrawn.pk not in preparable


def test_a_candidate_says_why_no_form_can_be_prepared_as_preparing_is_refused() -> None:
    session = grading_session(status=Status.OPEN)
    unprepared = candidate(session=session)
    prepared = assessment(candidate=candidate(session=session)).candidate
    withdrawn = candidate(session=session, status=GradingCandidate.Status.WITHDRAWN)
    locked, _ = locked_completed_candidate()
    closed = candidate(session=grading_session())
    GradingSession.objects.filter(pk=closed.session_id).update(status=Status.LOCKED)
    # Withdrawn in a session that is closed too: the withdrawal is the reason.
    withdrawn_and_closed = candidate(
        session=grading_session(), status=GradingCandidate.Status.WITHDRAWN
    )
    GradingSession.objects.filter(pk=withdrawn_and_closed.session_id).update(
        status=Status.LOCKED
    )

    def served(built: GradingCandidate) -> dict[str, Any]:
        return next(row for row in roster(built.session) if row["id"] == built.pk)

    # Nothing stands in the way, or there is a form already: no reason either way.
    for free in (unprepared, prepared, locked):
        assert served(free)["prepare_assessment_blocked_by"] is None
    for blocked, said in (
        (
            closed,
            "An assessment form can only be prepared while the session is "
            "draft or open.",
        ),
        (withdrawn, "An assessment form cannot be prepared for a withdrawn candidate."),
        (
            withdrawn_and_closed,
            "An assessment form cannot be prepared for a withdrawn candidate.",
        ),
    ):
        row = served(blocked)
        assert (
            row["can_prepare_assessment"],
            row["prepare_assessment_blocked_by"],
        ) == (
            False,
            said,
        )
        blocked.refresh_from_db()
        with pytest.raises(ValidationError) as refused:
            generate_candidate_assessment(
                blocked, user(f"prep-{blocked.pk}@example.com")
            )
        assert refused.value.messages == [said]


def test_nobody_is_marked_absent_or_prepared_once_the_roster_closes() -> None:
    built, _ = locked_completed_candidate()

    [row] = roster(built.session)

    assert row["can_be_marked_absent"] is False
    assert row["can_prepare_assessment"] is False


def assessment_as_served(generated: CandidateAssessment) -> dict[str, Any]:
    response = reader().get(
        "/api/gradings/assessments/",
        {"candidate": generated.candidate_id},
    )
    assert response.status_code == 200
    [served] = results(response)
    return dict(served)


def test_an_assessment_can_be_started_only_when_the_session_is_open() -> None:
    open_one = assessment(
        candidate=candidate(session=grading_session(status=Status.OPEN))
    )
    draft_one = assessment(candidate=candidate(session=grading_session()))

    assert assessment_as_served(open_one)["can_start"] is True
    assert assessment_as_served(draft_one)["can_start"] is False
    assert assessment_as_served(start_assessment(open_one))["can_start"] is False


def withdrawn_after_preparing(session: GradingSession) -> CandidateAssessment:
    generated = assessment(candidate=candidate(session=session))
    apply_candidate_update(
        generated.candidate,
        status=GradingCandidate.Status.WITHDRAWN,
        withdrawal_reason=GradingCandidate.WithdrawalReason.ABSENT,
        actor=user(f"withdrawer-{generated.pk}@example.com"),
    )
    generated.refresh_from_db()
    return generated


def test_an_assessment_says_why_it_cannot_be_started_as_the_start_is_refused() -> None:
    open_session = grading_session(status=Status.OPEN)
    ready = assessment(candidate=candidate(session=open_session))
    draft = assessment(candidate=candidate(session=grading_session()))
    withdrawn = withdrawn_after_preparing(open_session)
    # Withdrawn in a session that is not open either: the withdrawal is the
    # reason, since opening the session would not change it.
    withdrawn_in_draft = withdrawn_after_preparing(grading_session())

    assert assessment_as_served(ready)["start_blocked_by"] is None
    for blocked, said in (
        (draft, "Assessments can only be started in open sessions."),
        (withdrawn, "Withdrawn candidates cannot be assessed."),
        (withdrawn_in_draft, "Withdrawn candidates cannot be assessed."),
    ):
        served = assessment_as_served(blocked)
        assert (served["can_start"], served["start_blocked_by"]) == (False, said)
        with pytest.raises(ValidationError) as refused:
            start_assessment(blocked)
        assert refused.value.messages == [said]


def test_a_started_assessment_gives_no_reason_it_cannot_be_started() -> None:
    started = start_assessment(
        assessment(candidate=candidate(session=grading_session(status=Status.OPEN)))
    )

    served = assessment_as_served(started)

    assert (served["can_start"], served["start_blocked_by"]) == (False, None)


def mark_all(generated: CandidateAssessment, **only: object) -> None:
    generated.items.filter(**only).update(
        result=CandidateAssessmentItem.Result.MET,
        assessor=user(f"marker-{generated.pk}-{len(only)}@example.com"),
        assessed_at=timezone.now(),
    )


def summary(generated: CandidateAssessment) -> dict[str, Any]:
    client = reader()
    response = client.get(f"/api/gradings/assessments/{generated.pk}/summary/")
    assert response.status_code == 200
    return dict(response.json())


def test_the_summary_says_when_the_assessment_can_be_completed() -> None:
    session = grading_session(status=Status.OPEN)
    generated = start_assessment(assessment(candidate=candidate(session=session)))

    assert summary(generated)["can_complete"] is False
    mark_all(generated, required=True)
    assert summary(generated)["can_complete"] is True
    complete_assessment(generated)
    assert summary(generated)["can_complete"] is False


def items(generated: CandidateAssessment) -> dict[int, dict[str, Any]]:
    client = reader()
    response = client.get(
        "/api/gradings/assessment-items/",
        {"assessment": generated.pk, "page_size": 200},
    )
    assert response.status_code == 200
    return {row["id"]: row for row in results(response)}


def test_an_item_says_whether_its_next_change_needs_a_reason() -> None:
    session = grading_session(status=Status.OPEN)
    generated = start_assessment(assessment(candidate=candidate(session=session)))
    marker = auth_client("item-marker@example.com")
    first, second = list(generated.items.order_by("position"))[:2]

    assert items(generated)[first.pk]["reason_required"] is False
    marker.patch(f"/api/gradings/assessment-items/{first.pk}/", {"result": "MET"})
    marker.patch(f"/api/gradings/assessment-items/{second.pk}/", {"result": "MET"})
    marker.patch(
        f"/api/gradings/assessment-items/{second.pk}/",
        {"result": "NOT_ASSESSED", "reason": "Marked the wrong row."},
    )

    served = items(generated)
    # Someone else's mark: changing it says why.
    assert served[first.pk]["reason_required"] is True
    # Cleared by its marker while marking, so it is anyone's to mark again.
    assert served[second.pk]["reason_required"] is False
    # The marker fixing their own mark needs none.
    own = marker.get("/api/gradings/assessment-items/", {"assessment": generated.pk})
    [row] = [r for r in results(own) if r["id"] == first.pk]
    assert row["reason_required"] is False


def test_after_the_lock_every_change_needs_a_reason() -> None:
    _built, generated = locked_completed_candidate()

    assert all(row["reason_required"] for row in items(generated).values())


def test_a_mark_can_be_cleared_unless_a_completed_assessment_needs_it() -> None:
    session = grading_session(status=Status.OPEN)
    generated = start_assessment(assessment(candidate=candidate(session=session)))
    unmarked = generated.items.order_by("position").first()
    assert unmarked is not None and unmarked.required

    # Nothing to clear yet.
    assert items(generated)[unmarked.pk]["can_clear"] is False
    mark_all(generated)
    assert items(generated)[unmarked.pk]["can_clear"] is True
    complete_assessment(generated)
    # A completed assessment keeps its required marks: changed, not emptied.
    assert items(generated)[unmarked.pk]["can_clear"] is False
