"""Kept records: refused in the database as in the ORM, and passed only by the
named bypass, from the modules allowed to use it."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from audit.models import AuditEvent
from gradings.assessment_services import add_item_comment
from gradings.models import (
    AssessmentItemComment,
    AssessmentItemResultChange,
    CandidateAssessment,
    CandidateAssessmentItem,
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
    LegacyGradingRecord,
    OutcomeProposal,
    Promotion,
)
from gradings.outcome_services import promote_candidate
from gradings.testing import (
    assessment,
    candidate,
    finalised_outcome,
    grading_session,
    locked_completed_candidate,
    locked_session_with_undecided_candidate,
    promoter,
    user,
)
from kukgrade import kept
from kukgrade.testing import arrange

pytestmark = pytest.mark.django_db

BACKEND = Path(__file__).resolve().parent.parent

# Where a kept record may be changed or removed on purpose, and why.
ALLOWED = {
    "demo/reset.py": "the demo club emptied and built again",
    "demo/seed.py": "the demo's past gradings dated as they were",
    "gradings/assessment_services.py": "a deleted assessment's proposal",
    "gradings/legacy_person_services.py": "who an imported record is about",
    "gradings/services.py": "a deleted session's proposals",
}
BYPASSES = {"bypass_update", "bypass_delete", "bypassing"}


def _app_modules() -> Iterator[Path]:
    for path in BACKEND.rglob("*.py"):
        relative = path.relative_to(BACKEND)
        parts = relative.parts
        if parts[0] in {".venv", "node_modules"} or "migrations" in parts:
            continue
        if path.name.startswith("test") or path.name in {"testing.py", "conftest.py"}:
            continue
        yield path


# SQL that turns triggers off, written out instead of through kept.
TRIGGERS_OFF = ("DISABLE TRIGGER", "session_replication_role", "pgtrigger.ignore")


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _calls(path: Path) -> Iterator[str]:
    """Every way past the guard a module uses: kept's bypasses (under any
    name the module gives kept), the base QuerySet's update and delete,
    pgtrigger's own ignore, and SQL that turns triggers off."""
    tree = ast.parse(path.read_text())
    kept_names = {"kukgrade.kept"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if node.module == "kukgrade" and alias.name == "kept":
                    kept_names.add(alias.asname or "kept")
                if node.module == "kukgrade.kept" and alias.name in BYPASSES:
                    yield "kept (imported by name)"
                if node.module == "pgtrigger" and alias.name == "ignore":
                    yield "pgtrigger.ignore"
                # arrange() passes every refusal; tests only.
                if node.module == "kukgrade.testing" or (
                    node.module == "kukgrade" and alias.name == "testing"
                ):
                    yield "kukgrade.testing"
                if alias.name == "QuerySet" and alias.asname:
                    yield "QuerySet (renamed)"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "kukgrade.kept" and alias.asname:
                    kept_names.add(alias.asname)
                if alias.name == "kukgrade.testing":
                    yield "kukgrade.testing"
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if any(words in node.value for words in TRIGGERS_OFF):
                yield "triggers off in SQL"
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        owner = _dotted(node.func.value)
        if owner in kept_names and node.func.attr in BYPASSES:
            yield f"kept.{node.func.attr}"
        elif owner == "pgtrigger" and node.func.attr == "ignore":
            yield "pgtrigger.ignore"
        elif owner.split(".")[-1] == "QuerySet" and node.func.attr in {
            "update",
            "delete",
        }:
            yield f"QuerySet.{node.func.attr}"


def test_only_the_allowed_modules_pass_the_kept_records_guard() -> None:
    found: dict[str, set[str]] = {}
    for path in _app_modules():
        relative = path.relative_to(BACKEND).as_posix()
        if relative == "kukgrade/kept.py":
            continue
        calls = set(_calls(path))
        if calls:
            found[relative] = calls

    assert set(found) == set(ALLOWED), found
    # The base QuerySet's update and delete and pgtrigger's ignore pass the
    # guard silently: only kept's helpers, called as kept.<helper>, which say
    # why and are what this test reads.
    unnamed = {
        "QuerySet.update",
        "QuerySet.delete",
        "QuerySet (renamed)",
        "pgtrigger.ignore",
        "kept (imported by name)",
        "triggers off in SQL",
        "kukgrade.testing",
    }
    silent = {where: calls & unnamed for where, calls in found.items()}
    assert {where: calls for where, calls in silent.items() if calls} == {}


def test_a_bypass_says_why() -> None:
    with pytest.raises(ValueError, match="Say why"), kept.bypassing(reason=" "):
        pass


def test_no_bypass_removes_a_row_that_goes_with_its_parent() -> None:
    with pytest.raises(ValueError, match="goes only with"):
        kept.bypass_delete(AssessmentItemComment.objects.all(), reason="Tidying.")


# --------------------------------------------------------------------------
# The database refuses what the ORM refuses
# --------------------------------------------------------------------------


def _sql(statement: str, *params: int | str, check_now: bool = False) -> None:
    """Run raw SQL in its own savepoint, as psql or a hand-written migration
    would; `check_now` runs the checks the commit would run, there and then."""
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)
        if check_now:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def _refused(statement: str, *params: int | str) -> None:
    # Refused, the savepoint rolls back, the checks' timing with it.
    with pytest.raises(DatabaseError, match="kept|pgtrigger"):
        _sql(statement, *params, check_now=True)


