from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from gradings.testing import student
from students.models import Student

pytestmark = pytest.mark.django_db


def test_a_failed_import_sweep_still_lets_students_leave_and_fails_the_run() -> None:
    gone = student(wksa_id="123-4-960", status=Student.Status.INACTIVE)
    Student.objects.filter(pk=gone.pk).update(
        status_changed_at=timezone.now() - timedelta(days=6 * 366),
    )

    with (
        patch(
            "health.management.commands.sweep.call_command",
            side_effect=RuntimeError("storage offline"),
        ),
        pytest.raises(CommandError, match="Imports: storage offline"),
    ):
        call_command("sweep")

    gone.refresh_from_db()
    assert gone.status == Student.Status.LEFT
