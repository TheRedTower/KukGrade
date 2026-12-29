"""Closed states hold (build guard G2).

Every public service that writes is either called here in each closed state
of what it writes, with the result the written rules give, or listed in
OUTSIDE with why nothing it writes can be closed. The closed states: a locked
session (no final decision yet), a decided candidate, a completed session, an
archived one, a student who has left, and one deleted while a screen still
showed them. A new service, or a new way to write, fails the build until it
is here.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, NamedTuple, cast

import pytest
from django.apps import apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from accounts.models import User
from data_imports.services import commit_student_import, save_import_mapping
from data_imports.test_mapping import MAPPING, club_file, row
from data_imports.testing import legacy_record
from gradings import assessment_services, outcome_services, services
from gradings.legacy_person_services import link_person
from gradings.legacy_services import (
    link_legacy_record_to_student,
    unlink_legacy_record_from_student,
)
from gradings.models import (
    AssessmentItemComment,
    CandidateAssessment,
    CandidateAssessmentItem,
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
)
from gradings.testing import (
    assessment,
    candidate,
    complete_assessment,
    grading_session,
    rank,
    staff,
    student,
)
from kukgrade.testing import (
    BACKEND,
    app_modules,
    is_service_module,
    model_write_calls,
    relative,
)
from students import services as student_services
from students.models import Student
from students.testing import leave

# --------------------------------------------------------------------------
# Which services write
# --------------------------------------------------------------------------


def public_writers() -> set[str]:
    """Every public function of a service module that writes a record or
    records an audit event, itself or through any function it calls."""
    calls: dict[tuple[str, str], set[str]] = {}
    writers: set[tuple[str, str]] = set()
    for path in app_modules():
        where = relative(path)
        writing = {call.scope.split(".")[0] for call in model_write_calls(path)}
        for node in ast.parse(path.read_text()).body:
            if not isinstance(node, ast.FunctionDef):
                continue
            called = {
                call.func.id if isinstance(call.func, ast.Name) else call.func.attr
                for call in ast.walk(node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name | ast.Attribute)
            }
            calls[where, node.name] = called
            if node.name in writing or called & {"record", "record_many"}:
                writers.add((where, node.name))
    # Through the functions they call, by name: a writer's caller writes too.
    names = {name for _where, name in writers}
    grew = True
    while grew:
        grew = False
        for key, called in calls.items():
            if key not in writers and called & names:
                writers.add(key)
                names.add(key[1])
                grew = True
    return {
        f"{where}:{name}"
        for where, name in writers
        if not name.startswith("_") and is_service_module(BACKEND / where)
    }


# A service that writes nothing with a closed state, and why.
ACCOUNTS = "writes accounts, which have no closed state"
IMPORT_ROWS = "writes only the import's own file and working rows"
HISTORY = "writes imported history, which has no closed state"
PEOPLE = "decides about imported people; only linking one touches a student"
OUTSIDE = {
    "accounts/services.py:change_own_password": ACCOUNTS,
    "accounts/services.py:create_platform_user": ACCOUNTS,
    "accounts/services.py:delete_platform_user": ACCOUNTS,
    "accounts/services.py:reset_password": ACCOUNTS,
    "accounts/services.py:set_admin_site_access": ACCOUNTS,
    "accounts/services.py:set_user_authority": ACCOUNTS,
    "accounts/services.py:update_platform_user": ACCOUNTS,
    "data_imports/services.py:cancel_import_batch": IMPORT_ROWS,
    "data_imports/services.py:choose_import_sheet": IMPORT_ROWS,
    "data_imports/services.py:choose_legacy_sheets": IMPORT_ROWS,
    "data_imports/services.py:correct_import_row": IMPORT_ROWS,
    "data_imports/services.py:create_import_batch": IMPORT_ROWS,
    "data_imports/services.py:expire_import_batch": IMPORT_ROWS,
    "data_imports/services.py:expire_stale_import_batches": IMPORT_ROWS,
    "data_imports/services.py:leave_out_rows_needing_attention": IMPORT_ROWS,
    "data_imports/services.py:prune_finished_import_rows": IMPORT_ROWS,
    "data_imports/services.py:remove_orphaned_uploads": IMPORT_ROWS,
    "data_imports/services.py:resolve_legacy_check": IMPORT_ROWS,
    "data_imports/services.py:save_import_mapping": IMPORT_ROWS,
    "data_imports/services.py:set_import_row_excluded": IMPORT_ROWS,
    "data_imports/services.py:commit_legacy_grading_import": (
        "saves imported history unlinked; a student is linked to it later, "
        "through link_person"
    ),
    "data_imports/services.py:void_import_records": HISTORY,
    "gradings/legacy_person_services.py:confirm_people": PEOPLE,
    "gradings/legacy_person_services.py:leave_for_later": PEOPLE,
    "gradings/legacy_person_services.py:mark_not_a_student": PEOPLE,
    "gradings/legacy_person_services.py:merge_people": PEOPLE,
    "gradings/legacy_person_services.py:move_records": PEOPLE,
    "gradings/legacy_person_services.py:reopen_person": PEOPLE,
    "gradings/legacy_person_services.py:split_person": PEOPLE,
    "gradings/legacy_services.py:create_legacy_grading_records": HISTORY,
    "gradings/legacy_services.py:resolve_legacy_rank": HISTORY,
    "gradings/legacy_services.py:void_legacy_record": HISTORY,
    "gradings/legacy_services.py:void_legacy_records_from": HISTORY,
    "gradings/services.py:create_grading_session": (
        "makes a new session, which starts as a draft"
    ),
}

# --------------------------------------------------------------------------
# The closed states
# --------------------------------------------------------------------------

SESSION_STATES = ("locked", "decided", "completed", "archived")
STUDENT_STATES = ("left", "deleted")
PASS = CandidateOutcome.Outcome.PASS


@dataclass
class World:
    """One closed state: `actor` holds every authority, so a refusal is the
    state's doing, never a missing permission."""

    actor: User
    student: Student
    session: GradingSession
    candidate: GradingCandidate | None = None
    assessment: CandidateAssessment | None = None
    item: CandidateAssessmentItem | None = None
    outcome: CandidateOutcome | None = None
    # A second candidate's form, never started: they were withdrawn first.
    withdrawn_form: CandidateAssessment | None = None
    # What a cell sets up before the call, so the check sees only the call.
    ready: dict[str, Any] = field(default_factory=dict)