def test_an_audit_event_is_never_changed_or_removed() -> None:
    finalised_outcome(locked_completed_candidate()[0])
    event = AuditEvent.objects.first()
    assert event is not None

    _refused("UPDATE audit_auditevent SET summary = 'x' WHERE id = %s", event.pk)
    _refused("DELETE FROM audit_auditevent WHERE id = %s", event.pk)

    with kept.bypassing(AuditEvent, reason="Erasing a student's details."):
        _sql("UPDATE audit_auditevent SET summary = 'x' WHERE id = %s", event.pk)
    event.refresh_from_db()
    assert event.summary == "x"


def test_a_final_decision_is_kept_and_a_proposal_is_not() -> None:
    decided = finalised_outcome(locked_completed_candidate()[0])
    _session, undecided = locked_session_with_undecided_candidate()
    from gradings.outcome_services import propose_for_candidate

    proposal = propose_for_candidate(undecided, "PASS", "", user("kept-p@example.com"))
    table = CandidateOutcome._meta.db_table
    entries = OutcomeProposal._meta.db_table
    [decided_entry] = decided.proposals.all()
    [open_entry] = proposal.proposals.all()

    _refused(f"UPDATE {table} SET decision_notes = 'x' WHERE id = %s", decided.pk)  # noqa: S608
    # Who decided and who proposed, as they were titled then.
    _refused(f"UPDATE {table} SET decided_by_title = 'x' WHERE id = %s", decided.pk)  # noqa: S608
    _refused(
        f"UPDATE {entries} SET proposed_by_title = 'x' WHERE id = %s",  # noqa: S608
        decided_entry.pk,
    )
    _refused(f"DELETE FROM {table} WHERE id = %s", decided.pk)  # noqa: S608
    # What is not the decision itself may change.
    _sql(f"UPDATE {table} SET updated_at = now() WHERE id = %s", decided.pk)  # noqa: S608
    _sql(f"UPDATE {entries} SET proposal_notes = 'y' WHERE id = %s", open_entry.pk)  # noqa: S608
    _sql(f"DELETE FROM {entries} WHERE id = %s", open_entry.pk)  # noqa: S608
    _sql(f"DELETE FROM {table} WHERE id = %s", proposal.pk)  # noqa: S608


def test_a_promotion_is_never_changed_or_removed() -> None:
    outcome = finalised_outcome(locked_completed_candidate()[0])
    promotion = promote_candidate(outcome, promoter("kept-promoter@example.com"))
    table = Promotion._meta.db_table

    _refused(f"UPDATE {table} SET notes = 'x' WHERE id = %s", promotion.pk)  # noqa: S608
    _refused(f"DELETE FROM {table} WHERE id = %s", promotion.pk)  # noqa: S608
    _sql(f"UPDATE {table} SET updated_at = now() WHERE id = %s", promotion.pk)  # noqa: S608


