"""The demo club as it is built: one build for the whole module.

Building it through the real services takes about ten seconds, so it is built
once, inside a transaction rolled back when the module ends. Each test runs in
its own savepoint within it: every test starts from the same club, and nothing
leaks to other modules.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.db import transaction
from django.test import override_settings
from rest_framework.test import APIClient

from audit.models import AuditAction, AuditEvent
from data_imports.legacy_checks import CheckKind, legacy_checks
from data_imports.models import ImportBatch
from data_imports.services import SheetState, legacy_sheets, row_counts
from demo import seed
from demo.personas import DEMO_PASSWORD, PERSONAS
from demo.testing import persona_users, session_named, sign_in
from gradings.assessment_services import (
    assessment_marks_open,
    comment_can_be_edited,
    item_change_needs_reason,
    quiet_change_allowed,
)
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
from gradings.read_models import READINESS_PERCENT
from gradings.services import unsettled_registrations
from students.models import Student

Status = GradingSession.Status

demo_mode = override_settings(DEMO_MODE=True)


# One worker builds the club once for all of these, rather than each worker its own.
pytestmark = pytest.mark.xdist_group("demo_club")


@pytest.fixture(scope="module", autouse=True)
def one_worker(
    worker_id: str,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Fail if a second worker gets any of these tests: it would build its own club.

    Only the tests can show that grouping works: a worker is not told its groups.
    """
    if worker_id == "master":  # run without -n
        return
    # The folder above a worker's own is shared by the workers of this run alone.
    claim = tmp_path_factory.getbasetemp().parent / "demo_club"
    try:
        claim.touch(exist_ok=False)
    except FileExistsError:
        pytest.fail("the demo_club tests were split between workers", pytrace=False)


@pytest.fixture(scope="module", autouse=True)
def club(
    one_worker: None,
    django_db_setup: None,
    django_db_blocker: Any,
) -> Iterator[None]:
    with django_db_blocker.unblock():
        outer = transaction.atomic()
        outer.__enter__()
        try:
            with override_settings(DEMO_MODE=True):
                seed.build()
            yield
        finally:
            transaction.set_rollback(True)
            outer.__exit__(None, None, None)


@pytest.fixture(autouse=True)
def in_demo_mode() -> Iterator[None]:
    with override_settings(DEMO_MODE=True):
        yield


@pytest.mark.django_db
def test_the_club_is_built_with_a_grading_in_every_state() -> None:
    states = {s.title: s.status for s in GradingSession.objects.all()}
    assert states == {
        "Autumn Grading": Status.COMPLETED,
        "Winter Grading": Status.COMPLETED,
        "Spring Grading": Status.LOCKED,
        "Summer Grading": Status.OPEN,
        "Autumn Grading (planned)": Status.DRAFT,
        "Half-term Grading": Status.CANCELLED,
    }
    # Put away by the administrator: under "Archived gradings", ready to restore.
    archived = GradingSession.objects.filter(archived_at__isnull=False)
    assert [s.title for s in archived] == ["Half-term Grading"]


@pytest.mark.django_db
def test_there_are_students_who_are_not_yet_in_any_grading() -> None:
    free = Student.objects.filter(status=Student.Status.ACTIVE).exclude(
        pk__in=unsettled_registrations().values("student_id"),
    )
    assert free.count() >= 15
    assert Student.objects.filter(status=Student.Status.INACTIVE).count() == 2
    assert Student.objects.filter(status=Student.Status.LEFT).count() == 1


@pytest.mark.django_db
def test_the_open_grading_has_assessments_to_tick_and_a_withdrawal() -> None:
    session = session_named("Summer Grading")
    statuses = list(
        CandidateAssessment.objects.filter(candidate__session=session).values_list(
            "status",
            flat=True,
        ),
    )
    assert statuses.count(CandidateAssessment.Status.NOT_STARTED) >= 2
    assert statuses.count(CandidateAssessment.Status.IN_PROGRESS) == 6
    assert statuses.count(CandidateAssessment.Status.COMPLETED) == 2
    started = CandidateAssessment.objects.filter(
        candidate__session=session,
        status=CandidateAssessment.Status.IN_PROGRESS,
    )
    # Part way: items still waiting for a visitor on every one, comments on four.
    for assessment in started:
        assert assessment.items.filter(result="NOT_ASSESSED", required=True).exists()
    assert sum(a.items.filter(comments__isnull=False).exists() for a in started) == 4
    withdrawn = GradingCandidate.objects.filter(
        session=session,
        status=GradingCandidate.Status.WITHDRAWN,
    )
    assert withdrawn.count() == 1
    # A DBN is among those part way, testing for JKN, with a mark the Master
    # changed and said why.
    dbn = started.get(candidate__from_rank__code="DAHN_BO")
    assert dbn.candidate.testing_for_rank.code == "JKN"
    assert dbn.items.filter(
        changes__reason="Checked again against the syllabus: this was not met.",
        changes__changed_by__email="master@demo.example.com",
        changes__after_lock=False,
    ).exists()