def _everything(email: str) -> User:
    return staff(email, is_superuser=True, is_staff=True)


def _graded(state: str, *, dbn: bool = False) -> World:
    """One graded candidate, held at White (or as a DBN, grading for a
    stripe), and one withdrawn before their form was started, in a session
    taken to `state`. A Pass is never promoted here: promoting is a cell."""
    actor = _everything(f"{state}-master@example.com")
    session = grading_session(status=GradingSession.Status.OPEN)
    held, testing = ("DAHN_BO", "JKN") if dbn else ("WHITE", "YELLOW_STRIPE")
    built = candidate(
        session=session,
        student=student(current_rank=rank(held)),
        testing_for_rank=rank(testing),
    )
    marked = assessment(candidate=built)
    # Written before the form is completed, while a comment can still be added:
    # it is what a closed state is asked to let someone reword.
    AssessmentItemComment.objects.create(
        item=marked.items.filter(required=True).order_by("pk")[0],
        author=actor,
        body="Footwork steadier.",
    )
    assessed = complete_assessment(marked)
    stayed_away = candidate(
        session=session, student=student(first_name="Ivo", last_name="Brandt")
    )
    form = assessment(candidate=stayed_away)
    services.apply_candidate_update(
        stayed_away,
        status=GradingCandidate.Status.WITHDRAWN,
        withdrawal_reason=GradingCandidate.WithdrawalReason.ABSENT,
        actor=actor,
    )
    services.transition_grading_session(
        session, GradingSession.Status.LOCKED, actor=actor
    )
    built = GradingCandidate.objects.get(pk=built.pk)
    outcome = outcome_services.propose_for_candidate(
        built, PASS, "Ready for the next belt.", actor
    )
    if state != "locked":
        outcome = outcome_services.finalise_candidate_outcome(
            outcome, PASS, "Passed.", "", actor
        )
    if state in {"completed", "archived"}:
        services.transition_grading_session(
            GradingSession.objects.get(pk=session.pk),
            GradingSession.Status.COMPLETED,
            actor=actor,
        )
    if state == "archived":
        services.archive_grading_session(
            GradingSession.objects.get(pk=session.pk), actor
        )
    built = GradingCandidate.objects.get(pk=built.pk)
    return World(
        actor=actor,
        student=built.student,
        session=built.session,
        candidate=built,
        assessment=CandidateAssessment.objects.get(pk=assessed.pk),
        item=assessed.items.filter(required=True).order_by("pk").first(),
        outcome=CandidateOutcome.objects.get(pk=outcome.pk),
        withdrawn_form=CandidateAssessment.objects.get(pk=form.pk),
    )