def test_a_comment_and_a_mark_change_go_only_with_their_item() -> None:
    from gradings.assessment_services import update_candidate_assessment_item

    prepared = assessment(
        candidate=candidate(session=grading_session(status=GradingSession.Status.OPEN)),
        status=CandidateAssessment.Status.IN_PROGRESS,
    )
    item = prepared.items.first()
    assert item is not None
    marker = user("kept-marker@example.com")
    comment = add_item_comment(item, "Strong stances.", marker)
    update_candidate_assessment_item(item, result="MET", assessor=marker)
    change = AssessmentItemResultChange.objects.get(item=item)

    for table, column, row in (
        # Its words change only through an edit (below); who wrote it, never.
        (AssessmentItemComment._meta.db_table, "author_title", comment.pk),
        (AssessmentItemResultChange._meta.db_table, "reason", change.pk),
    ):
        _refused(f"UPDATE {table} SET {column} = 'x' WHERE id = %s", row)  # noqa: S608
        _refused(f"DELETE FROM {table} WHERE id = %s", row)  # noqa: S608

    # With the assessment they belong to, they go (Django's cascade).
    with transaction.atomic():
        CandidateAssessment.objects.filter(pk=prepared.pk).delete()
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert not AssessmentItemComment.objects.filter(pk=comment.pk).exists()


def test_what_the_workbook_said_is_kept_and_a_decision_is_not() -> None:
    from data_imports.testing import legacy_record

    record = legacy_record()
    table = LegacyGradingRecord._meta.db_table

    _refused(f"UPDATE {table} SET source_name = 'x' WHERE id = %s", record.pk)  # noqa: S608
    _refused(f"DELETE FROM {table} WHERE id = %s", record.pk)  # noqa: S608
    # The columns set after import (decisions, a void, bookkeeping) may change.
    _sql(f"UPDATE {table} SET updated_at = now() WHERE id = %s", record.pk)  # noqa: S608


def test_every_kept_model_has_its_database_refusal() -> None:
    from django.apps import apps

    for model in apps.get_models():
        if issubclass(model, kept.KeptModel):
            names = {trigger.name for trigger in model._meta.triggers}  # type: ignore[attr-defined]
            assert kept.NO_UPDATE in names, model.__name__
            assert names & {kept.NO_DELETE, kept.GOES_WITH_PARENT}, model.__name__


def test_the_bypass_passes_only_the_model_named() -> None:
    outcome = finalised_outcome(locked_completed_candidate()[0])
    promotion = promote_candidate(outcome, promoter("kept-only@example.com"))

    with kept.bypassing(AuditEvent, reason="Erasing a student's details."):
        _refused(
            f"UPDATE {Promotion._meta.db_table} SET notes = 'x' WHERE id = %s",  # noqa: S608
            promotion.pk,
        )


# --------------------------------------------------------------------------
# What a final decision rests on, kept once it is recorded
# --------------------------------------------------------------------------


def _decided() -> tuple[CandidateOutcome, int]:
    built, generated = locked_completed_candidate()
    item = generated.items.first()
    assert item is not None
    return finalised_outcome(built), item.pk


def test_a_decided_registration_assessment_and_marks_are_kept() -> None:
    outcome, item = _decided()
    candidate_table = outcome.candidate._meta.db_table
    assessment_table = CandidateAssessment._meta.db_table
    item_table = CandidateAssessmentItem._meta.db_table

    for statement, row in (
        (
            f"UPDATE {candidate_table} SET notes = 'x' WHERE id = %s",
            outcome.candidate_id,
        ),
        (f"DELETE FROM {candidate_table} WHERE id = %s", outcome.candidate_id),
        (
            f"UPDATE {assessment_table} SET notes = 'x' WHERE id = %s",
            outcome.assessment_id,
        ),
        (f"DELETE FROM {assessment_table} WHERE id = %s", outcome.assessment_id),
        (f"UPDATE {item_table} SET result = 'NOT_MET' WHERE id = %s", item),
        (f"UPDATE {item_table} SET assessor_title = 'x' WHERE id = %s", item),
        (f"DELETE FROM {item_table} WHERE id = %s", item),
    ):
        _refused(statement, row)
    # Saving with nothing changed is no change.
    _sql(f"UPDATE {item_table} SET updated_at = now() WHERE id = %s", item)  # noqa: S608


def test_before_the_decision_the_marks_may_change_and_the_copy_never() -> None:
    prepared = assessment(
        candidate=candidate(session=grading_session(status=GradingSession.Status.OPEN)),
        status=CandidateAssessment.Status.IN_PROGRESS,
    )
    item = prepared.items.first()
    assert item is not None
    table = CandidateAssessmentItem._meta.db_table

    _sql(
        f"UPDATE {table} SET result = 'NOT_MET', assessor_id = %s, "  # noqa: S608
        "assessed_at = now() WHERE id = %s",
        str(user("kept-before@example.com").pk),
        item.pk,
    )
    for column in ("item_name", "requirement_notes", "required"):
        value = "false" if column == "required" else "'x'"
        _refused(f"UPDATE {table} SET {column} = {value} WHERE id = %s", item.pk)  # noqa: S608
    # The registration and the assessment change as the grading runs.
    for other, row in (
        (GradingCandidate._meta.db_table, prepared.candidate_id),
        (CandidateAssessment._meta.db_table, prepared.pk),
    ):
        _sql(f"UPDATE {other} SET notes = 'x' WHERE id = %s", row)  # noqa: S608


