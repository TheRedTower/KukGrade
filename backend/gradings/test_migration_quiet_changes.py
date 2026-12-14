"""The migrations that made quiet mark changes (gradings.0012) and comment
editing (gradings.0013) refuse to be reversed once either has been used: the
old rules would refuse those rows, or lose that a comment was reworded."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from gradings.assessment_services import (
    add_item_comment,
    edit_item_comment,
    update_candidate_assessment_item,
)
from gradings.models import GradingSession
from gradings.testing import (
    assessment,
    candidate,
    grading_session,
    start_assessment,
    user,
)


@pytest.fixture(autouse=True)
def _back_to_latest() -> Iterator[None]:
    """Each test leaves the database at the latest migrations, as it found it."""
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_a_quiet_change_stops_the_migration_being_reversed() -> None:
    generated = start_assessment(
        assessment(
            candidate=candidate(
                session=grading_session(status=GradingSession.Status.OPEN)
            )
        )
    )
    item = generated.items.first()
    assert item is not None
    marker = user("unwind-marker@example.com")
    update_candidate_assessment_item(item, result="MET", assessor=marker)
    update_candidate_assessment_item(item, result="NOT_MET", assessor=marker)
    assert item.changes.filter(quiet=True).exists()

    executor = MigrationExecutor(connection)
    others = [key for key in executor.loader.graph.leaf_nodes() if key[0] != "gradings"]

    with pytest.raises(RuntimeError, match="cannot be reversed"):
        executor.migrate([*others, ("gradings", "0011_entries_never_move")])


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_an_edited_comment_stops_the_migration_being_reversed() -> None:
    generated = start_assessment(
        assessment(
            candidate=candidate(
                session=grading_session(status=GradingSession.Status.OPEN)
            )
        )
    )
    item = generated.items.first()
    assert item is not None
    author = user("unwind-author@example.com")
    edit_item_comment(
        add_item_comment(item, "Stance drifted.", author), "Held.", author
    )

    executor = MigrationExecutor(connection)
    others = [key for key in executor.loader.graph.leaf_nodes() if key[0] != "gradings"]

    with pytest.raises(RuntimeError, match="cannot be reversed"):
        executor.migrate([*others, ("gradings", "0012_quiet_mark_changes")])
