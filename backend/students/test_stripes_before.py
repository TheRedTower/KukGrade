"""A DBN may arrive with stripes earned before KukGrade: an administrator or
the Master enters them, every count adds them, and they are fixed once a
grading the student took as DBN has its final decision
(work/specs/stripes-before-kukgrade.md)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from django.core.exceptions import ValidationError

from accounts.models import User
from accounts.testing import grant_permission
from audit.models import AuditAction, AuditEvent
from gradings.models import CandidateOutcome
from gradings.read_models import stripe_name
from gradings.testing import client_for, promoter, rank, student, user
from students.models import Student
from students.services import (
    STRIPES_BEFORE_NOT_DBN,
    STRIPES_BEFORE_REFUSED,
    NewStudent,
    create_students,
)
from students.test_dbn_stripes import dbn_grading

pytestmark = pytest.mark.django_db


def master() -> User:
    found = User.objects.filter(email="stripes-master@example.com").first()
    return found or promoter("stripes-master@example.com")


def administrator() -> User:
    return user("stripes-admin@example.com", role=User.Role.ADMINISTRATOR)


def set_before(actor: User, dbn: Student, count: int) -> Any:
    return client_for(actor).patch(
        f"/api/students/{dbn.pk}/", {"stripes_before": count}, format="json"
    )


def test_the_master_enters_stripes_before_kukgrade_and_every_count_adds_them() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))

    saved = set_before(master(), dbn, 3)

    assert saved.status_code == 200, saved.content
    assert saved.json()["stripes_before"] == 3
    assert saved.json()["stripes"] == 3
    assert saved.json()["stripes_label"] == "3 stripes"
    listed = client_for(master()).get(f"/api/students/?search={dbn.wksa_id}")
    assert listed.json()["results"][0]["stripes"] == 3
    # Readiness comes only from KukGrade's own marks.
    assert saved.json()["readiness_percent"] is None


def test_the_first_kukgrade_stripe_follows_on_from_them() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    assert set_before(master(), dbn, 3).status_code == 200

    passed = dbn_grading(dbn, on=date(2026, 3, 1))

    assert stripe_name(passed) == "Stripe 4"
    page = client_for(master()).get(f"/api/students/{dbn.pk}/").json()
    assert page["stripes"] == 4


def test_an_administrator_adds_a_dbn_with_their_stripes() -> None:
    created = client_for(administrator()).post(
        "/api/students/",
        {
            "wksa_id": "123-4-901",
            "first_name": "Robin",
            "last_name": "Hale",
            "date_of_birth": "1990-01-01",
            "current_rank": rank("DAHN_BO").pk,
            "stripes_before": 2,
        },
        format="json",
    )

    assert created.status_code == 201, created.content
    assert created.json()["stripes"] == 2


def test_an_instructor_cannot_set_them() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    instructor = user("stripes-instructor@example.com")

    refused = set_before(instructor, dbn, 2)

    assert refused.status_code == 400
    assert "stripes_before" in refused.json()["error"]["fields"]
    dbn.refresh_from_db()
    assert dbn.stripes_before == 0
    page = client_for(instructor).get(f"/api/students/{dbn.pk}/").json()
    assert page["can_set_stripes_before"] is False


def test_only_a_dbn_holds_them() -> None:
    red = student(current_rank=rank("RED"))

    refused = set_before(master(), red, 1)

    assert refused.status_code == 400
    assert "stripes_before" in refused.json()["error"]["fields"]
    page = client_for(master()).get(f"/api/students/{red.pk}/").json()
    assert page["can_set_stripes_before"] is False


def test_they_are_fixed_once_a_dbn_grading_has_its_final_decision() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    assert set_before(master(), dbn, 1).status_code == 200
    assert set_before(master(), dbn, 2).status_code == 200  # corrected freely
    dbn_grading(dbn, final=CandidateOutcome.Outcome.FAIL)

    refused = set_before(master(), dbn, 3)

    assert refused.status_code == 400
    assert "stripes_before" in refused.json()["error"]["fields"]
    page = client_for(master()).get(f"/api/students/{dbn.pk}/").json()
    assert page["stripes_before"] == 2
    assert page["can_set_stripes_before"] is False


def test_resending_the_same_number_after_it_is_fixed_is_no_change() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    assert set_before(master(), dbn, 2).status_code == 200
    dbn_grading(dbn)

    assert set_before(master(), dbn, 2).status_code == 200


def test_the_change_is_in_the_audit_log() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    set_before(master(), dbn, 2)

    event = AuditEvent.objects.filter(action=AuditAction.STUDENT_UPDATED).latest("pk")
    assert "stripes_before" in event.metadata["changed_fields"]
    assert event.metadata["after"]["stripes_before"] == 2


def test_who_may_set_them_is_on_the_signed_in_account() -> None:
    for account, allowed in (
        (master(), True),
        (administrator(), True),
        (user("stripes-other@example.com"), False),
    ):
        me = client_for(account).get("/api/auth/me/").json()
        assert me["can_set_stripes_before"] is allowed, account.email


def test_a_rank_corrected_away_from_dbn_takes_the_stripes_with_it() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    assert set_before(master(), dbn, 3).status_code == 200

    # Only an administrator corrects a rank.
    moved = client_for(administrator()).patch(
        f"/api/students/{dbn.pk}/", {"current_rank": rank("RED").pk}, format="json"
    )

    assert moved.status_code == 200, moved.content
    dbn.refresh_from_db()
    assert dbn.stripes_before == 0


def test_resent_stripes_with_a_rank_corrected_away_from_dbn_are_still_cleared() -> None:
    # A form sends every field back: the count the student already has is
    # not a request to keep it.
    dbn = student(current_rank=rank("DAHN_BO"))
    assert set_before(master(), dbn, 3).status_code == 200

    moved = client_for(administrator()).patch(
        f"/api/students/{dbn.pk}/",
        {"current_rank": rank("RED").pk, "stripes_before": 3},
        format="json",
    )

    assert moved.status_code == 200, moved.content
    dbn.refresh_from_db()
    assert dbn.stripes_before == 0


def test_a_new_stripe_count_with_a_rank_corrected_away_from_dbn_is_refused() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    assert set_before(master(), dbn, 3).status_code == 200

    moved = client_for(administrator()).patch(
        f"/api/students/{dbn.pk}/",
        {"current_rank": rank("RED").pk, "stripes_before": 2},
        format="json",
    )

    assert moved.status_code == 400, moved.content
    assert moved.json()["error"]["fields"]["stripes_before"] == [STRIPES_BEFORE_NOT_DBN]
    dbn.refresh_from_db()
    assert dbn.stripes_before == 3
    assert dbn.current_rank == rank("DAHN_BO")


@pytest.mark.parametrize(
    ("actor", "rank_code", "refusal"),
    [
        ("instructor", "DAHN_BO", STRIPES_BEFORE_REFUSED),
        ("administrator", "RED", STRIPES_BEFORE_NOT_DBN),
    ],
)
def test_many_students_at_once_are_refused_stripes_as_one_is(
    actor: str, rank_code: str, refusal: str
) -> None:
    by = (
        administrator()
        if actor == "administrator"
        else user("stripes-many@example.com")
    )
    new = NewStudent(
        wksa_id="123-4-950",
        first_name="Robin",
        last_name="Hale",
        date_of_birth=date(1990, 1, 1),
        current_rank=rank(rank_code),
        stripes_before=2,
    )

    with pytest.raises(ValidationError) as refused:
        create_students([new], actor=by)

    assert refusal in refused.value.message_dict["123-4-950"]
    assert not Student.objects.filter(wksa_id="123-4-950").exists()


def test_an_account_that_cannot_see_outcomes_never_sees_them() -> None:
    dbn = student(current_rank=rank("DAHN_BO"))
    assert set_before(master(), dbn, 3).status_code == 200
    account = user("stripes-students-only@example.com")
    account.groups.clear()
    account = grant_permission(account, "students.view_student")

    page = client_for(account).get(f"/api/students/{dbn.pk}/").json()

    assert page["stripes"] is None
    assert page["stripes_before"] is None


def test_resending_the_rank_keeps_the_stripes_of_a_promoted_dbn() -> None:
    black_belt = student(current_rank=rank("JKN"))
    Student.objects.filter(pk=black_belt.pk).update(stripes_before=2)
    black_belt.refresh_from_db()

    edited = client_for(user("stripes-resend@example.com")).patch(
        f"/api/students/{black_belt.pk}/",
        {"first_name": "Corwin", "current_rank": rank("JKN").pk},
        format="json",
    )

    assert edited.status_code == 200, edited.content
    black_belt.refresh_from_db()
    assert black_belt.stripes_before == 2
