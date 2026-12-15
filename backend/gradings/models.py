from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any, Protocol

import pgtrigger
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from kukgrade.kept import (
    NO_DELETE,
    NO_INSERT,
    NO_UPDATE,
    WINDOW,
    KeptModel,
    KeptQuerySet,
    kept_triggers,
)
from kukgrade.modelchecks import changed_since_saved, clean_without_database_checks
from ranks.models import Rank
from syllabus.age import resolve_age_band
from syllabus.models import (
    AgeBand,
    SyllabusItem,
    format_numbered_range,
    numbered_range_errors,
)

if TYPE_CHECKING:
    from accounts.models import User


class _KeptOnceDecided(pgtrigger.Trigger):
    """Refuse, in the database, changing, removing or adding to what a final
    decision rests on once it is recorded: the registration, its assessment,
    every mark and its log. The services stop it first (`marks_open`, the
    roster's rules); this is the same line for `psql`, raw SQL or a later
    migration.

    A trigger's WHEN cannot hold a query, so the function asks. `to_candidate`
    is the path of foreign keys from the row to its candidate (none for the
    candidate itself). On a change, `always` names columns never changed at
    all, and `links` references to live records (the syllabus a copy came
    from), which may only be cleared, as the database does when that record
    goes.
    """

    def __init__(
        self,
        *,
        name: str,
        operation: pgtrigger.Operation,
        to_candidate: tuple[str, ...],
        always: tuple[str, ...] = (),
        links: tuple[str, ...] = (),
    ) -> None:
        self.to_candidate = to_candidate
        self.always = always
        self.links = links
        super().__init__(
            name=name,
            when=pgtrigger.Before,
            operation=operation,
            # Saving with nothing changed (only updated_at) is no change.
            condition=(
                pgtrigger.AnyChange(exclude=["updated_at"])
                if operation == pgtrigger.Update
                else None
            ),
        )

    def get_func(self, model: models.Model) -> str:
        row = "NEW" if self.operation == pgtrigger.Insert else "OLD"
        meta = model._meta
        candidate = f'{row}."{meta.pk.column}"'
        for step, name in enumerate(self.to_candidate):
            field = meta.get_field(name)
            column = getattr(field, "column", name)
            candidate = (
                f'{row}."{column}"'
                if step == 0
                else f'(SELECT "{column}" FROM "{meta.db_table}" '
                f'WHERE "{meta.pk.column}" = {candidate})'
            )
            meta = field.related_model._meta  # type: ignore[union-attr]
        outcome = apps.get_model("gradings", "CandidateOutcome")._meta
        refused = (
            f'EXISTS (SELECT 1 FROM "{outcome.db_table}" '
            f'WHERE "candidate_id" = {candidate} '
            f"AND \"status\" = '{CandidateOutcomeStatus.FINALISED}')"
        )
        if self.operation == pgtrigger.Update:
            refused = self._refused_change(model, decided=refused)
        kept = "OLD" if self.operation == pgtrigger.Delete else "NEW"
        return (
            f"IF {refused} THEN RAISE EXCEPTION 'kukgrade: % rows are kept as the "
            f"grading recorded them', TG_TABLE_NAME; END IF; RETURN {kept};"
        )

    def _refused_change(self, model: models.Model, *, decided: str) -> str:
        def column(name: str) -> str:
            return str(getattr(model._meta.get_field(name), "column", name))

        def changed(columns: list[str]) -> str:
            old = ", ".join(f'OLD."{c}"' for c in columns)
            new = ", ".join(f'NEW."{c}"' for c in columns)
            return f"(ROW({old}) IS DISTINCT FROM ROW({new}))"

        links = [column(name) for name in self.links]
        rest = [
            field.column
            for field in model._meta.concrete_fields
            if field.column not in {"updated_at", *links}
        ]
        parts = [changed([column(name) for name in self.always])] if self.always else []
        parts += [
            f'(NEW."{c}" IS NOT NULL AND NEW."{c}" IS DISTINCT FROM OLD."{c}")'
            for c in links
        ]
        parts.append(f"({changed(rest)} AND {decided})")
        return " OR ".join(parts)


class _OnlyWhileMarking(pgtrigger.Trigger):
    """Refuse, in the database, a change allowed only while the candidate is
    being marked: the session open and the row's assessment in progress
    (a quiet mark change, a comment edited by its author). `also_refuse` is
    more SQL that refuses it too, with `{table}` for the row's own table. The
    services stop it first; who may make it, the database leaves to them."""

    def __init__(
        self,
        *,
        operation: pgtrigger.Operation,
        condition: pgtrigger.Condition,
        also_refuse: str = "",
    ) -> None:
        self.also_refuse = also_refuse
        super().__init__(
            name=WINDOW,
            when=pgtrigger.Before,
            operation=operation,
            condition=condition,
        )

    def get_func(self, model: models.Model) -> str:
        item = CandidateAssessmentItem._meta.db_table
        assessment = CandidateAssessment._meta.db_table
        candidate = GradingCandidate._meta.db_table
        session = GradingSession._meta.db_table
        marking = (
            f'EXISTS (SELECT 1 FROM "{item}" i '
            f'JOIN "{assessment}" a ON a."id" = i."assessment_id" '
            f'JOIN "{candidate}" c ON c."id" = a."candidate_id" '
            f'JOIN "{session}" s ON s."id" = c."session_id" '
            f'WHERE i."id" = NEW."item_id" '
            f"AND a.\"status\" = '{CandidateAssessment.Status.IN_PROGRESS}' "
            f"AND s.\"status\" = '{GradingSession.Status.OPEN}')"
        )
        refused = f"NOT {marking}"
        if self.also_refuse:
            refused += " OR " + self.also_refuse.format(table=model._meta.db_table)
        return (
            f"IF {refused} THEN RAISE EXCEPTION 'kukgrade: % rows are kept, and "
            "change only while the candidate is being marked', TG_TABLE_NAME; "
            "END IF; RETURN NEW;"
        )


def kept_once_decided(
    *,
    to_candidate: tuple[str, ...],
    always: tuple[str, ...] = (),
    links: tuple[str, ...] = (),
    added_to: bool = False,
) -> list[pgtrigger.Trigger]:
    """A decided candidate's rows, refused a change or a delete; `added_to`
    also refuses a new row under them (a mark, a comment, a mark change).
    The kept names, so `kukgrade.kept.bypassing` passes them as the rest."""
    triggers: list[pgtrigger.Trigger] = [
        _KeptOnceDecided(
            name=NO_UPDATE,
            operation=pgtrigger.Update,
            to_candidate=to_candidate,
            always=always,
            links=links,
        ),
        _KeptOnceDecided(
            name=NO_DELETE,
            operation=pgtrigger.Delete,
            to_candidate=to_candidate,
        ),
    ]
    if added_to:
        triggers.append(no_additions_once_decided(to_candidate=to_candidate))
    return triggers


def no_additions_once_decided(*, to_candidate: tuple[str, ...]) -> pgtrigger.Trigger:
    """Refuse a new row under a decided candidate."""
    return _KeptOnceDecided(
        name=NO_INSERT,
        operation=pgtrigger.Insert,
        to_candidate=to_candidate,
    )


class GradingSessionQuerySet(models.QuerySet["GradingSession"]):
    def delete(self) -> tuple[int, dict[str, int]]:
        # QuerySet.delete() does not call Model.delete(), so the rule has to
        # be applied here too or a bulk delete walks straight past it.
        from gradings.services import validate_session_can_be_deleted

        for session in self:
            validate_session_can_be_deleted(session)
        return super().delete()


class GradingSessionStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    OPEN = "OPEN", "Open"
    LOCKED = "LOCKED", "Locked"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


# Draft or open: candidates can still be added, changed, removed and have
# their forms prepared. The one statement, for a session and for a query.
ROSTER_OPEN_STATUSES = frozenset(
    {GradingSessionStatus.DRAFT, GradingSessionStatus.OPEN}
)
ROSTER_OPEN = models.Q(status__in=ROSTER_OPEN_STATUSES)


