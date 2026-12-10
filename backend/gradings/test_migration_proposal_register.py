"""The migration that made the proposal register (gradings.0010), run on
outcomes saved before it: each outcome's one proposal becomes its first entry,
a final decision's included."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import StateApps
from django.utils import timezone


def _with_other_apps_as_now(
    executor: MigrationExecutor, gradings: str
) -> list[tuple[str, str]]:
    """Every other app at its latest migration, gradings at `gradings`: the
    state the old outcomes were saved in."""
    others = [key for key in executor.loader.graph.leaf_nodes() if key[0] != "gradings"]
    return [*others, ("gradings", gradings)]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_each_proposal_becomes_its_first_entry() -> None:
    executor = MigrationExecutor(connection)
    before = _with_other_apps_as_now(executor, "0009_final_records_kept")
    after = _with_other_apps_as_now(executor, "0010_outcome_proposal_register")
    executor.migrate(before)
    old = executor.loader.project_state(before).apps
    rank_model = old.get_model("ranks", "Rank")
    user_model = old.get_model("accounts", "User")
    ksn = rank_model.objects.get(code="KSN")
    instructor = user_model.objects.create(
        email="migrate-ksn@example.com", role="instructor", rank=ksn
    )
    administrator = user_model.objects.create(
        email="migrate-admin@example.com", role="administrator"
    )
    proposed_at = timezone.now() - timedelta(days=2)
    proposed = _outcome(old, "123-4-801", instructor, "KSN", proposed_at)
    proposed.proposal_notes = "Ready."
    proposed.save()
    decided = _outcome(old, "123-4-802", administrator, "administrator", proposed_at)
    old.get_model("gradings", "CandidateOutcome").objects.filter(pk=decided.pk).update(
        status="FINALISED",
        final_outcome="FAIL",
        decided_by=administrator,
        decided_by_title="administrator",
        decided_at=timezone.now(),
    )

    executor = MigrationExecutor(connection)
    executor.migrate(after)
    new = executor.loader.project_state(after).apps
    entries = {
        entry.outcome_id: entry
        for entry in new.get_model("gradings", "OutcomeProposal").objects.all()
    }

    assert set(entries) == {proposed.pk, decided.pk}
    first = entries[proposed.pk]
    assert (first.rank.code, first.proposed_by_id, first.proposed_by_title) == (
        "KSN",
        instructor.pk,
        "KSN",
    )
    assert (first.proposed_outcome, first.proposal_notes) == ("PASS", "Ready.")
    assert first.proposed_at == first.created_at == proposed_at
    second = entries[decided.pk]
    assert second.rank is None
    assert second.proposed_by_title == "administrator"
    final = new.get_model("gradings", "CandidateOutcome").objects.get(pk=decided.pk)
    assert (final.status, final.final_outcome) == ("FINALISED", "FAIL")


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_going_back_keeps_each_outcomes_lead_proposal() -> None:
    """Rolling the register back (gradings to 0009) puts each outcome's most
    senior proposal back in its one proposal, a final decision's included."""
    executor = MigrationExecutor(connection)
    before = _with_other_apps_as_now(executor, "0009_final_records_kept")
    after = _with_other_apps_as_now(executor, "0010_outcome_proposal_register")
    try:
        executor.migrate(before)
        old = executor.loader.project_state(before).apps
        rank_model = old.get_model("ranks", "Rank")
        user_model = old.get_model("accounts", "User")
        ksn = user_model.objects.create(
            email="back-ksn@example.com",
            role="instructor",
            rank=rank_model.objects.get(code="KSN"),
        )
        sbn = user_model.objects.create(
            email="back-sbn@example.com",
            role="instructor",
            rank=rank_model.objects.get(code="SBN"),
        )
        proposed_at = timezone.now() - timedelta(days=2)
        open_one = _outcome(old, "123-4-811", ksn, "KSN", proposed_at)
        decided = _outcome(old, "123-4-812", ksn, "KSN", proposed_at)
        old.get_model("gradings", "CandidateOutcome").objects.filter(
            pk=decided.pk
        ).update(
            status="FINALISED",
            final_outcome="PASS",
            decided_by=sbn,
            decided_by_title="SBN",
            decided_at=timezone.now(),
        )

        executor = MigrationExecutor(connection)
        executor.migrate(after)
        new = executor.loader.project_state(after).apps
        new.get_model("gradings", "OutcomeProposal").objects.create(
            outcome_id=open_one.pk,
            proposed_by=new.get_model("accounts", "User").objects.get(pk=sbn.pk),
            rank=new.get_model("ranks", "Rank").objects.get(code="SBN"),
            proposed_by_title="SBN",
            proposed_outcome="FAIL",
            proposal_notes="Stances.",
            proposed_at=timezone.now() - timedelta(days=1),
        )

        executor = MigrationExecutor(connection)
        executor.migrate(before)
        outcomes = executor.loader.project_state(before).apps.get_model(
            "gradings", "CandidateOutcome"
        )
        lead = outcomes.objects.get(pk=open_one.pk)
        assert (lead.proposed_by_id, lead.proposed_by_title) == (sbn.pk, "SBN")
        assert (lead.proposed_outcome, lead.proposal_notes) == ("FAIL", "Stances.")
        kept = outcomes.objects.get(pk=decided.pk)
        assert (kept.status, kept.proposed_outcome, kept.proposed_by_id) == (
            "FINALISED",
            "PASS",
            ksn.pk,
        )
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(after)


def _outcome(
    apps: StateApps, wksa_id: str, proposer: Any, title: str, proposed_at: datetime
) -> Any:

    rank_model = apps.get_model("ranks", "Rank")
    white = rank_model.objects.get(code="WHITE")
    yellow = rank_model.objects.get(code="YELLOW_STRIPE")
    student = apps.get_model("students", "Student").objects.create(
        wksa_id=wksa_id,
        first_name="Made",
        last_name="Up",
        date_of_birth=date(2010, 1, 1),
        current_rank=white,
    )
    session = apps.get_model("gradings", "GradingSession").objects.create(
        title=f"Migration {wksa_id}",
        grading_date=date(2026, 12, 1),
        status="LOCKED",
        created_by=proposer,
    )
    candidate = apps.get_model("gradings", "GradingCandidate").objects.create(
        session=session,
        student=student,
        from_rank=white,
        testing_for_rank=yellow,
        age_band="AGE_13_TO_17",
        status="COMPLETED",
    )
    assessment = apps.get_model("gradings", "CandidateAssessment").objects.create(
        candidate=candidate,
        status="COMPLETED",
        generated_by=proposer,
        started_at=proposed_at,
        completed_at=proposed_at,
    )
    return apps.get_model("gradings", "CandidateOutcome").objects.create(
        candidate=candidate,
        assessment=assessment,
        status="PROPOSED",
        proposed_outcome="PASS",
        proposed_by=proposer,
        proposed_by_title=title,
        proposed_at=proposed_at,
    )
