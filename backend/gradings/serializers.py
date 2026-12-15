from __future__ import annotations

from typing import Any, cast

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from accounts.people import PersonNameField, named
from accounts.permissions import (
    DELETE_ASSESSMENT_PERMISSION,
    FINAL_GRADING_DECISION_PERMISSION,
    VIEW_PROMOTION_PERMISSION,
)
from gradings.assessment_services import (
    assessment_can_be_prepared,
    assessment_can_start,
    assessment_deletion_blocker,
    assessment_marks_open,
    assessment_preparation_blocker,
    assessment_start_blocker,
    being_marked,
    comment_can_be_edited,
    item_change_needs_reason,
    item_mark_can_be_cleared,
)
from gradings.exports.records import record_can_be_downloaded
from gradings.exports.sheets import sheet_can_be_printed, sheets_can_be_printed
from gradings.exports.summary import summary_can_be_downloaded
from gradings.legacy_matching import Suggestion, rank_fit
from gradings.legacy_people import PersonDecision, PersonQueue, PersonView
from gradings.models import (
    AssessmentItemComment,
    AssessmentItemResultChange,
    CandidateAssessment,
    CandidateAssessmentItem,
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
    LegacyGradingRecord,
    LegacyNotAStudentReason,
    LegacyPersonConfidence,
    LegacyPersonState,
    LegacyRankField,
    OutcomeProposal,
    Promotion,
    StagedDecision,
    recommended_outcome,
)
from gradings.outcome_services import (
    can_propose,
    outcome_can_be_finalised,
)
from gradings.read_models import (
    CandidateNextAction,
    OverallAssessmentSummary,
    assessment_overall,
    candidate_assessment_summary,
    candidate_next_action,
)
from gradings.services import (
    WITHDRAWAL_REASON_REQUIRED_MESSAGE,
    AlreadyRegistered,
    cancelling_needs_reason,
    candidate_can_be_deleted,
    candidate_can_be_marked_absent,
    candidate_can_be_withdrawn_after_lock,
    candidate_can_change_session,
    may_override_locked_session,
    session_can_be_archived,
    session_can_be_restored,
    session_date_can_change,
    session_deletion_blocker,
    session_details_blocker,
    session_may_move_to,
    with_session_progress,
)
from kukgrade.serializers import ModelSerializer
from ranks.models import Rank
from students.models import Student
from syllabus.models import CORE_CATEGORIES, AgeBand, SyllabusItem


class GradingYearsSerializer(serializers.Serializer[dict[str, list[int]]]):
    years = serializers.ListField(child=serializers.IntegerField(), read_only=True)


class GradingSessionSerializer(ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    # Counted by gradings.services.with_session_progress.
    candidate_count = serializers.IntegerField(read_only=True)
    completed_assessment_count = serializers.IntegerField(read_only=True)
    awaiting_decision_count = serializers.IntegerField(read_only=True)
    withdrawn_count = serializers.IntegerField(
        read_only=True,
        help_text="How many of its candidates have been withdrawn.",
    )
    roster_open = serializers.BooleanField(
        read_only=True,
        help_text=(
            "Whether candidates can still be added, changed, removed and have "
            "their forms prepared: the session is draft or open."
        ),
    )
    marking_open = serializers.BooleanField(
        read_only=True,
        help_text=(
            "Whether candidates are being graded now: assessments are started, "
            "marked and completed while the session is open."
        ),
    )
    decisions_open = serializers.BooleanField(
        source="is_locked",
        read_only=True,
        help_text=(
            "Whether final decisions are being made now: the session is locked."
        ),
    )
    marking_begun = serializers.BooleanField(
        read_only=True,
        help_text=(
            "Whether the session has left draft, so its count of complete "
            "assessments means something."
        ),
    )
    results_open = serializers.BooleanField(
        read_only=True,
        help_text=(
            "Whether its final decisions and promotion ledger can be opened: "
            "the session is locked or completed."
        ),
    )
    has_recorded_work = serializers.BooleanField(
        read_only=True,
        help_text=(
            "Whether any assessment work has been recorded in it, which "
            "deleting the session would erase."
        ),
    )
    can_open = serializers.SerializerMethodField(
        help_text="Whether the viewer may open this session now.",
    )
    can_lock = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer may ask to lock this session now. Locking "
            "itself checks that every assessment is complete."
        ),
    )
    can_complete = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer may ask to complete this session now. "
            "Completing itself checks that every decision is recorded."
        ),
    )
    can_cancel = serializers.SerializerMethodField(
        help_text="Whether the viewer may cancel this session now.",
    )
    cancel_reason_required = serializers.SerializerMethodField(
        help_text="Whether cancelling it now needs a written reason.",
    )
    can_be_deleted = serializers.SerializerMethodField()
    can_be_archived = serializers.SerializerMethodField(
        help_text="Whether the viewer may archive this session now.",
    )
    can_be_restored = serializers.SerializerMethodField(
        help_text="Whether the viewer may restore this archived session.",
    )
    can_download_summary = serializers.SerializerMethodField(
        help_text=(
            "Whether the session's summary can be downloaded as a PDF: it is "
            "locked (provisional) or completed (final)."
        ),
    )
    can_print_grading_sheets = serializers.SerializerMethodField(
        help_text=(
            "Whether grading sheets can be printed for its candidates: the "
            "session is a draft or open."
        ),
    )
    can_edit_details = serializers.SerializerMethodField(
        help_text=(
            "Whether the requesting user may change its title, date, location "
            "and notes now: while draft or open, anyone who runs gradings; "
            "once locked, an administrator or an override holder; never once "
            "completed or cancelled. The date also needs `can_change_date`."
        ),
    )
    can_change_date = serializers.SerializerMethodField(
        help_text=(
            "Whether its date may still change: nobody is registered yet, "
            "withdrawn or not. Only meaningful while `can_edit_details`."
        ),
    )

    class Meta:
        model = GradingSession
        fields = (
            "id",
            "title",
            "grading_date",
            "status",
            "status_display",
            "location",
            "notes",
            "cancellation_reason",
            "candidate_count",
            "completed_assessment_count",
            "awaiting_decision_count",
            "withdrawn_count",
            "roster_open",
            "marking_open",
            "decisions_open",
            "marking_begun",
            "results_open",
            "has_recorded_work",
            "can_open",
            "can_lock",
            "can_complete",
            "can_cancel",
            "cancel_reason_required",
            "can_be_deleted",
            "archived_at",
            "can_be_archived",
            "can_be_restored",
            "can_download_summary",
            "can_print_grading_sheets",
            "can_edit_details",
            "can_change_date",
        )
        read_only_fields = (
            "id",
            "status_display",
            "archived_at",
        )

        # Sent when cancelling a locked session; no screen reads it back. It
        # is kept on the model and in the audit log.
        extra_kwargs = {
            "cancellation_reason": {"write_only": True},
            # The screen's own words (frontend forms.ts), not DRF's.
            "title": {
                "error_messages": {
                    "required": "Session title is required.",
                    "blank": "Session title is required.",
                },
            },
        }

    def get_can_be_deleted(self, obj: GradingSession) -> bool:
        """Whether the requesting user may delete it, by the delete's own rule."""
        actor = self.context["request"].user
        return (
            session_deletion_blocker(
                obj,
                actor,
                has_recorded_work=obj.has_recorded_work,  # type: ignore[attr-defined]
                has_final_decisions=obj.has_final_decisions,  # type: ignore[attr-defined]
            )
            is None
        )

    def _may_move(self, obj: GradingSession, target: str) -> bool:
        return session_may_move_to(obj, target, self.context["request"].user)

    def get_can_open(self, obj: GradingSession) -> bool:
        return self._may_move(obj, GradingSession.Status.OPEN)

    def get_can_lock(self, obj: GradingSession) -> bool:
        return self._may_move(obj, GradingSession.Status.LOCKED)

    def get_can_complete(self, obj: GradingSession) -> bool:
        return self._may_move(obj, GradingSession.Status.COMPLETED)

    def get_can_cancel(self, obj: GradingSession) -> bool:
        return self._may_move(obj, GradingSession.Status.CANCELLED)

    def get_cancel_reason_required(self, obj: GradingSession) -> bool:
        return cancelling_needs_reason(obj)

    def get_can_be_archived(self, obj: GradingSession) -> bool:
        return session_can_be_archived(obj, self.context["request"].user)

    def get_can_be_restored(self, obj: GradingSession) -> bool:
        return session_can_be_restored(obj, self.context["request"].user)

    def get_can_download_summary(self, obj: GradingSession) -> bool:
        return summary_can_be_downloaded(obj)

    def get_can_print_grading_sheets(self, obj: GradingSession) -> bool:
        return sheets_can_be_printed(obj)

    def get_can_edit_details(self, obj: GradingSession) -> bool:
        return session_details_blocker(obj, self.context["request"].user) is None

    def get_can_change_date(self, obj: GradingSession) -> bool:
        return session_date_can_change(obj)

    def to_representation(self, instance: GradingSession) -> dict[str, Any]:
        # A session just created or edited was not loaded through the
        # viewset's annotated queryset, so its counts are read now.
        if not hasattr(instance, "candidate_count"):
            instance = with_session_progress(
                GradingSession.objects.filter(pk=instance.pk),
            ).get()
        return super().to_representation(instance)