class GradingSession(models.Model):
    if TYPE_CHECKING:
        created_by_id: int
        candidates: GradingCandidateManager

    Status = GradingSessionStatus

    title = models.CharField(max_length=200)
    grading_date = models.DateField()
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    location = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    # Required only when cancelling a LOCKED session. Cancelling a draft is
    # routine; abandoning a grading people have already been assessed in is
    # exceptional and has to say why.
    cancellation_reason = models.TextField(blank=True)
    archived_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When a finished session was put away: hidden from lists, nothing erased."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_grading_sessions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = GradingSessionQuerySet.as_manager()

    class Meta:
        ordering = ["-grading_date", "created_at"]
        permissions = [
            (
                "can_override_locked_session",
                "Can withdraw a candidate from, or cancel, a locked session",
            ),
            (
                "delete_any_gradingsession",
                "Can delete a grading session in any status",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "grading_date"],
                name="grad_session_status_date_idx",
            ),
            models.Index(fields=["grading_date"], name="grad_session_date_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(title=""),
                name="grading_session_title_not_blank",
            ),
            models.CheckConstraint(
                condition=Q(status__in=GradingSessionStatus.values),
                name="grading_session_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(archived_at__isnull=True)
                | Q(
                    status__in=[
                        GradingSessionStatus.COMPLETED,
                        GradingSessionStatus.CANCELLED,
                    ],
                ),
                name="grading_session_archived_only_when_finished",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.grading_date:%Y-%m-%d})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(
        self,
        *args: Any,
        actor: User | None = None,
        **kwargs: Any,
    ) -> tuple[int, dict[str, int]]:
        from gradings.services import validate_session_can_be_deleted

        validate_session_can_be_deleted(self, actor=actor)
        return super().delete(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        self.title = (self.title or "").strip()
        self.location = (self.location or "").strip()
        self.notes = (self.notes or "").strip()

        if not self.title:
            raise ValidationError({"title": ["Title is required."]})
        # What a session may become, and when its date may change, is workflow:
        # create_grading_session, update_grading_session and
        # transition_grading_session enforce it, under the session's lock.

    @property
    def is_locked(self) -> bool:
        return self.status == self.Status.LOCKED

    @property
    def roster_open(self) -> bool:
        """Draft or open: candidates can still be added, changed, removed and
        have their forms prepared."""
        return self.status in ROSTER_OPEN_STATUSES

    @property
    def marking_open(self) -> bool:
        """Open: candidates are being graded, so assessments are started,
        marked and completed now."""
        return self.status == self.Status.OPEN

    @property
    def marking_begun(self) -> bool:
        """Past draft: the session has been opened (or cancelled), so how many
        assessments are complete is worth showing."""
        return self.status != self.Status.DRAFT

    @property
    def results_open(self) -> bool:
        """Locked or completed: its final decisions and promotions can be
        looked at."""
        return self.status in {self.Status.LOCKED, self.Status.COMPLETED}


class GradingCandidateStatus(models.TextChoices):
    REGISTERED = "REGISTERED", "Registered"
    WITHDRAWN = "WITHDRAWN", "Withdrawn"
    COMPLETED = "COMPLETED", "Completed"


# A candidate taken out of the grading: the one statement of it, for a query
# (`GradingCandidateQuerySet.withdrawn`, `not_withdrawn`) and for a row
# (`GradingCandidate.is_withdrawn`).
CANDIDATE_WITHDRAWN = Q(status=GradingCandidateStatus.WITHDRAWN)


class GradingCandidateQuerySet(models.QuerySet["GradingCandidate"]):
    def withdrawn(self) -> GradingCandidateQuerySet:
        return self.filter(CANDIDATE_WITHDRAWN)

    def not_withdrawn(self) -> GradingCandidateQuerySet:
        return self.exclude(CANDIDATE_WITHDRAWN)

    def at_progress(self, progress: str) -> GradingCandidateQuerySet:
        """The candidates where `progress` says (`CandidateProgress`): those
        withdrawn, or those still being graded whose assessment stands there,
        a candidate with no assessment yet counting as not started."""
        if progress == CandidateProgress.WITHDRAWN:
            return self.withdrawn()
        graded = self.not_withdrawn()
        if progress == CandidateProgress.NOT_STARTED:
            return graded.filter(
                Q(assessment__isnull=True)
                | Q(assessment__status=CandidateAssessmentStatus.NOT_STARTED)
            )
        return graded.filter(assessment__status=progress)

    def delete(self) -> tuple[int, dict[str, int]]:
        from gradings.services import validate_candidate_can_be_deleted

        for candidate in self:
            validate_candidate_can_be_deleted(candidate)
        return super().delete()


# The manager carries the queryset's own methods, on GradingCandidate.objects
# and on a session's `candidates` alike.
GradingCandidateManager = models.Manager.from_queryset(GradingCandidateQuerySet)


def candidate_order(path: str = "") -> list[str]:
    """How a grading's candidates are listed: the one statement of it.

    Grading by grading (two on one date stay apart), then as they line up on
    the mat - the lowest rank held at the front, seniors at the back - then by
    name. `path` reaches the candidate from another model ("candidate__").
    """
    return [
        f"{path}{field}"
        for field in (
            "session__grading_date",
            "session_id",
            "from_rank__order",
            "student__last_name",
            "student__first_name",
            "id",
        )
    ]


CANDIDATE_STUDENT_FIXED_MESSAGE = (
    "A registration's student cannot be changed. Remove the candidate and "
    "register the right student instead."
)
OTHER_WITHDRAWAL_NOTE_MESSAGE = "Say what the other reason is."
# Said by both a model's clean() and the service that checks the same rule
# first, so the two refusals cannot drift apart.
CONDITIONS_REQUIRED_MESSAGE = (
    "Conditional requirements are required for conditional outcomes."
)
CONDITIONS_BLANK_MESSAGE = (
    "Conditional requirements must be blank for pass or fail outcomes."
)
PROMOTION_SAME_RANK_MESSAGE = "Promotion target rank must differ from source rank."
STRIPE_NOT_PROMOTED_MESSAGE = (
    "A pass at DBN is a stripe, not a promotion. Promotion to JKN follows the "
    "national testing."
)
VOID_REASON_MESSAGE = "A reason is required to void a record."
MARK_CHANGE_REASON_MESSAGE = "Say why the mark is changing."


class WithdrawalReason(models.TextChoices):
    INJURY = "INJURY", "Injured during grading"
    WITHDREW = "WITHDREW", "Withdrew voluntarily"
    ABSENT = "ABSENT", "Did not attend"
    # Anything else, said in the note - an Other with no note records
    # nothing, so the model refuses it.
    OTHER = "OTHER", "Other"


class GradingCandidate(models.Model):
    if TYPE_CHECKING:
        session_id: int
        student_id: int
        from_rank_id: int
        testing_for_rank_id: int
        withdrawn_by_id: int | None
        assessment: CandidateAssessment
        outcome: CandidateOutcome
        promotion: Promotion

    Status = GradingCandidateStatus

    WithdrawalReason = WithdrawalReason

    session = models.ForeignKey(
        GradingSession,
        on_delete=models.CASCADE,
        related_name="candidates",
    )
    student = models.ForeignKey(
        "students.Student",
        on_delete=models.PROTECT,
        related_name="grading_candidates",
    )
    # The rank the student held when registered. Snapshotted rather than read
    # from Student.current_rank, which moves on after promotion - without it
    # a sealed record would show the student's later rank as where they
    # started. Set on first save from the student's current rank.
    from_rank = models.ForeignKey(
        "ranks.Rank",
        on_delete=models.PROTECT,
        related_name="grading_candidates_from_rank",
        editable=False,
    )
    testing_for_rank = models.ForeignKey(
        "ranks.Rank",
        on_delete=models.PROTECT,
        related_name="grading_candidates_testing_for_rank",
    )
    age_band = models.CharField(max_length=32, choices=AgeBand.choices)
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.REGISTERED,
    )
    notes = models.TextField(blank=True)
    # Every withdrawal records why, who and when - before the session locks
    # (attendance) as well as after it (withdraw_locked_candidate).
    withdrawal_reason = models.CharField(
        max_length=32,
        choices=WithdrawalReason,
        blank=True,
    )
    withdrawal_note = models.TextField(blank=True)
    withdrawn_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="withdrawn_grading_candidates",
        null=True,
        blank=True,
    )
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = GradingCandidateManager()

    class Meta:
        ordering = candidate_order()
        triggers = kept_once_decided(to_candidate=())
        indexes = [
            models.Index(
                fields=["session", "status"],
                name="grad_cand_session_status_idx",
            ),
            models.Index(
                fields=["testing_for_rank", "age_band"],
                name="grad_cand_rank_age_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "student"],
                name="unique_grading_candidate_session_student",
            ),
            models.CheckConstraint(
                condition=Q(age_band__in=AgeBand.values),
                name="grading_candidate_age_band_valid",
            ),
            models.CheckConstraint(
                condition=Q(status__in=GradingCandidateStatus.values),
                name="grading_candidate_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(withdrawal_reason__in=WithdrawalReason.values)
                | Q(withdrawal_reason=""),
                name="grading_candidate_withdrawal_reason_valid",
            ),
            models.CheckConstraint(
                condition=~Q(
                    withdrawal_reason=WithdrawalReason.OTHER,
                    withdrawal_note="",
                ),
                name="grading_candidate_other_withdrawal_has_note",
            ),
            # Attribution travels together, and only ever on a withdrawal; a
            # withdrawal always has it (2026-09-26). Added NOT VALID
            # (gradings/0012): rows withdrawn before that decision are left as
            # they are, and every new write is checked.
            models.CheckConstraint(
                condition=(
                    Q(
                        withdrawal_reason="",
                        withdrawn_by__isnull=True,
                        withdrawn_at__isnull=True,
                    )
                    & ~CANDIDATE_WITHDRAWN
                    | CANDIDATE_WITHDRAWN
                    & Q(withdrawn_by__isnull=False, withdrawn_at__isnull=False)
                    & ~Q(withdrawal_reason="")
                ),
                name="grading_candidate_withdrawal_attribution_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student} for {self.testing_for_rank} at {self.session}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self._state.adding and not self.from_rank_id and self.student_id:
            self.from_rank_id = self.student.current_rank_id
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, int]]:
        from gradings.services import validate_candidate_can_be_deleted

        validate_candidate_can_be_deleted(self)
        return super().delete(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        self.notes = (self.notes or "").strip()
        self.withdrawal_note = (self.withdrawal_note or "").strip()
        if (
            self.withdrawal_reason == GradingCandidate.WithdrawalReason.OTHER
            and not self.withdrawal_note
        ):
            raise ValidationError({"withdrawal_note": [OTHER_WITHDRAWAL_NOTE_MESSAGE]})

        if not self.age_band and self.student_id and self.session_id:
            self.age_band = resolve_age_band(
                self.student.date_of_birth,
                self.session.grading_date,
            )
        # Who may be registered, when, and what may change afterwards is
        # workflow: build_candidate, update_candidate and the withdrawal
        # services enforce it under the session's lock. What stays here is
        # what a registration is: it is always the same student's.
        if not self._state.adding and self.student_id:
            previous_student = (
                GradingCandidate.objects.filter(pk=self.pk)
                .values_list("student_id", flat=True)
                .first()
            )
            if previous_student is not None and previous_student != self.student_id:
                raise ValidationError({"student": [CANDIDATE_STUDENT_FIXED_MESSAGE]})

    @property
    def is_withdrawn(self) -> bool:
        return self.status == GradingCandidateStatus.WITHDRAWN

    @property
    def is_stripe_grading(self) -> bool:
        """Taken as DBN: a Pass is a stripe, never a promotion
        (work/specs/black-belt-testing.md)."""
        return self.from_rank.category == Rank.Category.BLACK_BELT_CANDIDATE


class CandidateAssessmentStatus(models.TextChoices):
    NOT_STARTED = "NOT_STARTED", "Not started"
    IN_PROGRESS = "IN_PROGRESS", "In progress"
    COMPLETED = "COMPLETED", "Completed"


class CandidateProgress(models.TextChoices):
    """Where a candidate stands in their grading, as the session screen's
    filter names it: their assessment's status, unless they were withdrawn."""

    NOT_STARTED = (
        CandidateAssessmentStatus.NOT_STARTED.value,
        (CandidateAssessmentStatus.NOT_STARTED.label),
    )
    IN_PROGRESS = (
        CandidateAssessmentStatus.IN_PROGRESS.value,
        (CandidateAssessmentStatus.IN_PROGRESS.label),
    )
    COMPLETED = (
        CandidateAssessmentStatus.COMPLETED.value,
        (CandidateAssessmentStatus.COMPLETED.label),
    )
    WITHDRAWN = (
        GradingCandidateStatus.WITHDRAWN.value,
        (GradingCandidateStatus.WITHDRAWN.label),
    )


class CandidateAssessment(models.Model):
    if TYPE_CHECKING:
        candidate_id: int
        assessed_by_id: int | None
        outcome: CandidateOutcome
        items: models.Manager[CandidateAssessmentItem]

    Status = CandidateAssessmentStatus

    candidate = models.OneToOneField(
        GradingCandidate,
        on_delete=models.CASCADE,
        related_name="assessment",
    )
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.NOT_STARTED,
    )
    generated_at = models.DateTimeField(auto_now_add=True)
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="generated_candidate_assessments",
    )
    # The rank (or "administrator") generated by held then (accounts.people).
    generated_by_title = models.CharField(max_length=100, blank=True, editable=False)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = candidate_order("candidate__")
        triggers = kept_once_decided(to_candidate=("candidate",))
        indexes = [
            models.Index(fields=["status"], name="cand_assess_status_idx"),
            models.Index(
                fields=["generated_at"],
                name="cand_assess_generated_idx",
            ),
        ]
        constraints = [
            # Not redundant with the OneToOne on `candidate`: it is the
            # unique target the composite foreign key from CandidateOutcome
            # references, which is what stops an outcome being attached to
            # another candidate's assessment.
            models.UniqueConstraint(
                fields=["id", "candidate"],
                name="unique_assessment_id_candidate",
            ),
            models.CheckConstraint(
                condition=Q(status__in=CandidateAssessmentStatus.values),
                name="candidate_assessment_status_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=CandidateAssessmentStatus.NOT_STARTED,
                        started_at__isnull=True,
                        completed_at__isnull=True,
                    )
                    | Q(
                        status=CandidateAssessmentStatus.IN_PROGRESS,
                        started_at__isnull=False,
                        completed_at__isnull=True,
                    )
                    | Q(
                        status=CandidateAssessmentStatus.COMPLETED,
                        started_at__isnull=False,
                        completed_at__isnull=False,
                        completed_at__gte=F("started_at"),
                    )
                ),
                name="candidate_assessment_timestamps_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"Assessment for {self.candidate}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        self.notes = (self.notes or "").strip()