def test_nothing_is_added_under_a_decided_grading() -> None:
    _outcome, item = _decided()
    marked = CandidateAssessmentItem.objects.get(pk=item)
    marker = user("kept-adds@example.com")

    with pytest.raises(DatabaseError, match="kept"), transaction.atomic():
        marked.pk = None
        marked.position = 999
        marked.save()
    with pytest.raises(DatabaseError, match="kept"), transaction.atomic():
        AssessmentItemComment.objects.create(item_id=item, body="Late.", author=marker)
    with pytest.raises(DatabaseError, match="kept"), transaction.atomic():
        AssessmentItemResultChange.objects.create(
            item_id=item,
            sequence=99,
            from_result="MET",
            to_result="NOT_MET",
            changed_by=marker,
            reason="Late.",
        )


def test_a_mark_is_saved_alone_whatever_the_copy_holds() -> None:
    # The copy is written as the syllabus held it; marking writes only the mark.
    from gradings.assessment_services import update_candidate_assessment_item

    prepared = assessment(
        candidate=candidate(session=grading_session(status=GradingSession.Status.OPEN)),
        status=CandidateAssessment.Status.IN_PROGRESS,
    )
    item = prepared.items.first()
    assert item is not None
    arrange(CandidateAssessmentItem.objects.filter(pk=item.pk), item_name="Stance ")
    item.refresh_from_db()

    update_candidate_assessment_item(
        item, result="MET", assessor=user("kept-spaces@example.com")
    )

    item.refresh_from_db()
    assert (item.result, item.item_name) == ("MET", "Stance ")


def test_a_decided_items_link_to_the_syllabus_clears_when_the_syllabus_goes() -> None:
    _outcome, item = _decided()
    marked = CandidateAssessmentItem.objects.get(pk=item)
    requirement = marked.source_requirement
    assert requirement is not None

    requirement.delete()

    marked.refresh_from_db()
    assert marked.source_requirement is None
    assert marked.item_name
    # Cleared, never pointed elsewhere.
    other = CandidateAssessmentItem.objects.exclude(pk=item).exclude(source_rank=None)
    elsewhere = other.values_list("source_item_id", flat=True).first()
    assert elsewhere is not None
    _refused(
        f"UPDATE {CandidateAssessmentItem._meta.db_table} "  # noqa: S608
        "SET source_item_id = %s WHERE id = %s",
        elsewhere,
        item,
    )


@pytest.mark.parametrize("ending", ["cancelled", "imported", "expired"])
def test_a_finished_import_stays_as_it_ended(ending: str) -> None:
    from data_imports.models import ImportBatch
    from data_imports.services import (
        cancel_import_batch,
        commit_student_import,
        expire_import_batch,
        save_import_mapping,
    )
    from data_imports.tests import (
        CLEAN_ROW,
        STANDARD_MAPPING,
        admin_user,
        student_workbook,
        upload_batch,
    )

    administrator = admin_user()
    batch = upload_batch(
        content=student_workbook([CLEAN_ROW]), uploaded_by=administrator
    )
    table = ImportBatch._meta.db_table
    # While it is open, it changes as it is checked.
    _sql(f"UPDATE {table} SET updated_at = now() WHERE id = %s", batch.pk)  # noqa: S608

    if ending == "cancelled":
        cancel_import_batch(batch, actor=administrator)
    elif ending == "expired":
        assert expire_import_batch(batch.pk, max_age=timedelta(0))
    else:
        mapped = save_import_mapping(batch, column_mapping=STANDARD_MAPPING)
        commit_student_import(mapped, actor=administrator)
    _refused(f"UPDATE {table} SET uploaded_by_title = 'x' WHERE id = %s", batch.pk)  # noqa: S608
    _sql(f"UPDATE {table} SET updated_at = now() WHERE id = %s", batch.pk)  # noqa: S608
    _refused(f"DELETE FROM {table} WHERE id = %s", batch.pk)  # noqa: S608