class GradingCandidateSerializer(ModelSerializer):
    age_band_display = serializers.CharField(
        source="get_age_band_display", read_only=True
    )
    # Blank on a candidate who is not withdrawn, so the schema admits "".
    withdrawal_reason = serializers.ChoiceField(
        choices=GradingCandidate.WithdrawalReason.choices,
        allow_blank=True,
        read_only=True,
    )
    student_display_name = serializers.SerializerMethodField()
    student_first_name = serializers.CharField(
        source="student.first_name",
        read_only=True,
    )
    student_wksa_id = serializers.CharField(source="student.wksa_id", read_only=True)
    from_rank_name = serializers.CharField(source="from_rank.name", read_only=True)
    testing_for_rank_name = serializers.CharField(
        source="testing_for_rank.name",
        read_only=True,
    )

    withdrawal_reason_display = serializers.CharField(
        source="get_withdrawal_reason_display",
        read_only=True,
    )

    can_be_moved = serializers.SerializerMethodField()
    can_be_removed = serializers.SerializerMethodField()

    def get_student_display_name(self, instance: GradingCandidate) -> str:
        return instance.student.full_name

    def get_can_be_moved(self, instance: GradingCandidate) -> bool:
        return candidate_can_change_session(instance)

    def get_can_be_removed(self, instance: GradingCandidate) -> bool:
        return candidate_can_be_deleted(instance)

    class Meta:
        model = GradingCandidate
        fields: tuple[str, ...] = (
            "id",
            "session",
            "student",
            "student_display_name",
            "student_first_name",
            "student_wksa_id",
            "from_rank",
            "from_rank_name",
            "testing_for_rank",
            "testing_for_rank_name",
            "age_band_display",
            "status",
            "withdrawal_reason",
            "withdrawal_reason_display",
            "withdrawal_note",
            "can_be_moved",
            "can_be_removed",
        )
        # PATCH moves a registration to another session and does nothing
        # else: withdrawal and status go through their own actions,
        # and the rest is fixed at registration.
        read_only_fields = (
            "id",
            "student",
            "testing_for_rank",
            "status",
            "withdrawal_note",
            "student_display_name",
            "student_wksa_id",
            "from_rank",
            "from_rank_name",
            "testing_for_rank_name",
            "age_band_display",
            "withdrawal_reason_display",
        )


class BulkCandidateRegistrationItemSerializer(serializers.Serializer):
    student = serializers.PrimaryKeyRelatedField(queryset=Student.objects.all())
    # Optional: students in one batch are usually a mix of belts (a group of
    # blue belts plus a couple of white belts plus one brown stripe, say), so
    # there is no single rank to default the batch to. Omitting it resolves
    # to that student's own next active rank - the same rank registration
    # would insist on anyway - so the common case needs no rank
    # picked at all; it is only needed to catch an out-of-turn request early.
    testing_for_rank = serializers.PrimaryKeyRelatedField(
        queryset=Rank.objects.all(),
        required=False,
    )


class BulkCandidateRegistrationSerializer(serializers.Serializer):
    session = serializers.PrimaryKeyRelatedField(queryset=GradingSession.objects.all())
    candidates = BulkCandidateRegistrationItemSerializer(many=True, allow_empty=False)
    # When set, each successfully registered candidate also has its
    # assessment generated immediately, in the same per-row savepoint - so
    # adding a group to a session and starting their assessments is one
    # request instead of two.
    generate_assessments = serializers.BooleanField(required=False, default=False)


class BulkAssessmentGenerationSerializer(serializers.Serializer):
    candidates = serializers.PrimaryKeyRelatedField(
        queryset=GradingCandidate.objects.all(),
        many=True,
        allow_empty=False,
    )