def _graded_as_dbn(state: str) -> World:
    return _graded(state, dbn=True)


def _student_gone(state: str) -> World:
    actor = _everything(f"{state}-admin@example.com")
    gone = student(first_name="Sam", last_name="Reyes")
    if state == "left":
        gone = leave(gone)
    else:
        # A screen still holds the student; someone else deleted them.
        student_services.delete_student(Student.objects.get(pk=gone.pk), actor)
    return World(
        actor=actor,
        student=gone,
        session=grading_session(status=GradingSession.Status.OPEN),
    )


def _linked_then_gone(state: str) -> World:
    """A student with imported history linked to them, who then left."""
    actor = _everything(f"{state}-linked@example.com")
    linked = student(first_name="Ada", last_name="Park")
    world = World(
        actor=actor,
        student=linked,
        session=grading_session(status=GradingSession.Status.OPEN),
    )
    world.ready["record"] = legacy_record(student=linked)
    world.student = leave(linked)
    return world


def build(state: str) -> World:
    if state in SESSION_STATES:
        return _graded(state)
    assert state in STUDENT_STATES, state
    return _student_gone(state)


# --------------------------------------------------------------------------
# The expected results
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Expect:
    """refused: raises ValidationError or PermissionDenied, changing nothing.
    allowed: returns, having changed something. untouched: a sweep that runs
    and leaves this record alone. not_applicable: the state cannot arise."""

    result: str
    rule: str = ""
    question: str = ""


REFUSED = Expect("refused")
# A bulk action's answer: this row refused, with why, and nothing written.
REPORTED = Expect("reported")


def allowed(rule: str) -> Expect:
    return Expect("allowed", rule=rule)


def untouched(rule: str) -> Expect:
    return Expect("untouched", rule=rule)


def not_applicable(why: str) -> Expect:
    return Expect("not_applicable", rule=why)


def today(result: str, question: str) -> Expect:
    """No written rule decides this: today's result, asked of the owner."""
    return Expect(result, question=question)


# The written rules an allowed cell names: a doc and a heading in it.
WORKFLOW = "docs/features.md#the-grading-workflow"
STUDENTS = "docs/features.md#students"
ROLES = "docs/features.md#roles-and-permissions"

Call = Callable[[World], object]


class Cell(NamedTuple):
    call: Call
    expect: Expect
    arrange: Callable[[World], None] | None = None
    world: Callable[[str], World] = build


def _newcomer(world: World) -> None:
    world.ready["student"] = student(first_name="Noor", last_name="Haddad")


def _a_record(world: World) -> None:
    world.ready["record"] = legacy_record()


def _stage(world: World) -> object:
    assert world.outcome is not None
    return outcome_services.stage_final_decision(
        world.outcome, PASS, "", "", world.actor, revision=1
    )


def _discard(world: World) -> object:
    assert world.outcome is not None
    return outcome_services.discard_staged_decision(
        world.outcome, world.actor, revision=1
    )


def _import_student_again(world: World) -> object:
    batch = club_file(row(world.student.wksa_id), admin=world.actor)
    save_import_mapping(batch, column_mapping=MAPPING)
    return commit_student_import(batch, actor=world.actor)


def _link_record(world: World) -> object:
    return link_legacy_record_to_student(
        world.ready["record"], world.student, actor=world.actor
    )


def _link_person(world: World) -> object:
    person = world.ready["record"].person
    assert person is not None
    return link_person(
        person.pk, world.student, version=person.version, actor=world.actor
    )


def _inactive_for_years(world: World) -> None:
    """Six years since their status last changed: Inactive, unless Left."""
    long_ago = timezone.now() - timedelta(days=366 * 6)
    found = Student.objects.filter(pk=world.student.pk)
    found.exclude(status=Student.Status.LEFT).update(status=Student.Status.INACTIVE)
    found.update(status_changed_at=long_ago)


