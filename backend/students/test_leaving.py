"""A student becomes Left only after five years inactive, never by hand.
Everything is kept, and they are reinstated in one step (owner, 2026-12-09)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from accounts.testing import grant_permission
from audit.models import AuditAction, AuditEvent
from data_imports.testing import legacy_record
from gradings.legacy_person_services import link_person
from gradings.models import (
    CandidateAssessment,
    GradingCandidate,
    GradingSession,
    LegacyPerson,
    LegacyRecordKind,
)
from gradings.services import apply_candidate_update
from gradings.testing import (
    candidate,
    client_for,
    grading_session,
    locked_completed_candidate,
    staff,
    student,
    user,
)
from students import services
from students.models import Student, StudentExtraInfo
from students.services import _years_before, leave_long_inactive_students
from students.testing import leave

pytestmark = pytest.mark.django_db

YEARS = timedelta(days=5 * 365 + 2)


def _inactive_since(subject: Student, ago: timedelta) -> Student:
    Student.objects.filter(pk=subject.pk).update(
        status=Student.Status.INACTIVE,
        status_changed_at=timezone.now() - ago,
    )
    subject.refresh_from_db()
    return subject


def _client(email: str) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user(email))
    return client


def test_five_years_inactive_sets_left_and_keeps_everything() -> None:
    built, _generated = locked_completed_candidate()
    GradingSession.objects.filter(pk=built.session_id).update(
        status=GradingSession.Status.CANCELLED,
        grading_date=(timezone.now() - YEARS).date(),
    )
    subject = built.student
    name = subject.first_name
    StudentExtraInfo.objects.create(student=subject, label="Parent", value="0700")
    # Graded before the five years, so it does not keep them.
    imported = legacy_record(student=subject, source_name=f"{name} K", cycle_year=2019)
    _inactive_since(subject, YEARS)

    assert leave_long_inactive_students() == 1

    left = Student.objects.get(pk=subject.pk)
    assert left.status == Student.Status.LEFT
    assert (left.first_name, left.last_name, left.date_of_birth) == (
        subject.first_name,
        subject.last_name,
        subject.date_of_birth,
    )
    assert left.extra_information.exists()
    imported.refresh_from_db()
    assert imported.source_name == f"{name} K"
    assert GradingCandidate.objects.filter(pk=built.pk).exists()
    assert CandidateAssessment.objects.filter(candidate=built).exists()
    event = AuditEvent.objects.get(
        action=AuditAction.STUDENT_STATUS_CHANGED,
        entity_id=str(subject.pk),
    )
    assert event.actor is None
    assert name not in event.summary
    assert event.metadata["after"]["status"] == Student.Status.LEFT


def test_only_students_inactive_for_five_years_leave() -> None:
    recent = _inactive_since(student(wksa_id="123-4-901"), YEARS - timedelta(days=3))
    active = student(wksa_id="123-4-902")
    Student.objects.filter(pk=active.pk).update(
        status_changed_at=timezone.now() - 2 * YEARS,
    )

    assert leave_long_inactive_students() == 0

    for kept in (recent, active):
        kept.refresh_from_db()
        assert kept.status != Student.Status.LEFT
        assert kept.first_name


def test_one_student_who_cannot_leave_does_not_hold_up_the_rest() -> None:
    first = _inactive_since(student(wksa_id="123-4-907"), YEARS)
    second = _inactive_since(student(wksa_id="123-4-908"), YEARS)
    real_leave = services._leave

    def leave_or_fail(student_id: int, cutoff: datetime) -> bool:
        if student_id == first.pk:
            raise RuntimeError("refused")
        return real_leave(student_id, cutoff)

    with (
        patch.object(services, "_leave", leave_or_fail),
        pytest.raises(RuntimeError, match="1 student"),
    ):
        leave_long_inactive_students()

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.status == Student.Status.INACTIVE
    assert second.status == Student.Status.LEFT


def test_a_student_in_an_undecided_grading_waits_for_it() -> None:
    built = candidate(session=grading_session(status=GradingSession.Status.OPEN))
    _inactive_since(built.student, YEARS)

    assert leave_long_inactive_students() == 0
    assert Student.objects.get(pk=built.student_id).status == Student.Status.INACTIVE

    GradingSession.objects.filter(pk=built.session_id).update(
        status=GradingSession.Status.CANCELLED,
        grading_date=(timezone.now() - YEARS).date(),
    )
    assert leave_long_inactive_students() == 1


def test_a_student_graded_within_the_five_years_has_not_left() -> None:
    built, _generated = locked_completed_candidate()
    GradingSession.objects.filter(pk=built.session_id).update(
        grading_date=timezone.localdate(),
    )
    _inactive_since(built.student, YEARS)

    assert leave_long_inactive_students() == 0
    assert Student.objects.get(pk=built.student_id).status == Student.Status.INACTIVE


def test_an_imported_result_in_the_five_years_counts_but_an_absence_not() -> None:
    today = timezone.localdate()
    graded = _inactive_since(student(wksa_id="123-4-909"), YEARS)
    legacy_record(student=graded, cycle_year=today.year, cycle_month=today.month)
    absent = _inactive_since(student(wksa_id="123-4-910"), YEARS)
    legacy_record(
        student=absent,
        cycle_year=today.year,
        cycle_month=today.month,
        record_kind=LegacyRecordKind.DID_NOT_ATTEND,
        outcome=None,
    )

    # A result only waiting to be confirmed as theirs is a name match, no more.
    matched = _inactive_since(student(wksa_id="123-4-911"), YEARS)
    old = legacy_record(cycle_year=2019)
    assert old.person_id is not None
    link_person(
        old.person_id,
        matched,
        version=1,
        actor=user("leave-matcher@example.com", role=User.Role.ADMINISTRATOR),
    )
    waiting = legacy_record(
        cycle_year=today.year,
        cycle_month=today.month,
        person=LegacyPerson.objects.get(pk=old.person_id),
    )
    assert waiting.student_id is None

    assert leave_long_inactive_students() == 2

    assert Student.objects.get(pk=graded.pk).status == Student.Status.INACTIVE
    assert Student.objects.get(pk=absent.pk).status == Student.Status.LEFT
    assert Student.objects.get(pk=matched.pk).status == Student.Status.LEFT


def test_a_withdrawn_or_cancelled_grading_in_the_five_years_does_not_count() -> None:
    withdrawn = candidate(
        session=grading_session(status=GradingSession.Status.OPEN),
        student=student(wksa_id="123-4-903"),
    )
    apply_candidate_update(
        withdrawn,
        status="WITHDRAWN",
        withdrawal_reason="ABSENT",
        actor=user("leave-withdrawer@example.com"),
    )
    cancelled = candidate(
        session=grading_session(status=GradingSession.Status.OPEN),
        student=student(wksa_id="123-4-904"),
    )
    GradingSession.objects.filter(pk=cancelled.session_id).update(
        status=GradingSession.Status.CANCELLED,
    )
    for built in (withdrawn, cancelled):
        _inactive_since(built.student, YEARS)

    assert leave_long_inactive_students() == 2


def test_five_years_from_a_leap_day_ends_on_28_february() -> None:
    leap = datetime(2028, 2, 29, 12, tzinfo=UTC)

    assert _years_before(leap, 5) == datetime(2023, 2, 28, 12, tzinfo=UTC)


def test_the_hourly_sweep_sets_long_inactive_students_left() -> None:
    subject = _inactive_since(student(wksa_id="123-4-903"), YEARS)
    out = StringIO()

    call_command("sweep", stdout=out)

    assert "1 long-inactive student(s) set Left." in out.getvalue()
    subject.refresh_from_db()
    assert subject.status == Student.Status.LEFT


def test_nobody_sets_a_student_left_by_hand() -> None:
    client = _client("leave-by-hand@example.com")
    subject = student(wksa_id="123-4-904")

    edited = client.patch(
        f"/api/students/{subject.pk}/", {"status": "LEFT"}, format="json"
    )
    created = client.post(
        "/api/students/",
        {
            "wksa_id": "123-4-905",
            "first_name": "New",
            "last_name": "Leaver",
            "date_of_birth": "2012-01-01",
            "current_rank": subject.current_rank_id,
            "status": "LEFT",
        },
        format="json",
    )

    assert edited.status_code == 400, edited.json()
    assert "5 years inactive" in edited.json()["error"]["fields"]["status"][0]
    blank = client.post(
        "/api/students/",
        {
            "wksa_id": "123-4-906",
            "first_name": "",
            "last_name": "",
            "date_of_birth": None,
            "current_rank": subject.current_rank_id,
            "status": "LEFT",
        },
        format="json",
    )

    assert edited.status_code == 400, edited.json()
    assert "5 years inactive" in edited.json()["error"]["fields"]["status"][0]
    assert created.status_code == 400, created.json()
    assert "5 years inactive" in str(created.json())
    # Nor with blank details.
    assert blank.status_code == 400, blank.json()
    assert not Student.objects.filter(wksa_id="123-4-906").exists()
    assert Student.objects.get(pk=subject.pk).status == Student.Status.ACTIVE


def test_a_student_who_left_is_closed_until_reinstated_in_one_step() -> None:
    client = _client("leave-reinstate@example.com")
    subject = leave(student(wksa_id="123-4-906"))
    left_at = subject.status_changed_at
    url = f"/api/students/{subject.pk}/"

    renamed = client.patch(url, {"first_name": "Back"}, format="json")
    page = client.get(url).json()
    reinstated = client.patch(url, {"status": "ACTIVE"}, format="json")

    assert renamed.status_code == 400
    assert "has left" in str(renamed.json())
    assert page["full_name"] == subject.full_name
    assert reinstated.status_code == 200, reinstated.json()
    subject.refresh_from_db()
    assert subject.status == Student.Status.ACTIVE
    assert subject.status_changed_at > left_at


def test_a_status_change_restarts_the_clock_and_other_edits_do_not() -> None:
    subject = _inactive_since(student(wksa_id="123-4-907"), YEARS)
    started = subject.status_changed_at
    client = _client("leave-clock@example.com")

    client.patch(f"/api/students/{subject.pk}/", {"first_name": "Renamed"})
    subject.refresh_from_db()
    assert subject.status_changed_at == started

    client.patch(f"/api/students/{subject.pk}/", {"status": "ACTIVE"})
    client.patch(f"/api/students/{subject.pk}/", {"status": "INACTIVE"})
    subject.refresh_from_db()
    assert subject.status_changed_at > started
    assert leave_long_inactive_students() == 0


def test_the_list_shows_a_student_who_left_as_they_were() -> None:
    subject = leave(student(wksa_id="123-4-908", date_of_birth=date(2012, 1, 1)))
    client = _client("leave-list@example.com")

    rows = client.get("/api/students/", {"status": "LEFT"}).json()["results"]

    assert [(row["full_name"], row["age_band"]) for row in rows] == [
        (subject.full_name, subject.age_band),
    ]


# --- what the record screen is told ------------------------------------------


def _record_for(subject: Student, reader: User) -> dict[str, object]:
    body: dict[str, object] = (
        client_for(reader).get(f"/api/students/{subject.pk}/").json()
    )
    return body


def test_a_left_student_can_be_reinstated_not_edited() -> None:
    gone = leave(student(first_name="Ola", last_name="Berg"))
    served = _record_for(gone, staff("reinstater@example.com"))

    assert served["can_be_reinstated"] is True
    assert served["can_be_edited"] is False


def test_an_active_student_can_be_edited_not_reinstated() -> None:
    here = student(first_name="Ola", last_name="Lund")
    served = _record_for(here, staff("editor@example.com"))

    assert served["can_be_edited"] is True
    assert served["can_be_reinstated"] is False


def test_without_change_permission_neither_is_offered() -> None:
    reader = staff("reader@example.com")
    reader.groups.clear()
    reader = grant_permission(reader, "students.view_student")
    for subject in (student(first_name="Ida"), leave(student(first_name="Ivo"))):
        served = _record_for(subject, reader)
        assert served["can_be_edited"] is False
        assert served["can_be_reinstated"] is False