class BulkCandidateStatusUpdateSerializer(serializers.Serializer):
    candidates = serializers.PrimaryKeyRelatedField(
        queryset=GradingCandidate.objects.all(),
        many=True,
        allow_empty=False,
    )
    status = serializers.ChoiceField(choices=GradingCandidate.Status.choices)
    withdrawal_reason = serializers.ChoiceField(
        choices=GradingCandidate.WithdrawalReason.choices,
        required=False,
    )
    withdrawal_note = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=True,
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["status"] == GradingCandidate.Status.WITHDRAWN and not attrs.get(
            "withdrawal_reason"
        ):
            raise serializers.ValidationError(
                {"withdrawal_reason": [WITHDRAWAL_REASON_REQUIRED_MESSAGE]},
            )
        return attrs


# One file's worth: the largest grading's whole roster, made well inside the
# server's time limit (gradings.exports).
EXPORT_LIMIT = 60


class CandidateExportSerializer(serializers.Serializer):
    """POST sessions/<id>/exports/records/: the candidates a file holds."""

    candidates = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=EXPORT_LIMIT,
        help_text=(
            "The candidates to include, all registered in this session, all or "
            "nothing: a refusal is keyed by candidate id. The file lists them "
            "in the grading's order, whatever order they are given in."
        ),
        error_messages={
            "empty": "Choose at least one candidate.",
            "max_length": f"Choose at most {EXPORT_LIMIT} candidates for one file.",
        },
    )

    def validate_candidates(self, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise serializers.ValidationError("A candidate is chosen twice.")
        return value


class BulkAssessmentStartSerializer(serializers.Serializer):
    assessments = serializers.PrimaryKeyRelatedField(
        queryset=CandidateAssessment.objects.all(),
        many=True,
        allow_empty=False,
    )


class AssessmentSummaryCountsSerializer(serializers.Serializer):
    """Shape of one rollup block in `candidate_assessment_summary`.

    Declared so the schema tells the truth about what the assessment `summary`
    endpoint and each assessment's `overall` return. Neither serializes a
    model, and without this the generated contract claims the viewset's own
    `serializer_class`. Read-only: nothing is deserialized through it.
    """

    total = serializers.IntegerField(read_only=True)
    # `required` is a real key in the payload, and it collides with
    # `rest_framework.fields.Field.required`, which is a bool. Renaming the
    # attribute would rename the response key, so the shadowing is
    # deliberate and only the type conflict is silenced.
    required = serializers.IntegerField(read_only=True)  # type: ignore[assignment]
    met = serializers.IntegerField(read_only=True)
    not_met = serializers.IntegerField(read_only=True)
    not_assessed = serializers.IntegerField(read_only=True)
    required_met = serializers.IntegerField(read_only=True)
    required_not_assessed = serializers.IntegerField(read_only=True)
    all_required_assessed = serializers.BooleanField(read_only=True)


class AssessmentCategorySummarySerializer(AssessmentSummaryCountsSerializer):
    category = serializers.ChoiceField(
        choices=SyllabusItem.Category.choices,
        read_only=True,
    )


class CandidateAssessmentSummarySerializer(serializers.Serializer):
    """Overall plus per-category rollup for one assessment."""

    can_complete = serializers.BooleanField(
        read_only=True,
        help_text=(
            "Whether the assessment can be completed now, as these counts leave "
            "it: in progress, every required item marked, the candidate not "
            "withdrawn and the session open."
        ),
    )

    overall = AssessmentSummaryCountsSerializer(read_only=True)
    categories = AssessmentCategorySummarySerializer(many=True, read_only=True)


class CandidateAssessmentSerializer(ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    candidate_student_name = serializers.CharField(
        source="candidate.student",
        read_only=True,
    )
    generated_by_name = PersonNameField("generated_by")
    # The served overall counts, so a list of assessments needs no
    # per-assessment summary request.
    overall = serializers.SerializerMethodField()
    marks_open = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer may change this assessment's marks, or comment on "
            "its items, now: while the session is open, or once it is locked and "
            "the viewer is the authorised Master and the candidate's final "
            "decision is not yet recorded."
        ),
    )

    can_start = serializers.SerializerMethodField(
        help_text=(
            "Whether the assessment can be started now: not started, its "
            "candidate not withdrawn, and the session open."
        ),
    )
    start_blocked_by = serializers.SerializerMethodField(
        help_text=(
            "Why a not-started assessment cannot be started now, as a sentence "
            "to show; null when it can be started, or already has been."
        ),
    )
    can_delete = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer may permanently delete this assessment: an "
            "administrator, while its candidate's final decision is not recorded."
        ),
    )

    class Meta:
        model = CandidateAssessment
        fields = (
            "id",
            "candidate",
            "candidate_student_name",
            "status",
            "status_display",
            "generated_by_name",
            "generated_at",
            "started_at",
            "completed_at",
            "notes",
            "overall",
            "marks_open",
            "being_marked",
            "can_start",
            "start_blocked_by",
            "can_delete",
        )
        read_only_fields = (
            "id",
            "candidate",
            "candidate_student_name",
            "status_display",
            "generated_by_name",
            "generated_at",
            "started_at",
            "completed_at",
        )

    being_marked = serializers.SerializerMethodField(
        help_text=(
            "Whether the candidate is being marked by the viewer now: the "
            "session open, the assessment in progress, and marks_open. Only "
            "then can a change go without a reason, and only on an item whose "
            "reason_required is false."
        ),
    )

    @extend_schema_field(AssessmentSummaryCountsSerializer)
    def get_overall(self, obj: CandidateAssessment) -> OverallAssessmentSummary:
        return assessment_overall(obj)

    def get_marks_open(self, obj: CandidateAssessment) -> bool:
        return assessment_marks_open(obj, self.context["request"].user)

    def get_being_marked(self, obj: CandidateAssessment) -> bool:
        return being_marked(obj, self.context["request"].user)

    def get_can_start(self, obj: CandidateAssessment) -> bool:
        return assessment_can_start(obj)

    def get_start_blocked_by(self, obj: CandidateAssessment) -> str | None:
        return assessment_start_blocker(obj)

    def get_can_delete(self, obj: CandidateAssessment) -> bool:
        user = self.context["request"].user
        return (
            user.has_perm(DELETE_ASSESSMENT_PERMISSION)
            and assessment_deletion_blocker(obj) is None
        )