@pytest.mark.django_db
def test_the_locked_grading_waits_for_the_masters_decision() -> None:
    outcomes = CandidateOutcome.objects.filter(
        candidate__session=session_named("Spring Grading"),
    )
    assert outcomes.filter(status=CandidateOutcome.Status.PROPOSED).count() == 6
    # Two candidates have no recommendation yet, so they have no record at all.
    assert outcomes.count() == 6
    assert not outcomes.filter(status=CandidateOutcome.Status.FINALISED).exists()
    proposed = set(
        OutcomeProposal.objects.filter(outcome__in=outcomes).values_list(
            "proposed_outcome",
            flat=True,
        ),
    )
    assert proposed == {"PASS", "FAIL", "CONDITIONAL"}


@pytest.mark.django_db
def test_the_master_sees_one_register_where_the_instructors_disagree() -> None:
    session = session_named("Spring Grading")
    dbn = GradingCandidate.objects.get(session=session, from_rank__code="DAHN_BO")
    client = sign_in("master@demo.example.com")

    outcome = client.get(f"/api/gradings/candidates/{dbn.pk}/").json()["outcome"]

    assert [entry["proposed_by_name"] for entry in outcome["proposals"]] == [
        "PKJN Mia Master",
        "SBN Ian Instructor",
    ]
    assert outcome["proposals_disagree"] is True
    others = OutcomeProposal.objects.filter(
        outcome__candidate__session=session
    ).exclude(outcome__candidate=dbn)
    assert set(others.values_list("proposed_by__email", flat=True)) == {
        "instructor@demo.example.com"
    }


@pytest.mark.django_db
def test_the_promotion_ledger_has_history_including_a_master_override() -> None:
    assert Promotion.objects.count() == 14
    overridden = CandidateOutcome.objects.filter(
        proposals__proposed_outcome="FAIL",
        final_outcome="PASS",
    )
    assert overridden.count() == 1
    assert CandidateOutcome.objects.filter(final_outcome="CONDITIONAL").exists()
    assert CandidateOutcome.objects.filter(final_outcome="FAIL").exists()
    # A student's rank moved on, by the promotion and not by hand.
    promoted = Promotion.objects.select_related("student").first()
    assert promoted is not None
    assert promoted.student.current_rank == promoted.to_rank


@pytest.mark.django_db
def test_the_planned_grading_includes_a_black_belt_candidate() -> None:
    codes = set(
        GradingCandidate.objects.filter(
            session=session_named("Autumn Grading (planned)"),
        ).values_list("testing_for_rank__code", flat=True),
    )
    assert "JKN" in codes


@pytest.mark.django_db
def test_some_imported_history_is_linked_and_some_waits_to_be() -> None:
    assert LegacyGradingRecord.objects.count() == 8
    assert LegacyGradingRecord.objects.filter(student__isnull=False).count() == 5
    # Its workbook's key, so a record's page shows what its outcome means.
    [batch] = {record.source_batch for record in LegacyGradingRecord.objects.all()}
    assert batch.configuration.information[1] == ["Pass", "Ready for the next belt."]


@pytest.mark.django_db
def test_a_past_gradings_import_waits_with_one_of_each_thing_to_check() -> None:
    batch = ImportBatch.objects.get(
        status=ImportBatch.Status.UPLOADED,
        kind=ImportBatch.Kind.LEGACY_GRADINGS,
    )

    states = {sheet.name: sheet.state for sheet in legacy_sheets(batch)}
    assert states == {"11-2022": SheetState.CHANGED, "03-2024": SheetState.NEW}
    kinds = {check.kind for check in legacy_checks(batch)}
    assert kinds == {
        CheckKind.RANK,
        CheckKind.OUTCOME,
        CheckKind.WRITTEN_TWICE,
        CheckKind.NO_OUTCOME,
        CheckKind.NO_RANK,
    }


@pytest.mark.django_db
def test_a_student_list_waits_with_rows_ready_skipped_and_to_fix() -> None:
    batch = ImportBatch.objects.get(
        status=ImportBatch.Status.UPLOADED,
        kind=ImportBatch.Kind.STUDENT_ROSTER,
    )

    assert batch.configuration.extra_columns == ["Parent phone"]
    assert row_counts(batch.rows.all()) == {
        "total": 5,
        "ready": 2,
        "review_required": 2,
        "skip_existing": 1,
        "excluded": 0,
        "sheet_left_out": 0,
    }


