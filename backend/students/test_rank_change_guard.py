"""Only an administrator corrects a rank, and not while the student has a
grading still to reach its result."""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError

from accounts.models import User
from audit.models import AuditAction, AuditEvent
from gradings.models import CandidateOutcome, GradingCandidate, Promotion
from gradings.outcome_services import promote_candidate
from gradings.testing import (
    auth_client,
    candidate,
    finalised_outcome,
    locked_completed_candidate,
    promoter,
    rank,
    student,
    user,
)
from students.models import RANK_SET_BY_GRADING_MESSAGE
from students.services import update_student
from students.test_dbn_stripes import dbn_grading

pytestmark = pytest.mark.django_db


def admin() -> User:
    return user("rank-admin@example.com", role=User.Role.ADMINISTRATOR)


def test_a_rank_change_is_refused_while_a_registration_is_unsettled() -> None:
    built = candidate()
    before = built.student.current_rank_id

    with pytest.raises(ValidationError) as exc_info:
        update_student(built.student, current_rank=rank("YELLOW"), actor=admin())

    assert "Withdraw them from it first" in str(exc_info.value)
    built.student.refresh_from_db()
    assert built.student.current_rank_id == before


def test_a_rank_change_is_allowed_with_no_registration() -> None:
    person = student()

    updated = update_student(person, current_rank=rank("YELLOW"), actor=admin())

    assert updated.current_rank == rank("YELLOW")


def test_resending_the_same_rank_is_not_a_change() -> None:
    built = candidate()

    update_student(built.student, current_rank=built.student.current_rank)


def test_a_rank_change_is_allowed_once_the_registration_is_withdrawn() -> None:
    built = candidate(status=GradingCandidate.Status.WITHDRAWN)

    updated = update_student(built.student, current_rank=rank("YELLOW"), actor=admin())

    assert updated.current_rank == rank("YELLOW")


def test_the_api_refuses_a_rank_change_while_registered() -> None:
    built = candidate()

    response = auth_client(
        "rank-guard@example.com", role=User.Role.ADMINISTRATOR
    ).patch(
        f"/api/students/{built.student_id}/",
        {"current_rank": rank("YELLOW").pk},
        format="json",
    )

    assert response.status_code == 400
    assert "Withdraw them from it first" in response.json()["error"]["message"]


def test_an_administrator_corrects_a_rank_through_the_api() -> None:
    person = student()

    client = auth_client("rank-fixer@example.com", role=User.Role.ADMINISTRATOR)
    response = client.patch(
        f"/api/students/{person.pk}/",
        {"current_rank": rank("YELLOW").pk},
        format="json",
    )

    assert response.status_code == 200
    assert response.json()["current_rank_name"] == rank("YELLOW").name
    event = AuditEvent.objects.get(action=AuditAction.STUDENT_UPDATED)
    assert event.actor is not None
    assert event.actor.email == "rank-fixer@example.com"
    # A correction is not a promotion: the rank history lists only those.
    assert not Promotion.objects.exists()
    history = client.get(f"/api/students/{person.pk}/rank-history/").json()
    assert history["promotions"] == []


@pytest.mark.parametrize("actor", [None, "instructor"])
def test_only_an_administrator_corrects_a_rank(actor: str | None) -> None:
    person = student()
    before = person.current_rank_id
    who = user("rank-instructor@example.com") if actor else None

    with pytest.raises(ValidationError) as exc_info:
        update_student(person, current_rank=rank("YELLOW"), actor=who)

    assert "Only an administrator" in str(exc_info.value)
    person.refresh_from_db()
    assert person.current_rank_id == before


def test_an_instructor_still_edits_the_rest_of_the_record() -> None:
    person = student()

    updated = update_student(
        person,
        first_name="Corwin",
        current_rank=person.current_rank,
        actor=user("rank-other@example.com"),
    )

    assert updated.first_name == "Corwin"


@pytest.mark.parametrize(
    ("role", "shown"), [("administrator", True), ("instructor", False)]
)
def test_the_student_page_says_whether_the_rank_can_change(
    role: str, shown: bool
) -> None:
    person = student()

    response = auth_client(f"rank-{role}@example.com", role=role).get(
        f"/api/students/{person.pk}/"
    )

    assert response.json()["rank_can_change"] is shown


def test_a_promoted_student_is_not_corrected_by_hand() -> None:
    built, _generated = locked_completed_candidate()
    promote_candidate(finalised_outcome(built), promoter("rank-promoter@example.com"))
    built.student.refresh_from_db()

    with pytest.raises(ValidationError) as exc_info:
        update_student(built.student, current_rank=rank("BLUE"), actor=admin())

    assert RANK_SET_BY_GRADING_MESSAGE in str(exc_info.value)
    page = auth_client(
        "rank-promoted-admin@example.com", role=User.Role.ADMINISTRATOR
    ).get(f"/api/students/{built.student_id}/")
    assert page.json()["rank_can_change"] is False


def test_a_dbn_graded_in_kukgrade_is_not_corrected_by_hand() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    dbn_grading(dbn, final=CandidateOutcome.Outcome.FAIL)

    with pytest.raises(ValidationError) as exc_info:
        update_student(dbn, current_rank=rank("RED"), actor=admin())

    assert RANK_SET_BY_GRADING_MESSAGE in str(exc_info.value)
    dbn.refresh_from_db()
    assert dbn.current_rank == rank("DAHN_BO")


def test_a_black_belt_id_keeps_a_black_belt_rank() -> None:
    black_belt = student(current_rank=rank("JKN"))

    with pytest.raises(ValidationError) as exc_info:
        update_student(black_belt, current_rank=rank("DAHN_BO"), actor=admin())

    assert "has a black belt ID" in str(exc_info.value)
    black_belt.refresh_from_db()
    assert black_belt.current_rank == rank("JKN")


def test_a_black_belt_rank_is_corrected_to_another() -> None:
    black_belt = student(current_rank=rank("JKN"))

    updated = update_student(black_belt, current_rank=rank("KSN"), actor=admin())

    assert updated.current_rank == rank("KSN")