class AssessmentItemCommentSerializer(ModelSerializer):
    author_name = PersonNameField("author")
    can_edit = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer may reword this comment now: it is theirs, and "
            "the candidate is being marked."
        ),
    )

    class Meta:
        model = AssessmentItemComment
        fields = (
            "id",
            "author_name",
            "body",
            "created_at",
            "edited_at",
            "after_lock",
            "can_edit",
        )
        read_only_fields = fields

    def get_can_edit(self, obj: AssessmentItemComment) -> bool:
        return comment_can_be_edited(obj, self.context["request"].user)


COMMENT_MAX_LENGTH = 2000
REASON_MAX_LENGTH = 2000


class AssessmentItemResultChangeSerializer(ModelSerializer):
    from_result_display = serializers.CharField(
        source="get_from_result_display",
        read_only=True,
    )
    to_result_display = serializers.CharField(
        source="get_to_result_display",
        read_only=True,
    )
    changed_by_name = PersonNameField("changed_by")

    class Meta:
        model = AssessmentItemResultChange
        fields = (
            "sequence",
            "from_result_display",
            "to_result_display",
            "changed_by_name",
            "changed_at",
            "reason",
            "after_lock",
            "quiet",
        )
        read_only_fields = fields


class AssessmentItemCommentRequestSerializer(serializers.Serializer):
    body = serializers.CharField(
        max_length=COMMENT_MAX_LENGTH,
        trim_whitespace=True,
        error_messages={
            "required": "Write a comment to add.",
            "blank": "Write a comment to add.",
            "max_length": (
                f"A comment can be at most {COMMENT_MAX_LENGTH} characters. "
                "Shorten it, or add the rest as a second comment."
            ),
        },
    )


class AssessmentItemCommentEditRequestSerializer(serializers.Serializer):
    body = serializers.CharField(
        max_length=COMMENT_MAX_LENGTH,
        trim_whitespace=True,
        error_messages={
            "required": "A comment cannot be left empty. Cancel to keep it as it was.",
            "blank": "A comment cannot be left empty. Cancel to keep it as it was.",
            "max_length": (
                f"A comment can be at most {COMMENT_MAX_LENGTH} characters. Shorten it."
            ),
        },
    )


class CandidateAssessmentItemSerializer(ModelSerializer):
    category_display = serializers.CharField(
        source="get_category_display",
        read_only=True,
    )
    result_display = serializers.CharField(source="get_result_display", read_only=True)
    comments = AssessmentItemCommentSerializer(many=True, read_only=True)
    changes = AssessmentItemResultChangeSerializer(many=True, read_only=True)
    reason = serializers.CharField(
        write_only=True,
        required=False,
        allow_blank=True,
        max_length=REASON_MAX_LENGTH,
        help_text=(
            "Why the mark is changing. Not needed for the first mark on an item, "
            "nor for a person fixing their own mark while the candidate is being "
            "marked (see reason_required); needed for every other change, "
            "including clearing it."
        ),
        error_messages={
            "max_length": (f"A reason can be at most {REASON_MAX_LENGTH} characters."),
        },
    )
    assessor_name = PersonNameField("assessor")
    display_range = serializers.CharField(read_only=True)
    category_is_core = serializers.SerializerMethodField(
        help_text=(
            "Whether the category is one of the six core grading areas every "
            "rank shares, rather than rank-specific content."
        ),
    )
    reason_required = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer's next change to this mark must say why: every "
            "change after the first does, and after the lock every one does, "
            "except the viewer fixing their own mark while the candidate is "
            "being marked, on an item no change has yet needed a reason for."
        ),
    )
    can_clear = serializers.SerializerMethodField(
        help_text=(
            "Whether this mark may be taken away: it has one, and a completed "
            "assessment keeps every required item marked. Whether the viewer "
            "may change marks at all is the assessment's marks_open."
        ),
    )

    class Meta:
        model = CandidateAssessmentItem
        fields = (
            "id",
            "item_name",
            "korean_name",
            "category",
            "category_display",
            "category_is_core",
            "position",
            "required",
            "display_range",
            "requirement_notes",
            "notation",
            "result",
            "result_display",
            "assessor_name",
            "assessed_at",
            "comments",
            "changes",
            "reason",
            "reason_required",
            "can_clear",
        )
        read_only_fields = (
            "id",
            "item_name",
            "korean_name",
            "category",
            "category_display",
            "category_is_core",
            "position",
            "required",
            "display_range",
            "requirement_notes",
            "notation",
            "result_display",
            "assessor_name",
            "assessed_at",
        )

    def get_category_is_core(self, obj: CandidateAssessmentItem) -> bool:
        return obj.category in CORE_CATEGORIES

    def get_reason_required(self, obj: CandidateAssessmentItem) -> bool:
        # The served log, so a list of items asks nothing more of the database.
        return item_change_needs_reason(
            obj, self.context["request"].user, list(obj.changes.all())
        )

    def get_can_clear(self, obj: CandidateAssessmentItem) -> bool:
        return item_mark_can_be_cleared(obj)


class CandidateAssessmentItemSavedSerializer(CandidateAssessmentItemSerializer):
    """What a mark returns: the item, and the assessment's rollup as the save
    left it, so a screen need not ask for the counts again. Only the write
    carries it; the list of items is unchanged."""

    assessment_summary = serializers.SerializerMethodField(
        help_text=(
            "The assessment's overall and per-category counts after this save, "
            "the same as GET assessments/<id>/summary/."
        ),
    )

    class Meta(CandidateAssessmentItemSerializer.Meta):
        fields = (  # type: ignore[assignment]
            *CandidateAssessmentItemSerializer.Meta.fields,
            "assessment_summary",
        )

    @extend_schema_field(CandidateAssessmentSummarySerializer)
    def get_assessment_summary(self, obj: CandidateAssessmentItem) -> dict[str, Any]:
        summary = candidate_assessment_summary(obj.assessment)
        data = CandidateAssessmentSummarySerializer(summary).data
        return cast(dict[str, Any], data)


def _viewer_id(serializer: serializers.Serializer[Any]) -> object:
    request = serializer.context.get("request")
    return getattr(getattr(request, "user", None), "pk", None)


class OutcomeProposalSerializer(ModelSerializer):
    proposed_outcome_display = serializers.CharField(
        source="get_proposed_outcome_display", read_only=True
    )
    proposed_by_name = PersonNameField("proposed_by")
    is_mine = serializers.SerializerMethodField(
        help_text="Whether this is the viewer's own proposal.",
    )

    class Meta:
        model = OutcomeProposal
        fields = (
            "id",
            "proposed_outcome",
            "proposed_outcome_display",
            "proposed_by_name",
            "proposed_at",
            "proposal_notes",
            "is_mine",
        )
        read_only_fields = fields

    def get_is_mine(self, obj: OutcomeProposal) -> bool:
        return obj.proposed_by_id == _viewer_id(self)