class CandidateOutcomeQuerySet(KeptQuerySet["CandidateOutcome"]):
    def can_be_finalised(self) -> CandidateOutcomeQuerySet:
        """Proposed, in a locked session: outcome_services.outcome_can_be_finalised
        as a query."""
        return self.filter(
            status=CandidateOutcome.Status.PROPOSED,
            candidate__session__status=GradingSession.Status.LOCKED,
        )


class CandidateOutcomeStatus(models.TextChoices):
    PROPOSED = "PROPOSED", "Proposed"
    FINALISED = "FINALISED", "Finalised"


class GradingOutcome(models.TextChoices):
    # In the order every outcome control offers them.
    PASS = "PASS", "Pass"
    CONDITIONAL = "CONDITIONAL", "Conditional"
    FAIL = "FAIL", "Fail"


# What a final decision is: never changed once it is recorded (CandidateOutcome
# and its database trigger both read this).
OUTCOME_DECISION_FIELDS: tuple[str, ...] = (
    "candidate_id",
    "assessment_id",
    "status",
    "final_outcome",
    "decided_by_id",
    "decided_by_title",
    "decided_at",
    "decision_notes",
    "conditional_requirements",
)


class CandidateOutcome(KeptModel):
    if TYPE_CHECKING:
        candidate_id: int
        assessment_id: int
        decided_by_id: int | None
        promotion: Promotion
        proposals: OutcomeProposalQuerySet

    Outcome = GradingOutcome

    Status = CandidateOutcomeStatus

    @staticmethod
    def requirements_required(outcome: str | None) -> bool:
        """Whether a final decision of `outcome` must say what is still
        required: only a Conditional pass does. The one statement of the rule:
        this model, the services and the screens (through /api/choices/) all
        ask it; the database's check below restates it, as SQL cannot ask."""
        return outcome == GradingOutcome.CONDITIONAL

    candidate = models.OneToOneField(
        GradingCandidate,
        on_delete=models.CASCADE,
        related_name="outcome",
    )
    assessment = models.OneToOneField(
        CandidateAssessment,
        on_delete=models.PROTECT,
        related_name="outcome",
    )
    # Each instructor's proposal is their own entry (OutcomeProposal); the
    # outcome holds the decision. PROPOSED means it has at least one entry.
    final_outcome = models.CharField(  # noqa: DJ001
        max_length=32,
        choices=Outcome.choices,
        null=True,
        blank=True,
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="decided_candidate_outcomes",
        null=True,
        blank=True,
    )
    # The rank (or "administrator") decided by held then (accounts.people).
    decided_by_title = models.CharField(max_length=100, blank=True, editable=False)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_notes = models.TextField(blank=True)
    status = models.CharField(max_length=32, choices=Status.choices)
    conditional_requirements = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = CandidateOutcomeQuerySet.as_manager()

    refusal_field = "status"
    change_refused = "A final decision cannot be changed."
    delete_refused = "Finalised candidate outcomes cannot be deleted."

    class Meta:
        ordering = candidate_order("candidate__")
        # A final decision never changes or goes, in the database too; an
        # outcome still being proposed is free to.
        triggers = kept_triggers(
            kept_rows=pgtrigger.Q(old__status=CandidateOutcomeStatus.FINALISED),
            fields=OUTCOME_DECISION_FIELDS,
        )
        indexes = [
            models.Index(fields=["status"], name="cand_outcome_status_idx"),
            models.Index(fields=["final_outcome"], name="cand_outcome_final_idx"),
            models.Index(fields=["decided_at"], name="cand_outcome_decided_idx"),
        ]
        permissions = [
            (
                "can_make_final_grading_decision",
                "Can make final grading decision",
            ),
            (
                "can_view_grading_audit_log",
                "Can view grading and syllabus audit events",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=CandidateOutcomeStatus.values),
                name="candidate_outcome_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(final_outcome__isnull=True)
                | Q(final_outcome__in=GradingOutcome.values),
                name="candidate_outcome_final_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status=CandidateOutcomeStatus.PROPOSED,
                        final_outcome__isnull=True,
                        decided_by__isnull=True,
                        decided_at__isnull=True,
                        conditional_requirements="",
                    )
                    | Q(
                        status=CandidateOutcomeStatus.FINALISED,
                        final_outcome__isnull=False,
                        decided_by__isnull=False,
                        decided_at__isnull=False,
                    )
                ),
                name="candidate_outcome_status_fields_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        final_outcome=GradingOutcome.CONDITIONAL,
                        conditional_requirements__gt="",
                    )
                    | (
                        Q(final_outcome__isnull=True)
                        | Q(
                            final_outcome__in=[GradingOutcome.PASS, GradingOutcome.FAIL]
                        )
                    )
                    & Q(conditional_requirements="")
                ),
                name="candidate_outcome_conditions_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"Outcome for {self.candidate}"

    @classmethod
    def kept_rows(cls) -> Q:
        # Only a final decision is kept; a proposal can still be withdrawn.
        return Q(status=cls.Status.FINALISED)

    def is_kept(self) -> bool:
        return self.status == self.Status.FINALISED

    def clean(self) -> None:
        super().clean()
        self.decision_notes = (self.decision_notes or "").strip()
        self.conditional_requirements = (self.conditional_requirements or "").strip()

        errors: dict[str, list[str]] = {}
        if (
            self.candidate_id
            and self.assessment_id
            and self.assessment.candidate_id != self.candidate_id
        ):
            errors["assessment"] = [
                "Outcome assessment must belong to the same grading candidate.",
            ]

        # How an outcome moves from proposed to final is workflow: the
        # services propose and finalise it, under the session's lock. What
        # stays here is what a final decision is: it never changes.
        if changed_since_saved(
            self,
            OUTCOME_DECISION_FIELDS,
            saved_where=self.kept_rows(),
        ):
            errors["status"] = [self.change_refused]

        if self.status == self.Status.PROPOSED and self.final_outcome is not None:
            errors["final_outcome"] = [
                "Proposed outcomes cannot have final decision fields.",
            ]
        if self.status == self.Status.FINALISED:
            if self.final_outcome is None:
                errors["final_outcome"] = ["Final outcome is required."]
            if self.decided_by_id is None or self.decided_at is None:
                errors["decided_by"] = [
                    "Final decision attribution is required.",
                ]

        if CandidateOutcome.requirements_required(self.final_outcome):
            if not self.conditional_requirements:
                errors["conditional_requirements"] = [CONDITIONS_REQUIRED_MESSAGE]
        elif self.conditional_requirements:
            errors["conditional_requirements"] = [CONDITIONS_BLANK_MESSAGE]

        if errors:
            raise ValidationError(errors)


