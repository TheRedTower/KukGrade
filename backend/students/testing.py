"""Test helpers for students."""

from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from students.models import Student
from students.services import leave_long_inactive_students


def leave(student: Student) -> Student:
    """`student` Left the only way there is: six years inactive, then the sweep."""
    Student.objects.filter(pk=student.pk).update(status=Student.Status.INACTIVE)
    # Six years on, so gradings dated today are long past too.
    leave_long_inactive_students(now=timezone.now() + timedelta(days=6 * 366))
    student.refresh_from_db()
    assert student.status == Student.Status.LEFT
    return student