class CandidateOutcomeSerializer(ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    proposals = OutcomeProposalSerializer(
        many=True,
        read_only=True,
        help_text=(
            "Every instructor's proposal, most senior rank first; within a "
            "rank, the first proposed first."
        ),
    )
    proposals_disagree = serializers.SerializerMethodField(
        help_text="Whether the proposals name more than one outcome.",
    )
    my_proposal = serializers.SerializerMethodField(
        help_text="The viewer's own proposal, or null if they have made none.",
    )
    final_outcome_display = serializers.CharField(
        source="get_final_outcome_display",
        read_only=True,
        allow_null=True,
        help_text="Null until the final decision is recorded.",
    )
    decided_by_name = PersonNameField("decided_by")

    class Meta:
        model = CandidateOutcome
        fields = (
            "id",
            "candidate",
            "status",
            "status_display",
            "proposals",
            "proposals_disagree",
            "my_proposal",
            "final_outcome",
            "final_outcome_display",
            "decided_by_name",
            "decided_at",
            "decision_notes",
            "conditional_requirements",
        )
        read_only_fields = fields

    def get_proposals_disagree(self, obj: CandidateOutcome) -> bool:
        return len({entry.proposed_outcome for entry in obj.proposals.all()}) > 1

    @extend_schema_field(OutcomeProposalSerializer(allow_null=True))
    def get_my_proposal(self, obj: CandidateOutcome) -> dict[str, Any] | None:
        viewer = _viewer_id(self)
        for entry in obj.proposals.all():
            if entry.proposed_by_id == viewer:
                data = OutcomeProposalSerializer(entry, context=self.context).data
                return cast(dict[str, Any], data)
        return None


class PromotionSerializer(ModelSerializer):
    student_display_name = serializers.CharField(source="student", read_only=True)
    to_rank_name = serializers.CharField(source="to_rank.name", read_only=True)

    class Meta:
        model = Promotion
        fields = (
            "id",
            "student_display_name",
            "to_rank_name",
            "effective_date",
        )
        read_only_fields = fields


class GradingCandidateRosterSerializer(GradingCandidateSerializer):
    """A candidate as the session's roster shows them: with their assessment
    and outcome, and what their row offers next, so a screen needs one request
    and holds no lifecycle rules of its own."""

    assessment = CandidateAssessmentSerializer(read_only=True, allow_null=True)
    outcome = CandidateOutcomeSerializer(read_only=True, allow_null=True)
    promotion = serializers.SerializerMethodField(
        help_text=(
            "The promotion recorded for this candidate, when they have one and "
            "the viewer may see promotions; otherwise null."
        ),
    )
    next_action = serializers.SerializerMethodField()
    can_propose = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer may propose an outcome for this candidate now, "
            "or revise their own: they are an instructor, the session is "
            "locked and the decision not yet recorded."
        ),
    )
    can_be_finalised = serializers.SerializerMethodField(
        help_text=(
            "Whether a final decision can be recorded for this candidate now: "
            "their outcome is proposed in a locked session. Whether the viewer "
            "may make it is their own authority."
        ),
    )
    can_be_marked_absent = serializers.SerializerMethodField(
        help_text=(
            "Whether the candidate can be withdrawn as a no-show now: registered, "
            "the session draft or open, and their assessment not started."
        ),
    )
    can_prepare_assessment = serializers.SerializerMethodField(
        help_text=(
            "Whether the candidate's assessment form can be prepared now: they "
            "have none, are not withdrawn, and the session is draft or open."
        ),
    )
    prepare_assessment_blocked_by = serializers.SerializerMethodField(
        help_text=(
            "Why the candidate's assessment form cannot be prepared now, as a "
            "sentence to show; null when it can be, or they already have one."
        ),
    )
    can_be_withdrawn_after_lock = serializers.SerializerMethodField(
        help_text=(
            "Whether the viewer may withdraw this candidate now: the session is "
            "locked, the candidate is not withdrawn and has no final decision, "
            "and the viewer holds the locked-session override."
        ),
    )
    is_withdrawn = serializers.BooleanField(
        read_only=True,
        help_text="Whether the candidate was taken out of the grading.",
    )
    can_download_record = serializers.SerializerMethodField(
        help_text=(
            "Whether this candidate's record can be downloaded as a PDF: their "
            "assessment is sealed."
        ),
    )
    can_print_grading_sheet = serializers.SerializerMethodField(
        help_text=(
            "Whether a grading sheet can be printed for this candidate: they "
            "are not withdrawn and the session is a draft or open."
        ),
    )

    class Meta(GradingCandidateSerializer.Meta):
        fields = (
            *GradingCandidateSerializer.Meta.fields,
            "assessment",
            "outcome",
            "promotion",
            "next_action",
            "can_propose",
            "is_withdrawn",
            "can_be_finalised",
            "can_be_withdrawn_after_lock",
            "can_be_marked_absent",
            "can_prepare_assessment",
            "prepare_assessment_blocked_by",
            "can_download_record",
            "can_print_grading_sheet",
        )

    @extend_schema_field(PromotionSerializer(allow_null=True))
    def get_promotion(self, instance: GradingCandidate) -> dict[str, Any] | None:
        promotion = getattr(instance, "promotion", None)
        user = self.context["request"].user
        if promotion is None or not user.has_perm(VIEW_PROMOTION_PERMISSION):
            return None
        return cast(dict[str, Any], PromotionSerializer(promotion).data)

    def get_can_be_finalised(self, instance: GradingCandidate) -> bool:
        outcome = getattr(instance, "outcome", None)
        return outcome is not None and outcome_can_be_finalised(outcome)

    def get_can_be_marked_absent(self, instance: GradingCandidate) -> bool:
        return candidate_can_be_marked_absent(instance)

    def get_can_prepare_assessment(self, instance: GradingCandidate) -> bool:
        return assessment_can_be_prepared(instance)

    def get_prepare_assessment_blocked_by(
        self, instance: GradingCandidate
    ) -> str | None:
        return assessment_preparation_blocker(instance)

    def get_can_download_record(self, instance: GradingCandidate) -> bool:
        return record_can_be_downloaded(instance)

    def get_can_print_grading_sheet(self, instance: GradingCandidate) -> bool:
        return sheet_can_be_printed(instance)

    def get_can_be_withdrawn_after_lock(self, instance: GradingCandidate) -> bool:
        # Asked once for the whole list: the context is shared by every row.
        if "may_override_locked_session" not in self.context:
            self.context["may_override_locked_session"] = may_override_locked_session(
                self.context["request"].user
            )
        return candidate_can_be_withdrawn_after_lock(
            instance,
            may_override=self.context["may_override_locked_session"],
        )

    def get_can_propose(self, instance: GradingCandidate) -> bool:
        # Asked once a row: next_action reads it too.
        asked = self.context.setdefault("can_propose", {})
        if instance.pk not in asked:
            asked[instance.pk] = can_propose(instance, self.context["request"].user)
        return bool(asked[instance.pk])

    @extend_schema_field(serializers.ChoiceField(choices=CandidateNextAction.choices))
    def get_next_action(self, instance: GradingCandidate) -> str:
        user = self.context["request"].user
        outcome = getattr(instance, "outcome", None)
        return candidate_next_action(
            instance,
            can_make_final_decision=user.has_perm(FINAL_GRADING_DECISION_PERMISSION),
            may_propose=self.get_can_propose(instance),
            has_own_entry=outcome is not None
            and any(
                entry.proposed_by_id == user.pk for entry in outcome.proposals.all()
            ),
        )


