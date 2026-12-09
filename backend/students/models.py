from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from ranks.models import Rank
from students import wksa_ids
from syllabus.age import resolve_age_band

STUDENT_LEFT_MESSAGE = (
    "This student has left, so their record is closed. Reinstate them with "
    "their details first."
)

# What a student who has left is called: their name is erased.
FORMER_STUDENT_NAME = "Former student"

# How long a student stays Inactive before they become Left (owner, 2026-12-09).
YEARS_INACTIVE_BEFORE_LEFT = 5


class StudentStatus(models.TextChoices):
    # A temporary break - injury, exams, travel - which blocks nothing.
    # Missing a grading never sets this: only a person does, deliberately.
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"
    # Gone: set only after YEARS_INACTIVE_BEFORE_LEFT years Inactive, never by
    # hand. Their name, date of birth and extra details are erased; their ID
    # and gradings stay, so they can be reinstated with their details again.
    LEFT = "LEFT", "Left"


# What each status means, as the status choice explains it.
STUDENT_STATUS_MEANINGS: dict[str, str] = {
    StudentStatus.ACTIVE: (
        "In regular training. Can be registered for gradings, one at a time."
    ),
    StudentStatus.INACTIVE: (
        "On a temporary break, such as medical leave. Inactive blocks nothing: "
        "the student can still be registered, and all history is kept."
    ),
    StudentStatus.LEFT: (
        f"Inactive for {YEARS_INACTIVE_BEFORE_LEFT} years. Their name, date of "
        "birth and extra details are erased; their ID and gradings are kept, "
        "so they can be reinstated with their details if they come back."
    ),
}