# --------------------------------------------------------------------------
# A quiet mark change, and a comment edit, only while marking
# --------------------------------------------------------------------------


def _marked_item(name: str = "a", *, reasoned: bool = False) -> CandidateAssessmentItem:
    from gradings.assessment_services import update_candidate_assessment_item

    prepared = assessment(
        candidate=candidate(session=grading_session(status=GradingSession.Status.OPEN)),
        status=CandidateAssessment.Status.IN_PROGRESS,
    )
    item = prepared.items.first()
    assert item is not None
    update_candidate_assessment_item(
        item, result="MET", assessor=user(f"window-{name}@example.com")
    )
    if reasoned:
        update_candidate_assessment_item(
            item,
            result="NOT_MET",
            reason="Missed a kick.",
            assessor=user(f"window-{name}-reviser@example.com"),
        )
    item.refresh_from_db()
    return item


def _quiet_change(item: CandidateAssessmentItem, **fields: object) -> None:
    last = item.changes.order_by("-sequence").first()
    assert last is not None
    AssessmentItemResultChange.objects.bulk_create(
        [
            AssessmentItemResultChange(
                item=item,
                sequence=last.sequence + 1,
                from_result=item.result,
                to_result="NOT_ASSESSED",
                changed_by_id=last.changed_by_id,
                quiet=True,
                **fields,
            )
        ]
    )


def test_a_quiet_change_is_refused_outside_the_marking_window() -> None:
    completed = _marked_item()
    arrange(
        CandidateAssessment.objects.filter(pk=completed.assessment_id),
        status=CandidateAssessment.Status.COMPLETED,
        completed_at=timezone.now(),
    )
    locked = _marked_item("locked")
    arrange(
        GradingSession.objects.filter(pk=locked.assessment.candidate.session_id),
        status=GradingSession.Status.LOCKED,
    )

    for item in (completed, locked):
        with pytest.raises(DatabaseError, match="kept"), transaction.atomic():
            _quiet_change(item)
    with kept.bypassing(AssessmentItemResultChange, reason="The demo's past marks."):
        _quiet_change(completed)
    assert completed.changes.filter(quiet=True).count() == 1


def test_a_quiet_change_is_refused_after_a_reasoned_one() -> None:
    item = _marked_item(reasoned=True)

    with pytest.raises(DatabaseError, match="kept"), transaction.atomic():
        _quiet_change(item)


def test_a_quiet_row_has_no_reason_and_is_not_after_the_lock() -> None:
    item = _marked_item()

    for fields in ({"reason": "Oops."}, {"after_lock": True}):
        with pytest.raises(IntegrityError), transaction.atomic():
            _quiet_change(item, **fields)
    _quiet_change(item)


def test_a_comment_body_changes_only_while_marking() -> None:
    marking = _marked_item("comment-open")
    done = _marked_item("comment-done")
    comments = {
        item.pk: add_item_comment(item, "Good kicks.", user(f"c-{item.pk}@example.com"))
        for item in (marking, done)
    }
    arrange(
        CandidateAssessment.objects.filter(pk=done.assessment_id),
        status=CandidateAssessment.Status.COMPLETED,
        completed_at=timezone.now(),
    )
    table = AssessmentItemComment._meta.db_table

    _sql(
        f"UPDATE {table} SET body = 'Low stance.' WHERE id = %s",
        comments[marking.pk].pk,
    )  # noqa: S608
    _refused(
        f"UPDATE {table} SET body = 'Low stance.' WHERE id = %s", comments[done.pk].pk
    )  # noqa: S608
    with kept.bypassing(AssessmentItemComment, reason="The demo's past comments."):
        _sql(f"UPDATE {table} SET body = 'Seeded.' WHERE id = %s", comments[done.pk].pk)  # noqa: S608


def test_a_comments_author_and_time_never_change() -> None:
    item = _marked_item("comment-author")
    comment = add_item_comment(item, "Good kicks.", user("c-author@example.com"))
    other = user("c-other@example.com")
    table = AssessmentItemComment._meta.db_table

    _refused(
        f"UPDATE {table} SET author_id = %s WHERE id = %s",  # noqa: S608
        str(other.pk),
        comment.pk,
    )
    _refused(f"UPDATE {table} SET created_at = now() WHERE id = %s", comment.pk)  # noqa: S608