class CandidateOutcomeProposalSerializer(serializers.Serializer):
    proposed_outcome = serializers.ChoiceField(choices=CandidateOutcome.Outcome.choices)
    proposal_notes = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=True,
    )


_REVISION_MESSAGE = "Send which change this is."


def _revision_field() -> serializers.IntegerField:
    """Which change to a staged decision a write is: a number that only goes up."""
    return serializers.IntegerField(
        min_value=1,
        error_messages={
            "required": _REVISION_MESSAGE,
            "invalid": _REVISION_MESSAGE,
            "min_value": _REVISION_MESSAGE,
        },
    )


class StagedDecisionSerializer(ModelSerializer):
    """A final decision chosen but not yet recorded, seen only by whoever chose it."""

    revision = _revision_field()

    # Kept as typed, so it comes back as it was left; recording trims it.
    decision_notes = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=False,
    )
    conditional_requirements = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=False,
    )

    class Meta:
        model = StagedDecision
        fields = [
            "outcome",
            "final_outcome",
            "decision_notes",
            "conditional_requirements",
            "revision",
        ]
        read_only_fields = ["outcome"]


class KeptStagedDecisionSerializer(StagedDecisionSerializer):
    """
    A staged decision as the board reads it back. A decision taken off is
    listed too, `discarded` and with no outcome, so the board knows its
    revision and starts every later change above it, whatever this device's
    clock says.
    """

    final_outcome = serializers.ChoiceField(
        choices=CandidateOutcome.Outcome.choices,
        allow_blank=True,
        read_only=True,
    )

    class Meta(StagedDecisionSerializer.Meta):
        fields = [*StagedDecisionSerializer.Meta.fields, "discarded"]
        read_only_fields = fields


class StagedDecisionDiscardQuerySerializer(serializers.Serializer):
    """Which change taking a staged decision off is."""

    revision = _revision_field()


class CandidateOutcomeFinaliseSerializer(serializers.Serializer):
    """The final decision. It is always given whole: final_outcome is required."""

    final_outcome = serializers.ChoiceField(choices=CandidateOutcome.Outcome.choices)
    decision_notes = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=True,
    )
    conditional_requirements = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=True,
    )

    # Never a partial update, though it arrives as a PATCH: the schema
    # generator reads every PATCH body as partial (dropping final_outcome's
    # "required") unless the serializer refuses to be.
    @property
    def partial(self) -> bool:
        return False

    @partial.setter
    def partial(self, value: bool) -> None:
        pass


class CandidatePromotionSerializer(serializers.Serializer):
    notes = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=True,
    )


_CHOOSE_A_SESSION = "Choose a grading session."


class SessionQuerySerializer(serializers.Serializer):
    """The grading session a session-wide read is about."""

    session = serializers.IntegerField(
        min_value=1,
        error_messages={
            "required": _CHOOSE_A_SESSION,
            "invalid": _CHOOSE_A_SESSION,
            "min_value": _CHOOSE_A_SESSION,
        },
    )


class PromotionEligibilitySerializer(serializers.Serializer):
    candidate = serializers.IntegerField()
    outcome = serializers.IntegerField(allow_null=True)
    eligible = serializers.BooleanField()
    reason = serializers.CharField(allow_blank=True)


class BulkPromotionSerializer(serializers.Serializer):
    outcomes = serializers.PrimaryKeyRelatedField(
        queryset=CandidateOutcome.objects.all(),
        many=True,
        allow_empty=False,
    )


# The response of every bulk endpoint: what succeeded, under an
# endpoint-specific key, plus `errors` mapping the id each refused row named
# -> that row's messages. A comment rather than a docstring, which
# drf-spectacular would inherit as each subclass's description.
class BulkResultSerializer(serializers.Serializer):
    # Collides with Serializer.errors only in the type stubs: the serializer
    # metaclass lifts declared fields out of the class namespace.
    errors = serializers.DictField(  # type: ignore[assignment]
        child=serializers.ListField(child=serializers.CharField()),
        help_text=(
            "Each refused row's reasons, keyed by the id that row named: the "
            "student for a registration, the candidate, assessment or outcome "
            "otherwise."
        ),
    )


class RegisteredCandidateSerializer(serializers.Serializer):
    candidate = GradingCandidateSerializer()
    assessment = CandidateAssessmentSerializer(allow_null=True)


class BulkCandidateRegistrationResultSerializer(BulkResultSerializer):
    created = RegisteredCandidateSerializer(many=True)
    already_registered = serializers.DictField(
        child=serializers.ChoiceField(choices=AlreadyRegistered.choices),
        help_text=(
            "The students (keys of `errors`) already registered, for this "
            "session or for another grading that has not settled: nothing to "
            "retry, unlike the other failures."
        ),
    )


class BulkAssessmentGenerationResultSerializer(BulkResultSerializer):
    created = CandidateAssessmentSerializer(many=True)


class BulkCandidateStatusUpdateResultSerializer(BulkResultSerializer):
    updated = GradingCandidateSerializer(many=True)


class BulkAssessmentStartResultSerializer(BulkResultSerializer):
    started = CandidateAssessmentSerializer(many=True)


class BulkPromotionResultSerializer(BulkResultSerializer):
    promoted = PromotionSerializer(many=True)