# Most senior rank first, an entry with no rank last; within a rank, the
# entry first proposed first (revising keeps its place). The server's order
# only: every screen shows the register as served.
REGISTER_ORDER = (F("rank__order").desc(nulls_last=True), "created_at", "pk")


class OutcomeProposalQuerySet(KeptQuerySet["OutcomeProposal"]):
    def in_register_order(self) -> OutcomeProposalQuerySet:
        return self.order_by(*REGISTER_ORDER)


class OutcomeProposal(KeptModel):
    """One instructor's proposal for a candidate's outcome. Nobody's entry
    replaces another's: each instructor revises only their own, and everyone
    who can open the grading, the Master included, sees them all (owner,
    2026-12-10)."""

    if TYPE_CHECKING:
        outcome_id: int
        proposed_by_id: int
        rank_id: int | None

    outcome = models.ForeignKey(
        CandidateOutcome,
        on_delete=models.CASCADE,
        related_name="proposals",
    )
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="outcome_proposals",
    )
    # The rank proposed by held when they last proposed, which orders the
    # register; none for an administrator's entry from before the register.
    rank = models.ForeignKey(
        Rank,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    # The rank (or "administrator") proposed by held then (accounts.people).
    proposed_by_title = models.CharField(max_length=100, blank=True, editable=False)
    proposed_outcome = models.CharField(max_length=32, choices=GradingOutcome)
    proposal_notes = models.TextField(blank=True)
    # First proposed (its place in the register) and last revised.
    created_at = models.DateTimeField(auto_now_add=True)
    proposed_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    objects = OutcomeProposalQuerySet.as_manager()

    refusal_field = "proposed_outcome"
    change_refused = "A proposal cannot be changed once the decision is recorded."
    delete_refused = "A proposal cannot be removed once the decision is recorded."

    class Meta:
        ordering = REGISTER_ORDER
        # Once the decision is recorded, no entry changes, goes or is added.
        # An entry never moves to another outcome or proposer: otherwise an
        # undecided one could be carried onto a recorded decision.
        triggers = kept_once_decided(
            to_candidate=("outcome", "candidate"),
            always=("outcome", "proposed_by"),
            added_to=True,
        )
        constraints = [
            models.UniqueConstraint(
                fields=["outcome", "proposed_by"],
                name="outcome_proposal_one_each",
            ),
            models.CheckConstraint(
                condition=Q(proposed_outcome__in=GradingOutcome.values),
                name="outcome_proposal_outcome_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"Proposal for {self.outcome}"

    @classmethod
    def kept_rows(cls) -> Q:
        return Q(outcome__status=CandidateOutcomeStatus.FINALISED)

    def is_kept(self) -> bool:
        return CandidateOutcome.objects.filter(
            pk=self.outcome_id, status=CandidateOutcomeStatus.FINALISED
        ).exists()

    def check_before_save(self) -> None:
        if not self._state.adding and self.is_kept():
            raise self.refusal(self.change_refused)
        super().check_before_save()

    def clean(self) -> None:
        super().clean()
        self.proposal_notes = (self.proposal_notes or "").strip()


class StagedDecision(models.Model):
    """
    A final decision the Master has chosen but not yet recorded. It is the
    Master's own working copy, kept so a session that times out loses
    nothing; it decides nothing, and recording the decision removes it.

    Each change carries a revision that only goes up, and an older change
    that arrives late (a save still on its way when the page was left) is
    refused. So taking a decision off leaves the row `discarded` rather than
    deleting it: the revision it carries is what refuses the late save.
    """

    if TYPE_CHECKING:
        outcome_id: int
        author_id: int

    outcome = models.ForeignKey(
        CandidateOutcome,
        on_delete=models.CASCADE,
        related_name="staged_decisions",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staged_decisions",
    )
    final_outcome = models.CharField(
        max_length=32,
        choices=CandidateOutcome.Outcome.choices,
    )
    decision_notes = models.TextField(blank=True)
    conditional_requirements = models.TextField(blank=True)
    revision = models.PositiveBigIntegerField(default=0)
    discarded = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["outcome_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["outcome", "author"],
                name="staged_decision_one_per_author",
            ),
            # A decision taken off keeps no outcome, only its revision.
            models.CheckConstraint(
                condition=Q(final_outcome__in=GradingOutcome.values)
                | Q(discarded=True, final_outcome=""),
                name="staged_decision_outcome_valid",
            ),
        ]


class ItemResult(models.TextChoices):
    NOT_ASSESSED = "NOT_ASSESSED", "Not assessed"
    MET = "MET", "Met"
    NOT_MET = "NOT_MET", "Not met"


# What an item copied from the syllabus when the assessment was prepared.
ASSESSMENT_ITEM_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "assessment",
    "source_age_band",
    "item_code",
    "item_name",
    "korean_name",
    "category",
    "requirement_sequence",
    "position",
    "required",
    "start_number",
    "end_number",
    "requirement_notes",
    "notation",
)


class CandidateAssessmentItem(models.Model):
    if TYPE_CHECKING:
        assessment_id: int
        syllabus_item_id: int

    Result = ItemResult

    assessment = models.ForeignKey(
        CandidateAssessment,
        on_delete=models.CASCADE,
        related_name="items",
    )
    source_requirement = models.ForeignKey(
        "syllabus.SyllabusRequirement",
        on_delete=models.SET_NULL,
        related_name="assessment_items",
        null=True,
        blank=True,
    )
    source_item = models.ForeignKey(
        "syllabus.SyllabusItem",
        on_delete=models.SET_NULL,
        related_name="assessment_items",
        null=True,
        blank=True,
    )
    source_rank = models.ForeignKey(
        "ranks.Rank",
        on_delete=models.SET_NULL,
        related_name="assessment_items_for_rank",
        null=True,
        blank=True,
    )
    source_age_band = models.CharField(max_length=32, choices=AgeBand.choices)
    item_code = models.CharField(max_length=80)
    item_name = models.CharField(max_length=160)
    korean_name = models.CharField(max_length=160, blank=True)
    category = models.CharField(max_length=32, choices=SyllabusItem.Category.choices)
    requirement_sequence = models.PositiveIntegerField()
    # The item's place in the assessment, from 1, in syllabus order. The
    # copied sequence cannot order a cumulative assessment: it is only the
    # item's place among its own rank's requirements.
    position = models.PositiveIntegerField()
    required = models.BooleanField(default=True)
    start_number = models.PositiveIntegerField(null=True, blank=True)
    end_number = models.PositiveIntegerField(null=True, blank=True)
    requirement_notes = models.TextField(blank=True)
    # The syllabus's display wording for this cumulative row ("Part 1 of 2",
    # "Parts 1-3"), copied when the assessment is generated so the record
    # keeps the wording it was assessed against.
    notation = models.CharField(
        max_length=80,
        blank=True,
        help_text=(
            "The syllabus's display wording for this item's chart notation - "
            "'Part 1 of 2', 'Parts 1-3' - as it stood when the assessment was "
            "generated; empty when there is none."
        ),
    )
    result = models.CharField(
        max_length=32,
        choices=Result.choices,
        default=Result.NOT_ASSESSED,
    )
    # PROTECT, not SET_NULL. Every other attribution field on these models
    # already protects: generated_by, proposed_by, decided_by, promoted_by.
    # Nulling an assessor on user deletion would both erase who judged an
    # item and violate the attribution constraint below.
    assessor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assessed_candidate_items",
        null=True,
        blank=True,
    )
    # The rank (or "administrator") assessor held then (accounts.people).
    assessor_title = models.CharField(max_length=100, blank=True, editable=False)
    assessed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "pk"]
        # The copy of the syllabus never changes; the marks, once decided.
        triggers = kept_once_decided(
            to_candidate=("assessment", "candidate"),
            always=ASSESSMENT_ITEM_SNAPSHOT_FIELDS,
            links=("source_requirement", "source_item", "source_rank"),
            added_to=True,
        )
        indexes = [
            models.Index(
                fields=["assessment", "result"],
                name="cand_item_assess_result_idx",
            ),
            models.Index(
                fields=["category", "required"],
                name="cand_item_cat_required_idx",
            ),
            models.Index(fields=["item_code"], name="cand_item_code_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(source_age_band__in=AgeBand.values),
                name="candidate_item_age_band_valid",
            ),
            models.CheckConstraint(
                condition=Q(category__in=SyllabusItem.Category.values),
                name="candidate_item_category_valid",
            ),
            models.CheckConstraint(
                condition=Q(result__in=ItemResult.values),
                name="candidate_item_result_valid",
            ),
            models.CheckConstraint(
                condition=Q(requirement_sequence__gt=0),
                name="candidate_item_sequence_positive",
            ),
            models.CheckConstraint(
                condition=Q(position__gt=0),
                name="candidate_item_position_positive",
            ),
            models.UniqueConstraint(
                fields=["assessment", "position"],
                name="unique_assessment_item_position",
            ),
            models.CheckConstraint(
                condition=(
                    Q(start_number__isnull=True, end_number__isnull=True)
                    | Q(start_number__isnull=False, end_number__isnull=False)
                ),
                name="candidate_item_range_complete",
            ),
            models.CheckConstraint(
                condition=Q(start_number__isnull=True) | Q(start_number__gte=1),
                name="candidate_item_start_positive",
            ),
            models.CheckConstraint(
                condition=Q(end_number__isnull=True)
                | Q(end_number__gte=F("start_number")),
                name="candidate_item_end_not_before_start",
            ),
            models.UniqueConstraint(
                fields=["assessment", "source_requirement"],
                condition=Q(source_requirement__isnull=False),
                name="unique_assessment_source_requirement",
            ),
            models.UniqueConstraint(
                fields=[
                    "assessment",
                    "source_age_band",
                    "item_code",
                    "requirement_sequence",
                ],
                name="unique_assessment_item_snapshot",
            ),
            # A recorded judgement always says who made it and when; an
            # unassessed item never claims either.
            models.CheckConstraint(
                condition=(
                    Q(
                        result=ItemResult.NOT_ASSESSED,
                        assessor__isnull=True,
                        assessed_at__isnull=True,
                    )
                    | Q(
                        result__in=[ItemResult.MET, ItemResult.NOT_MET],
                        assessor__isnull=False,
                        assessed_at__isnull=False,
                    )
                ),
                name="candidate_item_assessor_matches_result",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.item_code}: {self.item_name}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self._state.adding:
            self.full_clean()
        else:
            # Every mark goes through update_candidate_assessment_item, which
            # decides each value; the database's constraints stay the guard.
            clean_without_database_checks(self)
        super().save(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        if self._state.adding:
            # Tidied as it is copied; after that the copy is kept as it is.
            self.item_code = (self.item_code or "").strip()
            self.item_name = (self.item_name or "").strip()
            self.korean_name = (self.korean_name or "").strip()
            self.requirement_notes = (self.requirement_notes or "").strip()
            self.notation = (self.notation or "").strip()

        errors = numbered_range_errors(self.start_number, self.end_number)
        if not self.item_code:
            errors["item_code"] = ["Item code is required."]
        if not self.item_name:
            errors["item_name"] = ["Item name is required."]
        if self.requirement_sequence is not None and self.requirement_sequence <= 0:
            errors["requirement_sequence"] = ["Requirement sequence must be positive."]
        if self.position is not None and self.position <= 0:
            errors["position"] = ["Position must be positive."]

        if errors:
            raise ValidationError(errors)

    @property
    def display_range(self) -> str:
        return format_numbered_range(self.start_number, self.end_number)


# What a comment's author may reword while the candidate is being marked;
# every other column is kept as written.
COMMENT_EDITABLE_FIELDS = ("body", "edited_at")


class AssessmentItemComment(KeptModel):
    """A comment on one assessed item, kept as written once marking ends.

    Anyone who marks or reviews a candidate may add one; each keeps its author
    and time. Its author may reword it while the candidate is being marked
    (the session open, the assessment in progress), and the database holds
    that line; after that it is kept as written. It is never removed, and goes
    with its item only when the item's assessment is deleted.
    """

    if TYPE_CHECKING:
        item_id: int
        author_id: int

    item = models.ForeignKey(
        CandidateAssessmentItem,
        on_delete=models.CASCADE,
        related_name="comments",
    )
    # PROTECT, like every other attribution here: a comment must always say
    # who wrote it.
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assessment_item_comments",
    )
    # The rank (or "administrator") author held then (accounts.people).
    author_title = models.CharField(max_length=100, blank=True, editable=False)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        help_text="When its author last reworded it; empty if never.",
    )
    after_lock = models.BooleanField(
        default=False,
        help_text="Written after the session was locked.",
    )

    objects = KeptQuerySet.as_manager()

    refusal_field = "comment"
    change_refused = (
        "A comment can be changed only by its author, while the candidate is "
        "being marked."
    )
    delete_refused = "A comment cannot be deleted."
    final_once_saved = True
    editable_once_saved = frozenset(COMMENT_EDITABLE_FIELDS)

    class Meta:
        ordering = ["created_at", "pk"]
        # Only its words change, only while marking; deleted only with the
        # item it is on.
        triggers = [
            *kept_triggers(exclude=COMMENT_EDITABLE_FIELDS, deleted_with="item"),
            _OnlyWhileMarking(
                operation=pgtrigger.Update,
                condition=pgtrigger.AnyChange(*COMMENT_EDITABLE_FIELDS),
            ),
            no_additions_once_decided(to_candidate=("item", "assessment", "candidate")),
        ]
        indexes = [
            models.Index(fields=["item", "created_at"], name="item_comment_item_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(body=""),
                name="item_comment_body_not_blank",
            ),
        ]

    def __str__(self) -> str:
        return f"Comment on {self.item}"

    def check_before_save(self) -> None:
        # Written by one service, which decides every value; the constraints
        # and foreign keys stay the guard.
        clean_without_database_checks(self)

    def clean(self) -> None:
        super().clean()
        self.body = (self.body or "").strip()
        if not self.body:
            raise ValidationError({"body": ["A comment cannot be empty."]})