# Each service's cells, by state. A service with two kinds of call under
# different rules names the second as "<service> <what it does>".
def _each(
    call: Call,
    arrange: Callable[[World], None] | None = None,
    world: Callable[[str], World] = build,
    **expects: Expect,
) -> dict[str, Cell]:
    return {
        state: Cell(call, expect, arrange, world) for state, expect in expects.items()
    }


def _closed(
    call: Call,
    arrange: Callable[[World], None] | None = None,
    expect: Expect = REFUSED,
    world: Callable[[str], World] = build,
) -> dict[str, Cell]:
    """One result, refused unless named, in every closed state of a session."""
    return _each(call, arrange, world, **dict.fromkeys(SESSION_STATES, expect))


def _c(world: World) -> GradingCandidate:
    assert world.candidate is not None
    return world.candidate


def _a(world: World) -> CandidateAssessment:
    assert world.assessment is not None
    return world.assessment


def _i(world: World) -> CandidateAssessmentItem:
    assert world.item is not None
    return world.item


def _w(world: World) -> CandidateAssessment:
    assert world.withdrawn_form is not None
    return world.withdrawn_form


def _o(world: World) -> CandidateOutcome:
    assert world.outcome is not None
    return world.outcome


FIXED = "Once the decision is recorded, the candidate's record is fixed."

