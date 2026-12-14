"""A DBN student grades for stripes: each passed grading taken as DBN is a
stripe, counted beside their name, and shows how much of the syllabus
through JKN they met against the 75% needed before the first national
testing (work/specs/black-belt-testing.md)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from django.core.exceptions import ValidationError

from accounts.models import User
from accounts.testing import grant_permission
from gradings.models import (
    STRIPE_NOT_PROMOTED_MESSAGE,
    CandidateAssessmentItem,
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
)
from gradings.outcome_services import promote_candidate
from gradings.read_models import (
    CandidateNextAction,
    candidate_next_action,
    stripe_name,
    stripes_label,
)
from gradings.services import transition_grading_session
from gradings.testing import (
    assessment,
    candidate,
    client_for,
    complete_assessment,
    finalised_outcome,
    grading_session,
    promoter,
    rank,
    student,
    user,
)
from students.models import Student

pytestmark = pytest.mark.django_db


def dbn_grading(
    graded: Student,
    *,
    final: str = CandidateOutcome.Outcome.PASS,
    on: date = date(2026, 3, 1),
    met_share: float = 1.0,
) -> GradingCandidate:
    """A finalised grading taken as DBN, with `met_share` of its items met."""
    session = grading_session(status=GradingSession.Status.OPEN, grading_date=on)
    built = candidate(session=session, student=graded, testing_for_rank=rank("JKN"))
    generated = complete_assessment(assessment(candidate=built))
    items = list(generated.items.order_by("position"))
    unmet = items[round(len(items) * met_share) :]
    CandidateAssessmentItem.objects.filter(pk__in=[i.pk for i in unmet]).update(
        result=CandidateAssessmentItem.Result.NOT_MET,
    )
    transition_grading_session(session, GradingSession.Status.LOCKED)
    built.refresh_from_db()
    finalised_outcome(
        built,
        proposed=final,
        final=final,
        conditional_requirements=(
            "Revise the forms." if final == CandidateOutcome.Outcome.CONDITIONAL else ""
        ),
    )
    transition_grading_session(session, GradingSession.Status.COMPLETED)
    built.refresh_from_db()
    return built


def viewer_get(path: str) -> Any:
    viewer = User.objects.filter(email="stripe-viewer@example.com").first()
    return client_for(viewer or user("stripe-viewer@example.com")).get(path).json()


def test_each_passed_dbn_grading_is_a_stripe_beside_their_name() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    dbn_grading(dbn, on=date(2026, 3, 1))
    dbn_grading(dbn, on=date(2026, 6, 1), final=CandidateOutcome.Outcome.FAIL)
    dbn_grading(dbn, on=date(2026, 9, 1))

    listed = viewer_get(f"/api/students/?search={dbn.wksa_id}")["results"][0]
    assert listed["stripes"] == 2
    assert viewer_get(f"/api/students/{dbn.pk}/")["stripes"] == 2
    dbn.refresh_from_db()
    assert dbn.current_rank.code == "DAHN_BO"  # a stripe never promotes


@pytest.mark.parametrize(
    ("count", "label"),
    [
        (0, "No stripes yet"),
        (1, "1 stripe"),
        (2, "2 stripes"),
        (5, "5 stripes"),
        (6, "5+ stripes"),
        (11, "5+ stripes"),
    ],
)
def test_stripes_read_up_to_five_then_five_plus(count: int, label: str) -> None:
    assert stripes_label(count) == label


def test_a_pass_recorded_later_for_an_earlier_date_never_renumbers_a_stripe() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    june = dbn_grading(dbn, on=date(2026, 6, 1))
    march = dbn_grading(dbn, on=date(2026, 3, 1))

    assert stripe_name(june) == "Stripe 1"
    assert stripe_name(march) == "Stripe 2"


def test_a_dbn_shows_their_stripes_and_readiness_on_the_list_and_their_page() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    dbn_grading(dbn, on=date(2026, 3, 1), met_share=1.0)
    dbn_grading(dbn, on=date(2026, 6, 1), met_share=0.5)

    latest = viewer_get(f"/api/students/{dbn.pk}/grading-history/")["items"][0]
    listed = viewer_get(f"/api/students/?search={dbn.wksa_id}")["results"][0]
    page = viewer_get(f"/api/students/{dbn.pk}/")
    for shown in (listed, page):
        assert shown["stripes_label"] == "2 stripes"
        # The latest grading taken as DBN, as the grading history reads it.
        assert shown["readiness_percent"] == latest["syllabus_met_percent"]
        assert shown["short_of_readiness"] is True


def test_stripes_and_readiness_are_shown_only_to_those_who_may_see_outcomes() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    dbn_grading(dbn)
    account = user("students-only@example.com")
    account.groups.clear()
    account = grant_permission(account, "students.view_student")

    page = client_for(account).get(f"/api/students/{dbn.pk}/").json()
    listed = client_for(account).get(f"/api/students/?search={dbn.wksa_id}")
    for shown in (page, listed.json()["results"][0]):
        assert shown["stripes"] is None
        assert shown["stripes_label"] is None
        assert shown["readiness_percent"] is None
        assert shown["short_of_readiness"] is False


def test_saving_a_dbn_answers_with_their_stripes_and_readiness() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    dbn_grading(dbn, met_share=0.5)
    editor = user("stripe-editor@example.com")

    saved = client_for(editor).patch(
        f"/api/students/{dbn.pk}/", {"first_name": "Morgan"}, format="json"
    )

    assert saved.status_code == 200, saved.content
    latest = viewer_get(f"/api/students/{dbn.pk}/grading-history/")["items"][0]
    assert saved.json()["stripes_label"] == "1 stripe"
    assert saved.json()["readiness_percent"] == latest["syllabus_met_percent"]
    assert saved.json()["short_of_readiness"] is True


def test_a_dbn_with_no_grading_yet_has_no_readiness() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))

    page = viewer_get(f"/api/students/{dbn.pk}/")
    assert page["stripes_label"] == "No stripes yet"
    assert page["readiness_percent"] is None
    assert page["short_of_readiness"] is False


def test_a_student_below_dbn_has_no_stripe_count() -> None:
    red = student(current_rank=rank("RED"))

    page = viewer_get(f"/api/students/{red.pk}/")
    assert page["stripes"] is None
    assert page["stripes_label"] is None
    assert page["readiness_percent"] is None
    assert page["short_of_readiness"] is False


def test_a_dbn_grading_shows_the_share_of_the_syllabus_met() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    dbn_grading(dbn, met_share=0.5)

    item = viewer_get(f"/api/students/{dbn.pk}/grading-history/")["items"][0]
    assert 45 <= item["syllabus_met_percent"] <= 55
    assert item["short_of_readiness"] is True


def test_a_dbn_grading_at_75_percent_or_more_is_not_short() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    dbn_grading(dbn, met_share=1.0)

    item = viewer_get(f"/api/students/{dbn.pk}/grading-history/")["items"][0]
    assert item["syllabus_met_percent"] >= 75
    assert item["short_of_readiness"] is False


def test_a_grading_below_dbn_carries_no_readiness() -> None:
    session = grading_session(status=GradingSession.Status.OPEN)
    built = candidate(session=session)
    complete_assessment(assessment(candidate=built))
    transition_grading_session(session, GradingSession.Status.LOCKED)
    built.refresh_from_db()
    finalised_outcome(built)

    item = viewer_get(f"/api/students/{built.student_id}/grading-history/")["items"][0]
    assert item["syllabus_met_percent"] is None
    assert item["short_of_readiness"] is False


def test_a_stripe_is_never_promoted_even_with_a_black_belt_id() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    passed = dbn_grading(dbn)
    dbn.wksa_id = "A-20819"
    dbn.save()

    with pytest.raises(ValidationError) as refused:
        promote_candidate(passed.outcome, promoter("stripe-promoter@example.com"))

    assert STRIPE_NOT_PROMOTED_MESSAGE in str(refused.value)
    assert (
        candidate_next_action(
            passed,
            can_make_final_decision=True,
            may_propose=False,
            has_own_entry=False,
        )
        == CandidateNextAction.VIEW_DECISION
    )
