"""The migration that made Left the archive (students.0002), run on students
saved before it: a deleted student is Left, nothing is erased, the clock
starts."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from kukgrade.testing import migrate_to_latest

BEFORE = [("students", "0001_initial")]
AFTER = [("students", "0002_left_is_the_archive")]


@pytest.fixture(autouse=True)
def back_to_the_latest_schema() -> Iterator[None]:
    yield
    migrate_to_latest()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_students_deleted_before_become_left_with_details_kept() -> None:
    executor = MigrationExecutor(connection)
    executor.migrate(BEFORE)
    old = executor.loader.project_state(BEFORE).apps
    student_model = old.get_model("students", "Student")
    white = old.get_model("ranks", "Rank").objects.get(code="WHITE")
    for wksa_id, status, deleted_at in [
        ("123-4-701", "LEFT", None),
        ("123-4-702", "ACTIVE", timezone.now()),
        ("123-4-703", "ACTIVE", None),
    ]:
        student_model.objects.create(
            wksa_id=wksa_id,
            first_name="Made",
            last_name="Up",
            date_of_birth=date(2010, 1, 1),
            current_rank=white,
            status=status,
            deleted_at=deleted_at,
        )

    executor = MigrationExecutor(connection)
    executor.migrate(AFTER)
    new = executor.loader.project_state(AFTER).apps
    rows = {
        row.wksa_id: row for row in new.get_model("students", "Student").objects.all()
    }

    assert {wksa_id: row.status for wksa_id, row in rows.items()} == {
        "123-4-701": "LEFT",
        "123-4-702": "LEFT",
        "123-4-703": "ACTIVE",
    }
    assert all(row.first_name == "Made" for row in rows.values())
    assert all(row.status_changed_at == row.updated_at for row in rows.values())