MATRIX: dict[str, dict[str, Cell]] = {
    # gradings/services.py
    "gradings/services.py:transition_grading_session": _closed(
        lambda w: services.transition_grading_session(
            w.session, GradingSession.Status.OPEN, actor=w.actor, reason="Again."
        ),
    ),
    "gradings/services.py:update_grading_session": _each(
        lambda w: services.update_grading_session(
            w.session, changes={"title": "Renamed grading"}, actor=w.actor
        ),
        locked=allowed(WORKFLOW),
        decided=allowed(WORKFLOW),
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/services.py:withdraw_locked_candidate": _each(
        lambda w: services.withdraw_locked_candidate(
            _c(w),
            reason=GradingCandidate.WithdrawalReason.OTHER,
            note="Injured on the day.",
            actor=w.actor,
        ),
        locked=allowed(WORKFLOW),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/services.py:delete_grading_session": _each(
        lambda w: services.delete_grading_session(w.session, actor=w.actor),
        locked=allowed(ROLES),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/services.py:archive_grading_session": _each(
        lambda w: services.archive_grading_session(w.session, w.actor),
        locked=REFUSED,
        decided=REFUSED,
        completed=allowed(WORKFLOW),
        archived=REFUSED,
    ),
    "gradings/services.py:restore_grading_session": _each(
        lambda w: services.restore_grading_session(w.session, w.actor),
        locked=REFUSED,
        decided=REFUSED,
        completed=REFUSED,
        archived=allowed(WORKFLOW),
    ),
    "gradings/services.py:register_candidate": _closed(
        lambda w: services.register_candidate(
            session=w.session,
            student=w.ready["student"],
            testing_for_rank=rank("YELLOW_STRIPE"),
            actor=w.actor,
        ),
        _newcomer,
    ),
    "gradings/services.py:register_candidate a student gone": _each(
        lambda w: services.register_candidate(
            session=w.session,
            student=w.student,
            testing_for_rank=rank("YELLOW_STRIPE"),
            actor=w.actor,
        ),
        left=REFUSED,
        deleted=REFUSED,
    ),
    "gradings/services.py:bulk_register_candidates": _closed(
        lambda w: services.bulk_register_candidates(
            session=w.session, rows=[{"student": w.ready["student"]}], actor=w.actor
        ),
        _newcomer,
        REPORTED,
    ),
    "gradings/services.py:bulk_register_candidates a student gone": _each(
        lambda w: services.bulk_register_candidates(
            session=w.session, rows=[{"student": w.student}], actor=w.actor
        ),
        left=REPORTED,
        deleted=REPORTED,
    ),
    "gradings/services.py:apply_candidate_update": _closed(
        lambda w: services.apply_candidate_update(
            _c(w), testing_for_rank=rank("YELLOW"), actor=w.actor
        ),
    ),
    "gradings/services.py:delete_candidate": _closed(
        lambda w: services.delete_candidate(_c(w), actor=w.actor),
    ),
    "gradings/services.py:bulk_update_candidate_status": _closed(
        lambda w: services.bulk_update_candidate_status(
            candidates=[_c(w)],
            new_status=GradingCandidate.Status.WITHDRAWN,
            withdrawal_reason=GradingCandidate.WithdrawalReason.ABSENT,
            actor=w.actor,
        ),
        expect=REPORTED,
    ),
    # gradings/assessment_services.py
    "gradings/assessment_services.py:delete_candidate_assessment": _each(
        lambda w: assessment_services.delete_candidate_assessment(_a(w), w.actor),
        locked=today(
            "allowed",
            "In a locked session, a candidate's completed assessment can still be "
            "deleted while they have no final decision, leaving a locked session "
            "with a candidate who has no assessment. Should it be refused after "
            "the lock?",
        ),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/assessment_services.py:generate_candidate_assessment": _closed(
        lambda w: assessment_services.generate_candidate_assessment(_c(w), w.actor),
    ),
    "gradings/assessment_services.py:bulk_generate_candidate_assessments": _closed(
        lambda w: assessment_services.bulk_generate_candidate_assessments(
            candidates=[_c(w)], generated_by=w.actor
        ),
        expect=REPORTED,
    ),
    "gradings/assessment_services.py:update_candidate_assessment": _closed(
        lambda w: assessment_services.update_candidate_assessment(
            _a(w), status=CandidateAssessment.Status.IN_PROGRESS, actor=w.actor
        ),
    ),
    "gradings/assessment_services.py:update_candidate_assessment "
    "a withdrawn candidate's form": _closed(
        lambda w: assessment_services.update_candidate_assessment(
            _w(w), notes="Moved away before the grading.", actor=w.actor
        ),
        expect=today(
            "allowed",
            "A withdrawn candidate's form that was never started can still have "
            "its notes changed, or be deleted, once the session is locked, "
            "completed or archived. Should it be fixed with the session?",
        ),
    ),
    "gradings/assessment_services.py:delete_candidate_assessment "
    "a withdrawn candidate's form": _closed(
        lambda w: assessment_services.delete_candidate_assessment(_w(w), w.actor),
        expect=today(
            "allowed",
            "A withdrawn candidate's form that was never started can still have "
            "its notes changed, or be deleted, once the session is locked, "
            "completed or archived. Should it be fixed with the session?",
        ),
    ),
    "gradings/assessment_services.py:bulk_start_candidate_assessments": _closed(
        lambda w: assessment_services.bulk_start_candidate_assessments(
            assessments=[_a(w)], actor=w.actor
        ),
        expect=REPORTED,
    ),
    "gradings/assessment_services.py:update_candidate_assessment_item": _each(
        lambda w: assessment_services.update_candidate_assessment_item(
            _i(w),
            result=CandidateAssessmentItem.Result.NOT_MET,
            reason="Seen again on the video.",
            assessor=w.actor,
        ),
        locked=allowed(WORKFLOW),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/assessment_services.py:add_item_comment": _each(
        lambda w: assessment_services.add_item_comment(
            _i(w), "Footwork steadier.", w.actor
        ),
        locked=allowed(WORKFLOW),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    # Rewording is for the candidate being marked, so every closed state refuses it.
    "gradings/assessment_services.py:edit_item_comment": _closed(
        lambda w: assessment_services.edit_item_comment(
            AssessmentItemComment.objects.get(item=_i(w)), "Reworded.", w.actor
        ),
    ),
    # gradings/outcome_services.py
    "gradings/outcome_services.py:propose_for_candidate": _each(
        lambda w: outcome_services.propose_for_candidate(
            _c(w), PASS, "Revised.", w.actor
        ),
        locked=allowed(WORKFLOW),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/outcome_services.py:finalise_candidate_outcome": _each(
        lambda w: outcome_services.finalise_candidate_outcome(
            _o(w), PASS, "Passed.", "", w.actor
        ),
        locked=allowed(WORKFLOW),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/outcome_services.py:stage_final_decision": _each(
        _stage,
        locked=allowed(WORKFLOW),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "gradings/outcome_services.py:discard_staged_decision": _each(
        _discard,
        locked=allowed(WORKFLOW),
        # Recording the decision removed what was staged: nothing to take off.
        decided=untouched(WORKFLOW),
        completed=untouched(WORKFLOW),
        archived=untouched(WORKFLOW),
    ),
    "gradings/outcome_services.py:promote_candidate": _each(
        lambda w: outcome_services.promote_candidate(_o(w), w.actor),
        locked=REFUSED,
        decided=allowed(WORKFLOW),
        completed=allowed(WORKFLOW),
        archived=today(
            "allowed",
            "A Pass not promoted before the session was archived can still be "
            "promoted. Should archiving close promotion?",
        ),
    ),
    "gradings/outcome_services.py:bulk_promote_candidates": _each(
        lambda w: outcome_services.bulk_promote_candidates(
            outcomes=[_o(w)], actor=w.actor
        ),
        locked=REPORTED,
        decided=allowed(WORKFLOW),
        completed=allowed(WORKFLOW),
        archived=today(
            "allowed",
            "A Pass not promoted before the session was archived can still be "
            "promoted. Should archiving close promotion?",
        ),
    ),
    # Linking imported history to a student
    "gradings/legacy_services.py:link_legacy_record_to_student": _each(
        _link_record, _a_record, left=REFUSED, deleted=REFUSED
    ),
    "gradings/legacy_services.py:unlink_legacy_record_from_student": _each(
        lambda w: unlink_legacy_record_from_student(w.ready["record"], actor=w.actor),
        world=_linked_then_gone,
        left=today(
            "allowed",
            "Imported history can be taken off a student who has left, though "
            "linking history to them is refused. Refuse taking it off too?",
        ),
        deleted=not_applicable(
            "a student with imported history is never deleted, only Left"
        ),
    ),
    "gradings/legacy_person_services.py:link_person": _each(
        _link_person, _a_record, left=REFUSED, deleted=REFUSED
    ),
    # students/services.py
    "students/services.py:create_student": _each(
        lambda w: student_services.create_student(
            wksa_id=w.student.wksa_id,
            first_name="Noor",
            last_name="Haddad",
            date_of_birth=date(2015, 4, 2),
            current_rank=rank("WHITE"),
            actor=w.actor,
        ),
        left=REFUSED,
        deleted=REFUSED,
    ),
    "students/services.py:create_students": _each(
        lambda w: student_services.create_students(
            [
                student_services.NewStudent(
                    wksa_id=w.student.wksa_id,
                    first_name="Noor",
                    last_name="Haddad",
                    date_of_birth=date(2015, 4, 2),
                    current_rank=rank("WHITE"),
                ),
            ],
            actor=w.actor,
        ),
        left=REFUSED,
        deleted=REFUSED,
    ),
    "students/services.py:update_student stripes before KukGrade": _each(
        lambda w: student_services.update_student(
            w.student, stripes_before=2, actor=w.actor
        ),
        world=_graded_as_dbn,
        locked=allowed(STUDENTS),
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "students/services.py:update_student rank": _each(
        lambda w: student_services.update_student(
            w.student, current_rank=rank("BLUE"), actor=w.actor
        ),
        locked=REFUSED,
        # A Pass not yet promoted has not reached its result, in any state.
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "students/services.py:update_student date of birth": _each(
        lambda w: student_services.update_student(
            w.student, date_of_birth=date(1990, 6, 1), actor=w.actor
        ),
        locked=REFUSED,
        # A Pass not yet promoted has not reached its result, in any state.
        decided=REFUSED,
        completed=REFUSED,
        archived=REFUSED,
    ),
    "students/services.py:update_student": _each(
        lambda w: student_services.update_student(
            w.student, first_name="Samuel", actor=w.actor
        ),
        left=REFUSED,
        deleted=REFUSED,
    ),
    "students/services.py:update_student reinstating": _each(
        lambda w: student_services.update_student(
            w.student, status=Student.Status.ACTIVE, actor=w.actor
        ),
        left=allowed(STUDENTS),
        deleted=not_applicable("a deleted student has no record to reinstate"),
    ),
    "students/services.py:delete_student": {
        **_closed(lambda w: student_services.delete_student(w.student, w.actor)),
        **_each(
            lambda w: student_services.delete_student(w.student, w.actor),
            # Nothing recorded for them, so erased like any such student.
            left=allowed(ROLES),
            deleted=REFUSED,
        ),
    },
    "students/services.py:leave_long_inactive_students": _each(
        lambda w: student_services.leave_long_inactive_students(),
        _inactive_for_years,
        locked=untouched(STUDENTS),
        decided=untouched(STUDENTS),
        completed=untouched(STUDENTS),
        archived=untouched(STUDENTS),
        left=untouched(STUDENTS),
        deleted=not_applicable("a deleted student is not in the sweep"),
    ),
    # data_imports/services.py
    "data_imports/services.py:commit_student_import": _each(
        _import_student_again, left=untouched(STUDENTS), deleted=REFUSED
    ),
}

# --------------------------------------------------------------------------
# The checks
# --------------------------------------------------------------------------

# Every record a closed state keeps: the students', gradings' and audit
# log's models, read from the registry so a new one is watched too.
WATCHED_APPS = ("students", "gradings", "audit")


def _rows() -> dict[str, list[dict[str, Any]]]:
    return {
        model.__name__: list(cast(Any, model).objects.order_by("pk").values())
        for label in WATCHED_APPS
        for model in apps.get_app_config(label).get_models()
    }


CELLS = [
    pytest.param(key, state, id=f"{key.split(':', 1)[1]}-{state}")
    for key, cells in MATRIX.items()
    for state, cell in cells.items()
    if cell.expect.result != "not_applicable"
]


@pytest.mark.django_db
@pytest.mark.parametrize(("key", "state"), CELLS)
def test_a_closed_state_holds(key: str, state: str) -> None:
    call, expect, arrange, built_for = MATRIX[key][state]
    world = built_for(state)
    if arrange is not None:
        arrange(world)
    before = _rows()

    if expect.result == "refused":
        with pytest.raises((ValidationError, PermissionDenied)):
            call(world)
        assert _rows() == before
    elif expect.result == "reported":
        # A bulk action answers row by row: this row refused, nothing written.
        answer = call(world)
        assert _rows() == before
        assert _refusals(answer), answer
    elif expect.result == "untouched":
        # It ran, and left these records as they were; an event about the
        # run itself (an import's) may be written.
        call(world)
        after = _rows()
        assert {**after, "AuditEvent": []} == {**before, "AuditEvent": []}
    elif expect.result == "allowed":
        call(world)
        assert _rows() != before
    else:
        pytest.fail(f"no such result: {expect.result}")


RESULTS = {"refused", "reported", "untouched", "allowed", "not_applicable"}


def test_every_cell_names_a_known_state_and_result() -> None:
    for key, cells in MATRIX.items():
        assert set(cells) <= {*SESSION_STATES, *STUDENT_STATES}, key
        assert {cell.expect.result for cell in cells.values()} <= RESULTS, key


def test_every_service_names_each_closed_state() -> None:
    for key, cells in MATRIX.items():
        states = set(cells)
        families = [set(SESSION_STATES), set(STUDENT_STATES)]
        assert states and all(
            states >= family or not states & family for family in families
        ), key


def _refusals(answer: object) -> bool:
    done, refused = cast(tuple[list[object], dict[str, list[str]]], answer)
    return not done and bool(refused)


def _anchors(doc: Path) -> set[str]:
    return {
        re.sub(r"[^a-z0-9 -]", "", line.lstrip("#").strip().lower()).replace(" ", "-")
        for line in doc.read_text().splitlines()
        if line.startswith("#")
    }


def test_every_allowed_cell_names_a_rule_that_exists() -> None:
    cited = {
        expect.rule
        for cells in MATRIX.values()
        for _call, expect, _arrange, _world in cells.values()
        if expect.result in {"allowed", "untouched"} and not expect.question
    }
    for rule in cited:
        doc, anchor = rule.split("#")
        assert anchor in _anchors(BACKEND.parent / doc), rule


def _service(key: str) -> str:
    """`path:function`, without the variant a second set of cells names."""
    return key.split(" ", 1)[0]


def test_every_service_that_writes_is_in_the_matrix_or_outside_it() -> None:
    listed = {_service(key) for key in MATRIX} | set(OUTSIDE)
    writers = public_writers()

    assert sorted(writers - listed) == []
    assert sorted(listed - writers) == []
    assert not {_service(key) for key in MATRIX} & set(OUTSIDE)
