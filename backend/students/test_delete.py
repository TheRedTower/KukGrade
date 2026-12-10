"""Administrator-only delete of a student: only a record with no history is
deleted and its number retired; a student with history is kept, and becomes
Left after five years inactive (students/test_leaving.py)."""

from __future__ import annotations

from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from rest_framework.test import APIClient

from accounts.models import User
from audit.models import AuditAction, AuditEvent
from data_imports.testing import legacy_record
from gradings.models import GradingCandidate, GradingSession
from gradings.testing import (
    candidate,
    grading_session,
    rank,
    student,
    user,
)
from kukgrade.testing import render_admin_pages
from students.models import RetiredWksaId, Student
from students.services import delete_student

pytestmark = pytest.mark.django_db


def test_delete_requires_the_students_delete_permission() -> None:
    built = candidate()
    instructor = user("student-delete-forbidden@example.com")

    client = APIClient()
    client.force_authenticate(user=instructor)
    response = client.delete(f"/api/students/{built.student.pk}/")

    assert response.status_code == 403
    assert Student.objects.filter(pk=built.student.pk).exists()


def _admin(email: str) -> User:
    return user(email, role=User.Role.ADMINISTRATOR)


def _no_history_student(wksa_id: str = "123-4-500") -> Student:
    return Student.objects.create(
        wksa_id=wksa_id,
        first_name="No",
        last_name="History",
        date_of_birth="2015-01-01",
        current_rank=rank("WHITE"),
    )


def _event(student_pk: int) -> AuditEvent:
    return AuditEvent.objects.filter(
        entity_type="Student",
        entity_id=str(student_pk),
        action=AuditAction.STUDENT_DELETED,
    ).get()


def test_a_student_with_no_history_is_erased_and_their_number_retired() -> None:
    student = _no_history_student()
    student_pk = student.pk

    delete_student(student, _admin("student-delete-admin-1@example.com"))

    assert not Student.objects.filter(pk=student_pk).exists()
    assert RetiredWksaId.objects.filter(wksa_id="123-4-500").exists()
    event = _event(student_pk)
    assert event.metadata["wksa_id"] == "123-4-500"


def _served(student: Student, reader: User) -> dict[str, Any]:
    client = APIClient()
    client.force_authenticate(user=reader)
    body: dict[str, Any] = client.get(f"/api/students/{student.pk}/").json()
    return body


def test_a_student_with_history_is_kept_whatever_their_grading_reached() -> None:
    # Registered, still undecided; or only an imported record.
    registered = candidate(session=grading_session(title="Spring grading"))
    imported = student(wksa_id="123-4-512")
    legacy_record(student=imported)
    admin = _admin("student-delete-history@example.com")

    for kept in (registered.student, imported):
        with pytest.raises(ValidationError, match="grading history"):
            delete_student(kept, admin)
        assert Student.objects.filter(pk=kept.pk).exists()
    assert GradingCandidate.objects.filter(pk=registered.pk).exists()
    assert not AuditEvent.objects.filter(action=AuditAction.STUDENT_DELETED).exists()


def test_a_withdrawn_or_cancelled_registration_is_still_history() -> None:
    built = candidate()
    GradingSession.objects.filter(pk=built.session_id).update(
        status=GradingSession.Status.CANCELLED,
    )

    with pytest.raises(ValidationError, match="grading history"):
        delete_student(built.student, _admin("student-delete-cancelled@example.com"))


def test_the_record_says_whether_it_can_be_deleted() -> None:
    # The student page follows this rather than finding out on the click.
    admin = _admin("student-delete-flags-admin@example.com")
    free = _no_history_student("123-4-510")
    held = candidate().student

    assert _served(free, admin)["can_be_deleted"] is True
    assert _served(held, admin)["can_be_deleted"] is False


def test_an_instructor_is_never_offered_the_delete() -> None:
    instructor = user("student-delete-flags-instructor@example.com")
    served = _served(_no_history_student("123-4-511"), instructor)

    assert served["can_be_deleted"] is False


def test_api_admin_can_delete_student() -> None:
    student = Student.objects.create(
        wksa_id="123-4-501",
        first_name="Api",
        last_name="Delete",
        date_of_birth="2015-01-01",
        current_rank=rank("WHITE"),
    )
    client = APIClient()
    client.force_authenticate(
        user=user("student-delete-api-admin@example.com", role=User.Role.ADMINISTRATOR),
    )

    response = client.delete(f"/api/students/{student.pk}/")

    assert response.status_code == 204
    assert not Student.objects.filter(pk=student.pk).exists()


def test_the_admin_cannot_delete_a_student(settings: Any) -> None:
    render_admin_pages(settings)
    target = student()
    client = Client()
    client.force_login(
        user("no-delete-admin@example.com", is_staff=True, is_superuser=True),
    )

    single = client.post(
        f"/admin/students/student/{target.pk}/delete/",
        {"post": "yes"},
    )
    bulk = client.post(
        "/admin/students/student/",
        {
            "action": "delete_selected",
            "_selected_action": [target.pk],
            "post": "yes",
        },
    )

    assert single.status_code == 403
    assert bulk.status_code in {200, 302}
    assert Student.objects.filter(pk=target.pk).exists()