class AssessmentItemResultChange(KeptModel):
    """One change to an item's mark: who, from what to what, when, and why.

    The first mark on an item needs no reason, and nor does a quiet change:
    a person fixing their own mark while the candidate is being marked, on an
    item no change has yet needed a reason for. Every other change, clearing
    the mark included, needs one (the database holds this too). A quiet
    change is kept, flagged quiet, and left out of the item's shown history;
    the audit log has one line for it. The item keeps only its current
    mark, and this keeps how it got there. Never edited or deleted, so a printed record
    can show why a mark is what it is. Goes with its item only when the
    item's assessment is deleted.
    """

    if TYPE_CHECKING:
        item_id: int
        changed_by_id: int

    item = models.ForeignKey(
        CandidateAssessmentItem,
        on_delete=models.CASCADE,
        related_name="changes",
    )
    sequence = models.PositiveIntegerField(
        help_text="Its place in the item's history, from 1.",
    )
    from_result = models.CharField(
        max_length=32,
        choices=CandidateAssessmentItem.Result.choices,
    )
    to_result = models.CharField(
        max_length=32,
        choices=CandidateAssessmentItem.Result.choices,
    )
    # PROTECT, like every other attribution here.
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assessment_item_result_changes",
    )
    # The rank (or "administrator") changed by held then (accounts.people).
    changed_by_title = models.CharField(max_length=100, blank=True, editable=False)
    changed_at = models.DateTimeField(auto_now_add=True)
    reason = models.TextField(blank=True)
    after_lock = models.BooleanField(
        default=False,
        help_text="Made after the session was locked.",
    )
    quiet = models.BooleanField(
        default=False,
        help_text=(
            "Made while marking, by the person whose mark it was, so needed no "
            "reason and is not shown in the history."
        ),
    )

    objects = KeptQuerySet.as_manager()

    refusal_field = "change"
    change_refused = "A recorded mark change cannot be changed."
    delete_refused = "A recorded mark change cannot be deleted."
    final_once_saved = True

    class Meta:
        ordering = ["item_id", "sequence"]
        # Never edited; deleted only with the item it is on.
        triggers = [
            *kept_triggers(deleted_with="item"),
            no_additions_once_decided(to_candidate=("item", "assessment", "candidate")),
            # A quiet change only while marking, and never after a change
            # that needed a reason, so that one is never undone unseen.
            _OnlyWhileMarking(
                operation=pgtrigger.Insert,
                condition=pgtrigger.Q(new__quiet=True, new__sequence__gt=1),
                also_refuse=(
                    'EXISTS (SELECT 1 FROM "{table}" '
                    'WHERE "item_id" = NEW."item_id" AND "sequence" > 1 '
                    'AND NOT "quiet")'
                ),
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["item", "sequence"],
                name="item_result_change_sequence_unique",
            ),
            models.CheckConstraint(
                condition=Q(sequence__gte=1),
                name="item_result_change_sequence_positive",
            ),
            models.CheckConstraint(
                condition=~Q(from_result=F("to_result")),
                name="item_result_change_moves",
            ),
            models.CheckConstraint(
                condition=Q(sequence=1) | Q(quiet=True) | ~Q(reason=""),
                name="item_result_change_reason_after_first",
            ),
            models.CheckConstraint(
                condition=Q(quiet=False) | (Q(reason="") & Q(after_lock=False)),
                name="item_result_change_quiet_is_plain",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.item}: {self.from_result} to {self.to_result}"

    def check_before_save(self) -> None:
        # Written by one service, which decides every value; the constraints
        # and foreign keys stay the guard.
        clean_without_database_checks(self)

    def clean(self) -> None:
        super().clean()
        self.reason = (self.reason or "").strip()
        if self.sequence and self.sequence > 1 and not self.quiet and not self.reason:
            raise ValidationError({"reason": [MARK_CHANGE_REASON_MESSAGE]})


# A promotion as recorded: never changed (Promotion and its database trigger).
PROMOTION_RECORDED_FIELDS: tuple[str, ...] = (
    "student_id",
    "outcome_id",
    "grading_candidate_id",
    "from_rank_id",
    "to_rank_id",
    "promoted_by_id",
    "promoted_at",
    "effective_date",
    "notes",
)


class Promotion(KeptModel):
    if TYPE_CHECKING:
        student_id: int
        outcome_id: int
        grading_candidate_id: int
        from_rank_id: int
        to_rank_id: int
        promoted_by_id: int

    student = models.ForeignKey(
        "students.Student",
        on_delete=models.PROTECT,
        related_name="promotions",
    )
    outcome = models.OneToOneField(
        CandidateOutcome,
        on_delete=models.PROTECT,
        related_name="promotion",
    )
    grading_candidate = models.OneToOneField(
        GradingCandidate,
        on_delete=models.PROTECT,
        related_name="promotion",
    )
    from_rank = models.ForeignKey(
        "ranks.Rank",
        on_delete=models.PROTECT,
        related_name="promotions_from_rank",
    )
    to_rank = models.ForeignKey(
        "ranks.Rank",
        on_delete=models.PROTECT,
        related_name="promotions_to_rank",
    )
    promoted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recorded_promotions",
    )
    promoted_at = models.DateTimeField(auto_now_add=True)
    effective_date = models.DateField()
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = KeptQuerySet.as_manager()

    refusal_field = "promotion"
    change_refused = "A promotion cannot be changed."
    delete_refused = "A promotion cannot be deleted."

    class Meta:
        ordering = ["-effective_date", "-promoted_at", "-pk"]
        # Never changed or removed, in the database too.
        triggers = kept_triggers(
            fields=PROMOTION_RECORDED_FIELDS,
        )
        indexes = [
            models.Index(
                fields=["student", "-effective_date", "-promoted_at"],
                name="promotion_student_history_idx",
            ),
            models.Index(fields=["effective_date"], name="promotion_effective_idx"),
            models.Index(fields=["promoted_at"], name="promotion_promoted_idx"),
        ]
        permissions = [
            ("can_promote_student", "Can promote student"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(from_rank=F("to_rank")),
                name="promotion_from_to_rank_distinct",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student} promoted from {self.from_rank} to {self.to_rank}"

    def clean(self) -> None:
        super().clean()
        self.notes = (self.notes or "").strip()

        errors: dict[str, list[str]] = {}
        if (
            self.outcome_id
            and self.grading_candidate_id
            and self.outcome.candidate_id != self.grading_candidate_id
        ):
            errors["outcome"] = [
                "Promotion outcome must belong to the grading candidate.",
            ]
        if (
            self.outcome_id
            and self.grading_candidate_id
            and self.outcome.assessment.candidate_id != self.grading_candidate_id
        ):
            errors["assessment"] = [
                "Promotion outcome assessment must belong to the grading candidate.",
            ]
        if (
            self.grading_candidate_id
            and self.student_id
            and self.grading_candidate.student_id != self.student_id
        ):
            errors["student"] = [
                "Promotion student must match the grading candidate student.",
            ]
        if (
            self.grading_candidate_id
            and self.to_rank_id
            and self.grading_candidate.testing_for_rank_id != self.to_rank_id
        ):
            errors["to_rank"] = [
                "Promotion target rank must match the candidate testing-for rank.",
            ]
        if (
            self.from_rank_id
            and self.to_rank_id
            and self.from_rank_id == self.to_rank_id
        ):
            errors["to_rank"] = [PROMOTION_SAME_RANK_MESSAGE]

        if changed_since_saved(self, PROMOTION_RECORDED_FIELDS):
            errors["promotion"] = ["A promotion cannot be changed once recorded."]

        if errors:
            raise ValidationError(errors)


class LegacyRecordKind(models.TextChoices):
    GRADING_RESULT = "GRADING_RESULT", "Grading result"
    AUXILIARY_NOTE = "AUXILIARY_NOTE", "Auxiliary note"
    DID_NOT_ATTEND = "DID_NOT_ATTEND", "Did not attend"


class LegacyOutcome(models.TextChoices):
    PASS = "PASS", "Pass"
    FAIL = "FAIL", "Fail"
    CONDITIONAL = "CONDITIONAL", "Conditional"


def recommended_outcome(outcome: str | None) -> str | None:
    """An imported outcome as it reads everywhere: "Recommended: Pass". A
    workbook's outcomes are the instructors' recommendations (its own key
    says the school owner decides a Conditional), never a final decision
    made in KukGrade."""
    if not outcome:
        return None
    return f"Recommended: {LegacyOutcome(outcome).label}"


class LegacyAttendance(models.TextChoices):
    ATTENDED = "ATTENDED", "Attended"
    DID_NOT_ATTEND = "DID_NOT_ATTEND", "Did not attend"
    UNKNOWN = "UNKNOWN", "Unknown"


class LegacyDatePrecision(models.TextChoices):
    MONTH = "MONTH", "Month"
    DAY = "DAY", "Day"


class LegacyRankField(models.TextChoices):
    """The two ranks a record maps from its source text."""

    CURRENT_RANK = "current_rank", "current rank"
    TESTING_FOR_RANK = "testing_for_rank", "testing-for rank"


class LegacySource(Protocol):
    """What a historical record says, as an import row or a saved record."""

    @property
    def record_kind(self) -> str: ...

    @property
    def cycle_year(self) -> int: ...

    @property
    def cycle_month(self) -> int: ...

    @property
    def source_section(self) -> str: ...

    @property
    def source_name(self) -> str: ...

    @property
    def source_current_rank_text(self) -> str: ...

    @property
    def source_testing_for_rank_text(self) -> str: ...

    @property
    def source_outcome_text(self) -> str: ...

    @property
    def comments(self) -> str: ...

    @property
    def admin_note(self) -> str: ...

    @property
    def outcome(self) -> str | None: ...


def legacy_content_key(source: LegacySource) -> str:
    """What a historical record says, as one key: its month, where on the
    sheet, the name, ranks, outcome and comments as written - and for a note,
    the note. Not where the row is, so a record is known again when rows move;
    and not a note written beside a person's row, so adding one later does not
    make the record new."""
    said = [
        source.cycle_year,
        source.cycle_month,
        source.source_section,
        source.source_name,
        source.source_current_rank_text,
        source.source_testing_for_rank_text,
        source.source_outcome_text,
        source.comments,
        source.admin_note
        if source.record_kind == LegacyRecordKind.AUXILIARY_NOTE
        else "",
    ]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()


# A sheet note is a cell in no table, not a person (data_imports.ksw_adapter).
SHEET_NOTE_NAME = "Sheet note"
# The section of the sheet that lists people missing from a grading, and the
# one that lists people not accounted for in its results.
MISSING_SECTION = "Missing"
UNACCOUNTED_SECTION = "Unaccounted"


def legacy_absent(source: LegacySource) -> bool:
    """A record of someone not graded that day: not attending, listed as
    missing, or listed as unaccounted for with no outcome KukGrade knows
    ("N/A"). The one rule grouping and the import's checks share: such a
    record is no result, so it may stand beside one on its sheet."""
    return (
        source.record_kind == LegacyRecordKind.DID_NOT_ATTEND
        or source.source_section == MISSING_SECTION
        or (source.source_section == UNACCOUNTED_SECTION and source.outcome is None)
    )


def legacy_result(source: LegacySource) -> bool:
    """A record of someone graded that day: a result, and not absent."""
    return source.record_kind == LegacyRecordKind.GRADING_RESULT and not (
        legacy_absent(source)
    )


class LegacyPersonState(models.TextChoices):
    """Where a person from the imported history is: not decided yet, or one
    of the three ways it ends."""

    PROPOSED = "PROPOSED", "Not decided yet"
    LINKED = "LINKED", "Linked to a student"
    NOT_A_STUDENT = "NOT_A_STUDENT", "Not a current student"
    LATER = "LATER", "Later"


class LegacyPersonConfidence(models.TextChoices):
    """How sure the grouping is that a person's records are one person."""

    HIGH = "HIGH", "High"
    MEDIUM = "MEDIUM", "Medium"
    LOW = "LOW", "Low"


class LegacyNotAStudentReason(models.TextChoices):
    """Why a person from the imported history is not a current student."""

    INSTRUCTOR = "INSTRUCTOR", "An instructor"
    LEFT = "LEFT", "Left before KukGrade"
    NOT_REAL = "NOT_REAL", "Not a real entry"
    OTHER = "OTHER", "Other"


# A deferred trigger (migration 0005), so a decision may change the person and
# their records in either order inside one transaction: every live record a
# decision covers carries what it decided - a Linked person's student, no
# student for one who is not a student - and none is covered before one.
PERSON_RECORDS_AGREE_TRIGGER = "legacy_person_records_agree"


class LegacyPerson(models.Model):
    """One person the imported history is about: the records that, by their
    names and rank history, are most likely the same person.

    Proposed by gradings.legacy_people when records are saved, then decided
    by a person. The names as written are the records' own (`records`); a
    record's `student` stays the one source of truth for a student's history.
    """

    if TYPE_CHECKING:
        student_id: int | None
        records: models.Manager[LegacyGradingRecord]

    state = models.CharField(
        max_length=16,
        choices=LegacyPersonState,
        default=LegacyPersonState.PROPOSED,
    )
    student = models.ForeignKey(
        "students.Student",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="legacy_people",
    )
    confidence = models.CharField(
        max_length=8,
        choices=LegacyPersonConfidence,
    )
    # Why the records are grouped, in plain words (gradings.legacy_people).
    reasons = models.JSONField(default=list, blank=True)
    # Raised by every change, so a decision made on what someone saw is
    # refused once the person has changed since (legacy_person_services).
    version = models.PositiveIntegerField(default=1)
    not_a_student_reason = models.CharField(
        max_length=16,
        choices=LegacyNotAStudentReason,
        blank=True,
    )
    note = models.CharField(max_length=500, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="decided_legacy_people",
    )
    # The rank (or "administrator") the decider held then (accounts.people).
    decided_by_title = models.CharField(max_length=100, blank=True, editable=False)
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]
        indexes = [
            models.Index(fields=["state"], name="legacy_person_state_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(state=LegacyPersonState.NOT_A_STUDENT)
                    & Q(not_a_student_reason__in=LegacyNotAStudentReason.values)
                    & (
                        ~Q(not_a_student_reason=LegacyNotAStudentReason.OTHER)
                        | ~Q(note="")
                    )
                )
                | (
                    ~Q(state=LegacyPersonState.NOT_A_STUDENT)
                    & Q(not_a_student_reason="", note="")
                ),
                name="legacy_person_reason_when_not_a_student",
            ),
            models.CheckConstraint(
                condition=Q(
                    state=LegacyPersonState.PROPOSED,
                    decided_by__isnull=True,
                    decided_at__isnull=True,
                )
                | (
                    ~Q(state=LegacyPersonState.PROPOSED)
                    & Q(decided_by__isnull=False, decided_at__isnull=False)
                ),
                name="legacy_person_decided_by_whom",
            ),
            models.CheckConstraint(
                condition=Q(state=LegacyPersonState.LINKED, student__isnull=False)
                | (~Q(state=LegacyPersonState.LINKED) & Q(student__isnull=True)),
                name="legacy_person_student_when_linked",
            ),
            models.CheckConstraint(
                condition=Q(confidence__in=LegacyPersonConfidence.values),
                name="legacy_person_confidence_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"Person {self.pk} ({self.get_state_display()})"


# What may change on an imported record after import: the decisions about who
# it is and whether it is void. Everything else is what the workbook said
# (LegacyGradingRecord and its database trigger both read this).
LEGACY_RECORD_MUTABLE_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "person_id",
        "person_confirmed",
        "student_id",
        "current_rank_id",
        "testing_for_rank_id",
        "is_void",
        "void_reason",
        "voided_by_id",
        "voided_by_title",
        "voided_at",
        "created_at",
        "updated_at",
    },
)