class LockedCandidateWithdrawalSerializer(serializers.Serializer):
    withdrawal_reason = serializers.ChoiceField(
        choices=GradingCandidate.WithdrawalReason.choices,
    )
    withdrawal_note = serializers.CharField(
        allow_blank=True,
        required=False,
        trim_whitespace=True,
    )


class LegacyGradingRecordSerializer(ModelSerializer):
    """Read-mostly, matching PromotionSerializer's idiom - no ordinary
    update/delete exists (LegacyGradingRecord is kukgrade.kept), only
    the reconciliation actions on LegacyGradingRecordViewSet."""

    outcome_display = serializers.SerializerMethodField(
        help_text=(
            'The outcome as a recommendation ("Recommended: Pass"); null with none.'
        ),
    )
    attendance_status_display = serializers.CharField(
        source="get_attendance_status_display",
        read_only=True,
    )
    record_kind_display = serializers.CharField(
        source="get_record_kind_display",
        read_only=True,
    )
    student_display_name = serializers.CharField(
        source="student",
        read_only=True,
        allow_null=True,
    )
    current_rank_code = serializers.CharField(
        source="current_rank.code",
        read_only=True,
        allow_null=True,
        default=None,
    )
    voided_by_name = PersonNameField("voided_by")
    current_rank_name = serializers.CharField(
        source="current_rank.name",
        read_only=True,
        allow_null=True,
        default=None,
    )
    testing_for_rank_name = serializers.CharField(
        source="testing_for_rank.name",
        read_only=True,
        allow_null=True,
        default=None,
    )
    report = serializers.CharField(
        source="comments",
        read_only=True,
        help_text="The grading report: the record's comments, as written.",
    )
    note = serializers.CharField(
        source="admin_note",
        read_only=True,
        help_text="Anything else the sheet said beside the record, as written.",
    )

    class Meta:
        model = LegacyGradingRecord
        fields: tuple[str, ...] = (
            "id",
            "person",
            "student",
            "student_display_name",
            "record_kind",
            "record_kind_display",
            "cycle_year",
            "cycle_month",
            "source_section",
            "source_name",
            "source_current_rank_text",
            "current_rank",
            "current_rank_code",
            "current_rank_name",
            "source_testing_for_rank_text",
            "testing_for_rank",
            "testing_for_rank_name",
            "outcome_display",
            "attendance_status_display",
            "report",
            "note",
            "is_void",
            "void_reason",
            "voided_by_name",
        )
        read_only_fields = fields

    def get_outcome_display(self, obj: LegacyGradingRecord) -> str | None:
        return recommended_outcome(obj.outcome)


class LegacyGradingRecordDetailSerializer(LegacyGradingRecordSerializer):
    """One record on its own page: with the key of the workbook it came
    from, so its outcome reads as the school meant it."""

    workbook_key = serializers.SerializerMethodField(
        help_text=(
            "The workbook's Information sheet as written, a line per row with "
            "its cells; empty when it had none."
        ),
    )

    class Meta(LegacyGradingRecordSerializer.Meta):
        fields = (
            *LegacyGradingRecordSerializer.Meta.fields,
            "workbook_key",
        )
        read_only_fields = fields

    def get_workbook_key(self, obj: LegacyGradingRecord) -> list[list[str]]:
        return obj.source_batch.configuration.information


class LinkLegacyRecordSerializer(serializers.Serializer):
    student = serializers.PrimaryKeyRelatedField(queryset=Student.objects.all())
    replace = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Move a record already linked to another student.",
    )


class LegacyRecordLinkSerializer(serializers.Serializer):
    record = serializers.PrimaryKeyRelatedField(
        queryset=LegacyGradingRecord.objects.all(),
    )
    student = serializers.PrimaryKeyRelatedField(queryset=Student.objects.all())


# One request's worth: a person's whole history is tens of records.
BULK_LINK_LIMIT = 500


class SuggestedStudentSerializer(serializers.Serializer):
    student = serializers.IntegerField(source="student.pk")
    full_name = serializers.CharField(source="student.full_name")
    wksa_id = serializers.CharField(source="student.wksa_id")
    current_rank_name = serializers.CharField(source="student.current_rank.name")
    status_display = serializers.CharField(source="student.get_status_display")
    score = serializers.IntegerField(help_text="Higher fits better; for ordering.")
    reasons = serializers.ListField(
        child=serializers.CharField(),
        help_text="Why the student is suggested, in plain words.",
    )


class PersonStudentSerializer(serializers.Serializer):
    """A student found for a person from the imported history, and whether
    their rank now fits the rank the person's records gave then."""

    id = serializers.IntegerField()
    full_name = serializers.CharField()
    wksa_id = serializers.CharField()
    current_rank_name = serializers.CharField(source="current_rank.name")
    age_band_display = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display")
    rank_fits = serializers.SerializerMethodField(
        help_text=(
            "Whether their rank now is at least the rank the records gave "
            "then; null when the records give no rank."
        ),
    )
    rank_reason = serializers.SerializerMethodField(
        help_text="Why the rank fits or not, in plain words; blank with no rank.",
    )

    def get_age_band_display(self, obj: Student) -> str:
        return AgeBand(obj.age_band_on_date).label  # type: ignore[attr-defined]

    def get_rank_fits(self, obj: Student) -> bool | None:
        return rank_fit(obj, self.context["rank_then"])[0]

    def get_rank_reason(self, obj: Student) -> str:
        return rank_fit(obj, self.context["rank_then"])[1]


class LegacyRecordCountsSerializer(serializers.Serializer):
    awaiting_link = serializers.IntegerField(
        help_text=(
            "Someone's records not yet linked to a student: not voided, not a "
            "sheet note."
        ),
    )


