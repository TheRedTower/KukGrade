"""A student becomes Left only after five years inactive, never by hand, and
leaving erases their personal details while their ID and gradings stay
(owner, 2026-12-09)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditAction, AuditEvent
from data_imports.models import ImportBatch
from data_imports.testing import legacy_batch, legacy_record
from gradings.legacy_person_services import link_person
from gradings.models import (
    CandidateAssessment,
    GradingCandidate,
    GradingSession,
    LegacyPerson,
    LegacyRecordKind,
    legacy_content_key,
)
from gradings.services import apply_candidate_update
from gradings.testing import (
    candidate,
    grading_session,
    locked_completed_candidate,
    student,
    user,
)
from students import services
from students.models import FORMER_STUDENT_NAME, Student, StudentExtraInfo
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


def test_five_years_inactive_erases_the_details_and_keeps_the_history() -> None:
    built, _generated = locked_completed_candidate()
    GradingSession.objects.filter(pk=built.session_id).update(
        status=GradingSession.Status.CANCELLED,
        grading_date=(timezone.now() - YEARS).date(),
    )
    subject = built.student
    name = subject.first_name
    StudentExtraInfo.objects.create(student=subject, label="Parent", value="0700")
    # Graded before the five years, so it does not keep them.
    imported = legacy_record(source_name=f"{name} K", cycle_year=2019)
    assert imported.person_id is not None
    batch = imported.source_batch
    batch.configuration.sheets = [
        {
            "name": sheet,
            "cycle_year": 2019,
            "cycle_month": month,
            "records": 1,
            "fingerprint": "f" * 64,
            "included": True,
        }
        # Their records are of June 2019; August holds none of them.
        for sheet, month in (("06-2019", 6), ("08-2019", 8))
    ]
    batch.save()
    link_person(
        imported.person_id,
        subject,
        version=1,
        actor=user("leave-linker@example.com", role=User.Role.ADMINISTRATOR),
    )
    LegacyPerson.objects.filter(pk=imported.person_id).update(
        reasons=[f"Written as {name} K."],
    )
    # A record imported since, joined to them but not yet confirmed.
    waiting = legacy_record(
        source_name=f"{name} Kim",
        source_batch=batch,
        source_sheet="07-2025",
        cycle_year=2019,
        person=LegacyPerson.objects.get(pk=imported.person_id),
    )
    assert waiting.student_id is None
    version = LegacyPerson.objects.get(pk=imported.person_id).version
    # A finished import, which is kept as it was but for this erasure.
    ImportBatch.objects.filter(pk=batch.pk).update(
        status=ImportBatch.Status.COMMITTED,
    )
    _inactive_since(subject, YEARS)

    assert leave_long_inactive_students() == 1

    subject.refresh_from_db()
    assert subject.status == Student.Status.LEFT
    assert (subject.first_name, subject.last_name, subject.date_of_birth) == (
        "",
        "",
        None,
    )
    assert subject.full_name == FORMER_STUDENT_NAME
    assert not subject.extra_information.exists()
    named_key = imported.content_key
    imported.refresh_from_db()
    assert imported.source_name == FORMER_STUDENT_NAME
    # The fingerprint of the name as written goes too.
    assert imported.content_key != named_key
    assert imported.content_key == legacy_content_key(imported)
    waiting.refresh_from_db()
    assert waiting.source_name == FORMER_STUDENT_NAME
    # And their sheet's fingerprint, which the other records could rebuild.
    batch.refresh_from_db()
    assert [sheet["fingerprint"] for sheet in batch.configuration.sheets] == [
        "",
        "f" * 64,
    ]
    person = LegacyPerson.objects.get(pk=imported.person_id)
    assert person.reasons == []
    # Changed under anyone deciding on it, so their stale decision is refused.
    assert person.version == version + 1
    # The ID and the gradings stay, typed text included.
    assert subject.wksa_id == built.student.wksa_id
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


def test_the_person_of_a_record_linked_on_its_own_loses_the_name_too() -> None:
    subject = student(wksa_id="123-4-912")
    linked = legacy_record(student=subject, cycle_year=2019)
    assert linked.person_id is not None
    LegacyPerson.objects.filter(pk=linked.person_id).update(
        reasons=[f"Written as {subject.first_name} K."],
    )
    grouped = LegacyPerson.objects.get(pk=linked.person_id)
    # Grouped with theirs under the same name, not linked to anyone yet.
    waiting = legacy_record(source_name=linked.source_name, person=grouped)
    # Grouped there too, but another student's: theirs to keep.
    someone_else = student(wksa_id="123-4-913")
    elsewhere = legacy_record(
        source_name=linked.source_name,
        person=grouped,
        student=someone_else,
    )
    # The same month's sheet, read again by a later upload, has a fingerprint
    # of its own.
    again = legacy_batch()
    again.configuration.sheets = [
        {
            "name": "06-2019",
            "cycle_year": 2019,
            "cycle_month": 6,
            "records": 1,
            "fingerprint": "f" * 64,
            "included": False,
        },
    ]
    again.save()
    version = LegacyPerson.objects.get(pk=grouped.pk).version

    leave(subject)

    person = LegacyPerson.objects.get(pk=linked.person_id)
    assert person.student_id is None
    assert person.reasons == []
    assert person.version == version + 1
    waiting.refresh_from_db()
    elsewhere.refresh_from_db()
    assert waiting.source_name == FORMER_STUDENT_NAME
    assert elsewhere.source_name == linked.source_name
    again.refresh_from_db()
    assert again.configuration.sheets[0]["fingerprint"] == ""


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
    # Not even with no details to erase: blank details are refused first.
    assert blank.status_code == 400, blank.json()
    assert not Student.objects.filter(wksa_id="123-4-906").exists()
    assert Student.objects.get(pk=subject.pk).status == Student.Status.ACTIVE


def test_a_student_who_left_is_closed_until_reinstated_with_their_details() -> None:
    client = _client("leave-reinstate@example.com")
    subject = leave(student(wksa_id="123-4-906"))
    left_at = subject.status_changed_at
    url = f"/api/students/{subject.pk}/"

    renamed = client.patch(url, {"first_name": "Back"}, format="json")
    bare = client.patch(url, {"status": "ACTIVE"}, format="json")
    page = client.get(url).json()
    reinstated = client.patch(
        url,
        {
            "status": "ACTIVE",
            "first_name": "Back",
            "last_name": "Again",
            "date_of_birth": "2012-01-01",
        },
        format="json",
    )

    assert renamed.status_code == 400
    assert "has left" in str(renamed.json())
    assert bare.status_code == 400
    assert set(bare.json()["error"]["fields"]) == {
        "first_name",
        "last_name",
        "date_of_birth",
    }
    assert (page["full_name"], page["age_band_display"]) == (FORMER_STUDENT_NAME, "")
    assert reinstated.status_code == 200, reinstated.json()
    subject.refresh_from_db()
    assert (subject.status, subject.full_name) == (Student.Status.ACTIVE, "Back Again")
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


def test_the_list_bands_a_student_who_left_as_none() -> None:
    leave(student(wksa_id="123-4-908", date_of_birth=date(2012, 1, 1)))
    client = _client("leave-list@example.com")

    rows = client.get("/api/students/", {"status": "LEFT"}).json()["results"]

    assert [(row["full_name"], row["age_band"]) for row in rows] == [
        (FORMER_STUDENT_NAME, None),
    ]