class LegacyGradingRecord(KeptModel):
    """One row of imported historical grading evidence - never native.

    A distinct, deliberately weaker evidence model from CandidateAssessment/
    CandidateOutcome/Promotion: the historical workbook does not contain
    enough evidence (exact date, syllabus snapshot, item-level judgement,
    assessor, decision attribution) to honestly recreate those.

    Source-text fields (everything except `student`, `current_rank`,
    `testing_for_rank` and the void fields) are immutable after import -
    `clean()` below enforces it. Only gradings.legacy_services mutates a row
    (link/unlink/resolve-rank/void), always through one locked instance
    save() so the immutability check and an audit event both run; ordinary
    queryset mutation and physical deletion are blocked outright
    (kukgrade.kept) - void is the only removal path,
    consistent with "historical records are never physically deleted".
    """

    if TYPE_CHECKING:
        student_id: int | None
        person_id: int | None
        source_batch_id: int
        current_rank_id: int | None
        testing_for_rank_id: int | None
        voided_by_id: int | None

    # Every field that is NOT in LEGACY_RECORD_MUTABLE_FIELDS is a source fact
    # and is immutable after creation - see clean() below, which derives the
    # immutable set as "every model field except these".

    # The person the record is about (LegacyPerson), set when it is saved
    # (gradings.legacy_people) - every record but a sheet note, which is
    # about no one.
    person = models.ForeignKey(
        "gradings.LegacyPerson",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="records",
    )
    # Whether a decision about the person covers this record: false until one
    # is made, and for a record that joined a person after it was.
    person_confirmed = models.BooleanField(default=False)
    # Nullable, PROTECT: a legacy record may be committed with no known
    # Student match, but a link once made is never lost: a student with one
    # is kept when deleted, not erased (students.services.delete_student).
    student = models.ForeignKey(
        "students.Student",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="legacy_grading_records",
    )
    source_batch = models.ForeignKey(
        "data_imports.ImportBatch",
        on_delete=models.PROTECT,
        related_name="legacy_records",
    )
    record_kind = models.CharField(max_length=32, choices=LegacyRecordKind)

    source_sheet = models.CharField(max_length=100)
    source_section = models.CharField(max_length=100, blank=True)
    source_locator = models.CharField(max_length=100)

    cycle_year = models.PositiveSmallIntegerField()
    cycle_month = models.PositiveSmallIntegerField()
    # Never invented beyond what the source states - MONTH
    # unless a specific day was genuinely present in the source.
    grading_date = models.DateField(null=True, blank=True)
    date_precision = models.CharField(
        max_length=8,
        choices=LegacyDatePrecision,
        default=LegacyDatePrecision.MONTH,
    )

    source_name = models.CharField(max_length=200)

    source_current_rank_text = models.CharField(max_length=100, blank=True)
    current_rank = models.ForeignKey(
        "ranks.Rank",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="legacy_current_rank_records",
    )
    source_testing_for_rank_text = models.CharField(max_length=100, blank=True)
    testing_for_rank = models.ForeignKey(
        "ranks.Rank",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="legacy_testing_for_rank_records",
    )

    source_outcome_text = models.CharField(max_length=200, blank=True)
    # Pass/Fail/Conditional: the word the workbook writes, or for words
    # KukGrade does not know, what the importer read them as before saving
    # (data_imports.legacy_checks) - never guessed. Set once at import, so
    # unlike current_rank/testing_for_rank this has no admin-resolution
    # service and is immutable alongside the other source-derived fields.
    outcome = models.CharField(  # noqa: DJ001
        max_length=16,
        choices=LegacyOutcome,
        null=True,
        blank=True,
    )
    attendance_status = models.CharField(
        max_length=16,
        choices=LegacyAttendance,
        default=LegacyAttendance.UNKNOWN,
    )

    comments = models.TextField(blank=True)
    admin_note = models.TextField(blank=True)
    # legacy_content_key of the record, set by clean(): how a later import
    # knows the record is already here.
    content_key = models.CharField(max_length=64, editable=False)

    is_void = models.BooleanField(default=False)
    void_reason = models.TextField(blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="voided_legacy_grading_records",
    )
    # The rank (or "administrator") voided by held then (accounts.people).
    voided_by_title = models.CharField(max_length=100, blank=True, editable=False)
    voided_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = KeptQuerySet.as_manager()

    refusal_field = "legacy_grading_record"
    # Every change goes through gradings.legacy_services on one locked row,
    # so clean()'s check of the source fields and the audit event both run.
    change_refused = (
        "Legacy grading records must be changed through "
        "gradings.legacy_services, not updated directly."
    )
    delete_refused = "Historical grading records cannot be deleted - void them instead."

    class Meta:
        ordering = ["-cycle_year", "-cycle_month", "source_sheet", "source_locator"]
        # What the workbook said never changes or goes, in the database too;
        # the fields a decision or a void sets are free to.
        triggers = kept_triggers(exclude=sorted(LEGACY_RECORD_MUTABLE_FIELDS))
        permissions = [
            (
                "can_reconcile_imported_history",
                "Can reconcile imported historical grading records",
            ),
        ]
        indexes = [
            models.Index(fields=["student"], name="legacy_record_student_idx"),
            models.Index(
                fields=["cycle_year", "cycle_month"],
                name="legacy_record_cycle_idx",
            ),
            models.Index(
                fields=["record_kind", "is_void"],
                name="legacy_record_kind_void_idx",
            ),
            models.Index(
                fields=["outcome", "is_void"],
                name="legacy_record_outcome_void_idx",
            ),
            models.Index(fields=["content_key"], name="legacy_record_content_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(source_name=SHEET_NOTE_NAME, person__isnull=True)
                | (~Q(source_name=SHEET_NOTE_NAME) & Q(person__isnull=False)),
                name="legacy_record_person_unless_sheet_note",
            ),
            models.UniqueConstraint(
                fields=["source_batch", "source_locator"],
                name="legacy_record_unique_locator_per_batch",
            ),
            models.CheckConstraint(
                condition=~Q(source_sheet=""),
                name="legacy_record_source_sheet_not_blank",
            ),
            models.CheckConstraint(
                condition=~Q(source_locator=""),
                name="legacy_record_source_locator_not_blank",
            ),
            models.CheckConstraint(
                condition=~Q(source_name=""),
                name="legacy_record_source_name_not_blank",
            ),
            models.CheckConstraint(
                condition=Q(is_void=False)
                | (
                    Q(is_void=True)
                    & ~Q(void_reason="")
                    & Q(voided_by__isnull=False)
                    & Q(voided_at__isnull=False)
                ),
                name="legacy_record_void_fields_complete",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source_sheet}!{self.source_locator}: {self.source_name}"

    def clean(self) -> None:
        super().clean()
        self.source_sheet = (self.source_sheet or "").strip()
        self.source_section = (self.source_section or "").strip()
        self.source_locator = (self.source_locator or "").strip()
        self.source_name = (self.source_name or "").strip()
        self.content_key = legacy_content_key(self)

        errors: dict[str, list[str]] = {}
        if not self.source_sheet:
            errors["source_sheet"] = ["Source sheet is required."]
        if not self.source_locator:
            errors["source_locator"] = ["Source locator is required."]
        if not self.source_name:
            errors["source_name"] = ["Source name is required."]
        if self.is_void and not self.void_reason.strip():
            errors["void_reason"] = [VOID_REASON_MESSAGE]

        changed = changed_since_saved(
            self,
            (
                field.attname
                for field in self._meta.fields
                if field.attname not in LEGACY_RECORD_MUTABLE_FIELDS
            ),
        )
        if changed:
            errors["non_field_errors"] = [
                "What the workbook said cannot be changed after import: "
                + ", ".join(changed)
                + ".",
            ]

        if errors:
            raise ValidationError(errors)

    @staticmethod
    def rank_unmatched() -> Q:
        """A rank written on the record but not matched to one yet, as a
        filter: needs_rank below, for rows already loaded."""
        return Q(~Q(source_current_rank_text=""), current_rank__isnull=True) | Q(
            ~Q(source_testing_for_rank_text=""),
            testing_for_rank__isnull=True,
        )

    @property
    def needs_rank(self) -> bool:
        """rank_unmatched() above, on this row."""
        return bool(
            (self.source_current_rank_text and self.current_rank_id is None)
            or (self.source_testing_for_rank_text and self.testing_for_rank_id is None)
        )
