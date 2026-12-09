"""Test helpers for students."""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from students.models import Student
from students.services import _leave


def leave(student: Student) -> Student:
    """`student`, and only them, Left the way the sweep does it."""
    Student.objects.filter(pk=student.pk).update(status=Student.Status.INACTIVE)
    # A cutoff a year ahead, so gradings dated today are already behind it.
    assert _leave(student.pk, timezone.now() + timedelta(days=366))
    student.refresh_from_db()
    return student