class Student(models.Model):
    if TYPE_CHECKING:
        from gradings.models import Promotion

        promotions: models.Manager[Promotion]
        current_rank_id: int

    Status = StudentStatus

    # Set by a caller that has already checked a whole batch of IDs against
    # the previous IDs in one query (the roster preview), so validating each
    # row does not query again. Saving always checks.
    previous_ids_checked = False

    wksa_id = models.CharField(max_length=32, unique=True)
    # Blank once the student has left (erase_left_student).
    first_name = models.CharField(max_length=150, blank=True)
    last_name = models.CharField(max_length=150, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    current_rank = models.ForeignKey(
        Rank,
        on_delete=models.PROTECT,
        related_name="students_currently_at_rank",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    # The import that added the student, by number, so an import's results
    # can show just its students; blank for one added by hand. By number for
    # the reason StudentExtraInfo.source_import is.
    source_import = models.PositiveIntegerField(null=True, blank=True)
    # When the status last changed: the clock for becoming Left.
    status_changed_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["last_name", "first_name", "wksa_id"]
        constraints = [
            # Either form and nothing else, whatever path wrote the row
            # (students/wksa_ids.py).
            models.CheckConstraint(
                condition=Q(wksa_id__regex=wksa_ids.DATABASE_PATTERN),
                name="student_wksa_id_format",
            ),
            models.CheckConstraint(
                condition=Q(status__in=StudentStatus.values),
                name="student_status_valid",
            ),
            # Every personal detail until they leave, none after.
            models.CheckConstraint(
                condition=(
                    Q(status=StudentStatus.LEFT)
                    & Q(first_name="", last_name="", date_of_birth__isnull=True)
                )
                | (
                    ~Q(status=StudentStatus.LEFT)
                    & ~Q(first_name="")
                    & ~Q(last_name="")
                    & Q(date_of_birth__isnull=False)
                ),
                name="student_details_held_until_left",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.full_name} ({self.wksa_id})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        super().clean()
        self.wksa_id = wksa_ids.normalise(self.wksa_id)
        self.first_name = (self.first_name or "").strip()
        self.last_name = (self.last_name or "").strip()

        stored = (
            Student.objects.filter(pk=self.pk)
            .values("wksa_id", "current_rank_id")
            .first()
            if not self._state.adding and self.pk is not None
            else None
        )

        errors: dict[str, list[str]] = {}
        form = wksa_ids.form_of(self.wksa_id)
        if not self.wksa_id:
            errors["wksa_id"] = ["WKSA ID is required."]
        elif form is None:
            errors["wksa_id"] = [wksa_ids.format_message()]
        elif (
            not self.previous_ids_checked
            and (self._state.adding or (stored and stored["wksa_id"] != self.wksa_id))
            and wksa_id_ever_held(self.wksa_id)
        ):
            errors["wksa_id"] = [wksa_ids.PREVIOUS_ID_TAKEN_MESSAGE]
        elif stored and (
            refusal := wksa_ids.change_refusal(stored["wksa_id"], self.wksa_id)
        ):
            errors["wksa_id"] = [refusal]
        elif (
            self.current_rank_id is not None
            and self.current_rank.category == Rank.Category.BLACK_BELT
            and form is not wksa_ids.BLACK_BELT_ID
        ):
            errors["wksa_id"] = [wksa_ids.BLACK_BELT_RANK_MESSAGE]
        if self.status == Student.Status.LEFT:
            # Never added as Left, nor given details while Left.
            if (
                self._state.adding
                or self.first_name
                or self.last_name
                or self.date_of_birth
            ):
                errors["status"] = [
                    "A student becomes Left only after "
                    f"{YEARS_INACTIVE_BEFORE_LEFT} years inactive.",
                ]
        else:
            if not self.first_name:
                errors["first_name"] = ["First name is required."]
            if not self.last_name:
                errors["last_name"] = ["Last name is required."]
            if self.date_of_birth is None:
                errors["date_of_birth"] = ["Date of birth is required."]
        if self.date_of_birth and self.date_of_birth > timezone.localdate():
            errors["date_of_birth"] = ["Date of birth cannot be in the future."]
        if stored:
            previous_rank_id = stored["current_rank_id"]
            if previous_rank_id != self.current_rank_id and self.promotions.exists():
                errors["current_rank"] = [
                    "Use the promotion workflow to change current rank after "
                    "promotion history exists.",
                ]

        if errors:
            raise ValidationError(errors)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip() or FORMER_STUDENT_NAME

    @property
    def can_be_graded(self) -> bool:
        """Whether this student may be registered as a grading candidate."""
        return self.status != Student.Status.LEFT

    @property
    def age_band(self) -> str:
        """The canonical age band relative to today."""
        return resolve_age_band(self.date_of_birth, timezone.localdate())

    @property
    def age_band_display(self) -> str:
        from syllabus.models import AgeBand

        # A student who has left has no date of birth, so no band.
        return AgeBand(self.age_band).label if self.date_of_birth else ""


class PreviousWksaId(models.Model):
    """A student ID a student held before WKSA gave them a black belt ID.

    Written only when the ID changes (`students.services.update_student`),
    never edited. A number is never reused, so each is unique for good and
    anything outside KukGrade that still quotes one is found by it.
    Always a student ID: a mistyped black belt
    ID can be corrected, but the mistaken value is not kept here.
    """

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="previous_wksa_ids",
    )
    wksa_id = models.CharField(max_length=32, unique=True)
    replaced_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["replaced_at", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(wksa_id__regex=wksa_ids.STUDENT_ID_DATABASE_PATTERN),
                name="previous_wksa_id_student_form",
            ),
            # A student ID changes once, to the black belt ID, so a student
            # has at most one previous ID - which also keeps a search by it
            # to one row per student.
            models.UniqueConstraint(
                fields=["student"],
                name="previous_wksa_id_one_per_student",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.wksa_id} (replaced {self.replaced_at:%Y-%m-%d})"


class RetiredWksaId(models.Model):
    """An ID whose student was erased: still never given to anyone else.

    Written by `students.services.delete_student` for the erased student's
    current ID and every previous one (owner, 2026-10-20: "same for
    deletions"). Either form, since an erased black belt's ID is retired too.
    Nothing else about the student is kept here; the deletion's audit event
    has the rest.
    """

    wksa_id = models.CharField(max_length=32, unique=True)
    retired_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["retired_at", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(wksa_id__regex=wksa_ids.DATABASE_PATTERN),
                name="retired_wksa_id_format",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.wksa_id} (retired {self.retired_at:%Y-%m-%d})"


def wksa_id_ever_held(wksa_id: str) -> bool:
    """Whether a student held `wksa_id` before: replaced, or deleted."""
    return (
        PreviousWksaId.objects.filter(wksa_id=wksa_id).exists()
        or RetiredWksaId.objects.filter(wksa_id=wksa_id).exists()
    )


class StudentExtraInfo(models.Model):
    """Something a file said about a student that KukGrade has no field for.

    A column the importer chose to keep - a parent's phone, a note - stored as
    the file labelled it, rather than dropped or turned into a new field.
    Personal data like the rest of the student: deleted with them, and when
    they leave.
    """

    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name="extra_information",
    )
    label = models.CharField(max_length=150)
    value = models.TextField()
    # Which import it came from, by number: an import is never deleted, but
    # the student app does not depend on the imports app.
    source_import = models.PositiveIntegerField(null=True, blank=True)
    added_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["student", "label"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "label"],
                name="student_extra_info_one_per_label",
            ),
            models.CheckConstraint(
                condition=~Q(label="") & ~Q(value=""),
                name="student_extra_info_not_blank",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.label}: {self.value}"