class HistoricalPersonSerializer(serializers.Serializer):
    """A person the imported history is about: their records grouped by name
    and rank history, where they are, and who they may be."""

    id = serializers.IntegerField(source="person.pk")
    name = serializers.CharField(help_text="The fullest spelling written.")
    spellings = serializers.ListField(
        child=serializers.CharField(),
        help_text="Each name as written, in the order the records give them.",
    )
    state = serializers.ChoiceField(
        source="person.state",
        choices=LegacyPersonState.choices,
    )
    state_display = serializers.CharField(source="person.get_state_display")
    queue = serializers.ChoiceField(
        choices=PersonQueue.choices,
        allow_null=True,
        help_text="Where the person waits for a decision; null when nothing does.",
    )
    queue_display = serializers.SerializerMethodField()
    confidence = serializers.ChoiceField(
        source="person.confidence",
        choices=LegacyPersonConfidence.choices,
        help_text="How sure it is that the records are one person.",
    )
    confidence_display = serializers.CharField(source="person.get_confidence_display")
    reasons = serializers.ListField(
        child=serializers.CharField(),
        source="person.reasons",
        help_text="Why the records are grouped, in plain words.",
    )
    record_count = serializers.SerializerMethodField()
    first_period = serializers.SerializerMethodField(
        help_text='The earliest record\'s year and month, as "2025-03".',
    )
    last_period = serializers.SerializerMethodField()
    awaiting_confirmation = serializers.IntegerField(
        help_text="Records that joined after the person was decided.",
    )
    decisions = serializers.ListField(
        child=serializers.ChoiceField(choices=PersonDecision.choices),
        help_text=(
            "What can be decided about the person now. Confirming the records "
            "that joined repeats the decision made: link again to the same "
            "student, not a student again for the same reason, or later again."
        ),
    )
    student = serializers.IntegerField(
        source="person.student_id",
        allow_null=True,
        help_text="The student a linked person is.",
    )
    student_name = serializers.CharField(
        source="person.student.full_name",
        allow_null=True,
        default=None,
    )
    suggestion = serializers.ChoiceField(
        choices=Suggestion.choices,
        help_text="How clear the suggested students are.",
    )
    candidates = SuggestedStudentSerializer(many=True)
    version = serializers.IntegerField(
        source="person.version",
        help_text=(
            "Sent back with a decision, which is refused once the person has "
            "changed since."
        ),
    )
    not_a_student_reason = serializers.ChoiceField(
        source="person.not_a_student_reason",
        choices=LegacyNotAStudentReason.choices,
        allow_blank=True,
        help_text="Why a person is not a current student; blank otherwise.",
    )
    not_a_student_reason_display = serializers.CharField(
        source="person.get_not_a_student_reason_display",
    )
    note = serializers.CharField(source="person.note")
    decided_by_name = serializers.SerializerMethodField(
        help_text="Who decided, as they were then; blank before a decision.",
    )
    decided_at = serializers.DateTimeField(source="person.decided_at", allow_null=True)

    def get_queue_display(self, view: PersonView) -> str | None:
        return view.queue.label if view.queue else None

    def get_decided_by_name(self, view: PersonView) -> str:
        return named(view.person.decided_by, view.person.decided_by_title)

    def get_record_count(self, view: PersonView) -> int:
        return len(view.records)

    def get_first_period(self, view: PersonView) -> str:
        first = view.records[0]
        return f"{first.cycle_year}-{first.cycle_month:02d}"

    def get_last_period(self, view: PersonView) -> str:
        last = view.records[-1]
        return f"{last.cycle_year}-{last.cycle_month:02d}"


class HistoricalPersonDetailSerializer(HistoricalPersonSerializer):
    """A person with every record of theirs, oldest first."""

    records = LegacyGradingRecordSerializer(many=True)


class HistoricalPeopleSummarySerializer(serializers.Serializer):
    """How many people there are, where they are, and how many are sorted."""

    people = serializers.IntegerField(help_text="Every person.")
    sorted = serializers.IntegerField(
        help_text="Decided, with the decision covering every record.",
    )
    proposed = serializers.IntegerField(help_text="Not decided yet.")
    linked = serializers.IntegerField()
    not_a_student = serializers.IntegerField()
    later = serializers.IntegerField()
    ready = serializers.IntegerField(help_text="Ready to confirm.")
    needs_a_look = serializers.IntegerField()
    no_student = serializers.IntegerField(help_text="No student found.")


class PersonVersionSerializer(serializers.Serializer):
    """POST legacy-people/{id}/later/, /reopen/: the decision, made on the
    person as last read."""

    version = serializers.IntegerField(
        min_value=1,
        help_text="The person's version as read; refused once it has changed.",
    )


class LinkPersonSerializer(PersonVersionSerializer):
    """POST legacy-people/{id}/link/: the student the person is."""

    student = serializers.PrimaryKeyRelatedField(queryset=Student.objects.all())
    replace = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Move records already linked to another student.",
    )


class NotAStudentSerializer(PersonVersionSerializer):
    """POST legacy-people/{id}/not-a-student/: why, and a note if wanted."""

    reason = serializers.ChoiceField(choices=LegacyNotAStudentReason.choices)
    note = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=500,
        help_text="Required when the reason is Other.",
    )


class SplitPersonSerializer(PersonVersionSerializer):
    """POST legacy-people/{id}/split/: the records that are someone else."""

    records = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=BULK_LINK_LIMIT,
        help_text="Moved to a new person; at least one record stays.",
    )


class MergePeopleSerializer(PersonVersionSerializer):
    """POST legacy-people/{id}/merge/: the person who is the same one."""

    other = serializers.IntegerField(
        min_value=1,
        help_text="Merged into this person, and then gone.",
    )
    other_version = serializers.IntegerField(min_value=1)


class MoveRecordsSerializer(PersonVersionSerializer):
    """POST legacy-people/{id}/move/: the records that are another person's."""

    records = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=BULK_LINK_LIMIT,
        help_text="Moved to the other person; at least one record stays.",
    )
    to = serializers.IntegerField(
        min_value=1,
        help_text="The person already there the records are moved to.",
    )
    to_version = serializers.IntegerField(min_value=1)


class PersonConfirmationSerializer(serializers.Serializer):
    person = serializers.IntegerField(min_value=1)
    student = serializers.IntegerField(
        min_value=1,
        help_text="The student suggested for the person.",
    )
    version = serializers.IntegerField(min_value=1)


class ConfirmPeopleSerializer(serializers.Serializer):
    """POST legacy-people/confirm/: many people ready to confirm, at once."""

    confirmations = PersonConfirmationSerializer(
        many=True,
        allow_empty=False,
        help_text=(
            "All or nothing: each must still be ready to confirm with that "
            "student. Errors are keyed by person id."
        ),
    )

    def validate_confirmations(
        self,
        value: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if len(value) > BULK_LINK_LIMIT:
            raise serializers.ValidationError(
                f"Confirm at most {BULK_LINK_LIMIT} people at a time.",
            )
        return value


class ResolveLegacyRankSerializer(serializers.Serializer):
    """Which of the record's ranks to map; `rank=null` explicitly leaves it
    unresolved."""

    field = serializers.ChoiceField(choices=LegacyRankField.choices)
    rank = serializers.PrimaryKeyRelatedField(
        queryset=Rank.objects.filter(active=True),
        allow_null=True,
    )


class VoidLegacyRecordSerializer(serializers.Serializer):
    reason = serializers.CharField()