@pytest.mark.django_db
def test_the_audit_log_is_real_and_dated_to_the_gradings() -> None:
    assert AuditEvent.objects.filter(action=AuditAction.ITEM_RESULT_RECORDED).exists()
    assert AuditEvent.objects.filter(action=AuditAction.OUTCOME_FINALISED).exists()
    assert AuditEvent.objects.filter(
        action=AuditAction.USER_AUTHORITY_CHANGED,
    ).exists()
    oldest = AuditEvent.objects.order_by("occurred_at").first()
    assert oldest is not None
    assert (datetime.now(UTC) - oldest.occurred_at).days >= 300
    autumn = session_named("Autumn Grading")
    finalised = AuditEvent.objects.filter(
        action=AuditAction.OUTCOME_FINALISED,
    ).order_by("occurred_at")
    first = finalised.first()
    assert first is not None
    assert first.occurred_at.astimezone(ZoneInfo("UTC")).date() <= autumn.grading_date


@pytest.mark.django_db
def test_a_dbn_shows_two_stripes_and_their_readiness() -> None:
    client = sign_in("instructor@demo.example.com")
    dbn = GradingCandidate.objects.get(
        session=session_named("Autumn Grading"),
        from_rank__code="DAHN_BO",
    ).student
    assert client.get(f"/api/students/{dbn.pk}/").json()["stripes"] == 2
    items = client.get(f"/api/students/{dbn.pk}/grading-history/").json()["items"]
    # Newest first: past 75% at Winter, short of it at Autumn.
    autumn, winter = session_named("Autumn Grading"), session_named("Winter Grading")
    readiness = [
        (item["session_id"], item["short_of_readiness"])
        for item in items
        if item["syllabus_met_percent"] is not None
    ]
    assert readiness == [(winter.pk, False), (autumn.pk, True)]


@pytest.mark.django_db
def test_the_masters_pass_for_a_dbn_is_a_stripe_and_no_promotion() -> None:
    candidate = GradingCandidate.objects.get(
        session=session_named("Spring Grading"),
        from_rank__code="DAHN_BO",
    )
    outcome = candidate.outcome
    assert outcome.status == CandidateOutcome.Status.PROPOSED
    assert outcome.proposals.filter(
        proposed_by__email="instructor@demo.example.com",
        proposed_outcome=CandidateOutcome.Outcome.PASS,
    ).exists()
    client = sign_in("master@demo.example.com")
    student = f"/api/students/{candidate.student_id}/"
    assert client.get(student).json()["stripes"] == 0

    response = client.patch(
        f"/api/gradings/outcomes/{outcome.pk}/finalise/",
        {"final_outcome": "PASS", "decision_notes": "Agreed."},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert client.get(student).json()["stripes"] == 1
    row = client.get(f"/api/gradings/candidates/{candidate.pk}/").json()
    assert row["next_action"] == "VIEW_DECISION"
    assert not Promotion.objects.filter(grading_candidate=candidate).exists()
    candidate.student.refresh_from_db()
    assert candidate.student.current_rank.code == "DAHN_BO"


@pytest.mark.django_db
def test_dbns_show_readiness_below_75_and_no_grading_yet() -> None:
    client = sign_in("instructor@demo.example.com")
    rows = client.get("/api/students/", {"page_size": 200}).json()["results"]
    dbns = {row["first_name"]: row for row in rows if row["stripes_label"] is not None}
    # Failed at Winter well short of 75%: no stripe, and the warning shows.
    short = dbns["Lucia"]
    assert (short["stripes"], short["short_of_readiness"]) == (0, True)
    assert short["readiness_percent"] < READINESS_PERCENT
    # Two stripes from before KukGrade, and no grading here yet.
    assert dbns["Ines"]["stripes_label"] == "2 stripes"
    assert dbns["Ines"]["readiness_percent"] is None


@pytest.mark.django_db
def test_marks_changed_with_reasons_before_and_after_the_lock() -> None:
    spring = session_named("Spring Grading")
    changes = AssessmentItemResultChange.objects.filter(
        item__assessment__candidate__session=spring,
        sequence__gt=1,
    )
    before = changes.get(after_lock=False)
    after = changes.get(after_lock=True)
    assert before.reason
    assert after.reason
    assert after.changed_by.email == "master@demo.example.com"
    # Each item reads as last marked when its latest change was made.
    assert before.changed_at < after.changed_at
    for change in (before, after):
        assert change.item.assessed_at == change.changed_at
    # Still open to the Master: that candidate has no final decision yet.
    outcome = after.item.assessment.candidate.outcome
    assert outcome.status == CandidateOutcome.Status.PROPOSED


@pytest.mark.django_db
def test_nothing_is_dated_after_the_grading_it_belongs_to() -> None:
    zone = ZoneInfo(settings.TIME_ZONE)
    for title in ("Autumn Grading", "Winter Grading", "Spring Grading"):
        session = session_named(title)
        on = {"item__assessment__candidate__session": session}
        stamps = [
            *AssessmentItemComment.objects.filter(**on).values_list(
                "created_at",
                flat=True,
            ),
            *AssessmentItemResultChange.objects.filter(**on).values_list(
                "changed_at",
                flat=True,
            ),
        ]
        assert stamps
        days = {stamp.astimezone(zone).date() for stamp in stamps}
        assert days == {session.grading_date}
    # Students were added before the first grading shown, not at the reset.
    first = session_named("Autumn Grading").grading_date
    assert all(
        student.created_at.astimezone(zone).date() < first
        for student in Student.objects.all()
    )


@pytest.mark.django_db
def test_the_instructor_can_fix_their_slip_and_reword_while_marking() -> None:
    """docs/demo.md: on an open grading's part-way assessment the Instructor
    fixes their own mark without a reason and rewords their own comment; the
    Master's change to the same mark asks why, and the Master cannot reword."""
    users = persona_users()
    master = users["master@demo.example.com"]
    instructor = users["instructor@demo.example.com"]
    comment = AssessmentItemComment.objects.filter(
        item__assessment__candidate__session=session_named("Summer Grading"),
        item__assessment__status=CandidateAssessment.Status.IN_PROGRESS,
        author=instructor,
    ).first()
    assert comment is not None
    item = comment.item
    changes = list(AssessmentItemResultChange.objects.filter(item=item))

    assert quiet_change_allowed(item, instructor, changes)
    assert assessment_marks_open(item.assessment, master)
    assert item_change_needs_reason(item, master, changes)
    assert comment_can_be_edited(comment, instructor)
    assert not comment_can_be_edited(comment, master)


@pytest.mark.django_db
def test_only_the_master_may_decide_and_nobody_is_a_superuser() -> None:
    users = persona_users()
    master = users["master@demo.example.com"]
    instructor = users["instructor@demo.example.com"]
    administrator = users["administrator@demo.example.com"]
    assert master.has_perm("gradings.can_make_final_grading_decision")
    assert master.has_perm("gradings.can_promote_student")
    assert not instructor.has_perm("gradings.can_make_final_grading_decision")
    assert not administrator.has_perm("gradings.can_make_final_grading_decision")
    assert not any(user.is_superuser for user in users.values())
    assert not any(user.must_change_password for user in users.values())


# Safety


@pytest.mark.django_db
def test_grading_work_stays_open_to_the_instructor() -> None:
    client = sign_in("instructor@demo.example.com")
    assessment = CandidateAssessment.objects.filter(
        candidate__session=session_named("Summer Grading"),
        status=CandidateAssessment.Status.IN_PROGRESS,
    ).first()
    assert assessment is not None
    item: CandidateAssessmentItem | None = assessment.items.filter(
        result="NOT_ASSESSED",
        required=True,
    ).first()
    assert item is not None

    response = client.patch(
        f"/api/gradings/assessment-items/{item.pk}/",
        {"result": "MET"},
        format="json",
    )
    commented = client.post(
        f"/api/gradings/assessment-items/{item.pk}/comments/",
        {"body": "Looked sharp."},
        format="json",
    )

    assert response.status_code == 200, response.content
    assert commented.status_code == 201, commented.content


@pytest.mark.django_db
def test_many_people_can_be_signed_in_to_one_account_at_once() -> None:
    visitors = [sign_in("instructor@demo.example.com") for _ in range(12)]

    assert all(v.get("/api/auth/me/").status_code == 200 for v in visitors)
    visitors[0].post("/api/auth/logout/")
    assert visitors[0].get("/api/auth/me/").status_code in (401, 403)
    assert all(v.get("/api/auth/me/").status_code == 200 for v in visitors[1:])


@pytest.mark.django_db
def test_each_demo_account_signs_in_with_the_published_password() -> None:
    for persona in PERSONAS:
        me = sign_in(persona.email).get("/api/auth/me/").json()
        assert me["email"] == persona.email


# What the sign-in screen is told


@pytest.mark.django_db
def test_the_site_settings_publish_the_demo_accounts_and_next_reset() -> None:
    served = APIClient().get("/api/site/").json()["demo"]

    assert served["password"] == DEMO_PASSWORD
    assert [a["key"] for a in served["accounts"]] == [p.key for p in PERSONAS]
    assert datetime.fromisoformat(served["next_reset_at"]) > datetime.now(UTC)


@pytest.mark.django_db
def test_every_students_age_is_the_roster_age() -> None:
    today = datetime.now(ZoneInfo(settings.TIME_ZONE)).date()
    ages = {
        (first, last): age
        for first, last, age, _ in [*seed.ROSTER, *seed.INACTIVE, *seed.LEFT]
    }
    for student in Student.objects.all():
        born = student.date_of_birth
        age = (
            today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        )
        assert age == ages[(student.first_name, student.last_name)]
