"""Shared builders for the grading tests."""

from __future__ import annotations

import io
import itertools
from datetime import date
from typing import Any, cast
from unittest.mock import patch

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.http import HttpRequest
from django.test import RequestFactory
from django.utils import timezone
from pypdf import PdfReader
from rest_framework.test import APIClient

from accounts.models import User
from accounts.permissions import (
    FINAL_GRADING_DECISION_PERMISSION,
    PROMOTE_STUDENT_PERMISSION,
)
from accounts.testing import grant_permission
from gradings.assessment_services import (
    generate_candidate_assessment,
    update_candidate_assessment,
)
from gradings.models import (
    CandidateAssessment,
    CandidateAssessmentItem,
    CandidateOutcome,
    GradingCandidate,
    GradingSession,
)
from gradings.outcome_services import (
    finalise_candidate_outcome,
    propose_for_candidate,
)
from gradings.services import (
    apply_candidate_update,
    build_candidate,
    transition_grading_session,
)
from kukgrade.testing import results
from ranks.models import Rank
from students.models import Student


def user(email: str = "grading-user@example.com", **overrides: Any) -> User:
    return User.objects.create_user(email=email, **overrides)


def rank(code: str) -> Rank:
    return Rank.objects.get(code=code)


_creator_counter = itertools.count()


def grading_session(**overrides: object) -> GradingSession:
    status = cast(str, overrides.pop("status", GradingSession.Status.DRAFT))
    data: dict[str, object] = {
        "title": "March 2027 Riverside Grading",
        "grading_date": date(2027, 3, 20),
    }
    if "created_by" not in overrides:
        data["created_by"] = user(f"creator-{next(_creator_counter)}@example.com")
    data.update(overrides)
    session = GradingSession.objects.create(**data)
    if status != GradingSession.Status.DRAFT:
        GradingSession.objects.filter(pk=session.pk).update(status=status)
        session.refresh_from_db()
    return session


def student(**overrides: object) -> Student:
    number = Student.objects.count() + 1
    data: dict[str, object] = {
        "first_name": "Alex",
        "last_name": "Kim",
        "date_of_birth": date(2017, 3, 20),
        "current_rank": rank("WHITE"),
    }
    data.update(overrides)
    # A black belt rank holds a black belt ID; every other a student ID.
    black_belt = cast(Rank, data["current_rank"]).category == Rank.Category.BLACK_BELT
    data.setdefault(
        "wksa_id",
        f"A-{number:05d}" if black_belt else f"123-4-{number:03d}",
    )
    return Student.objects.create(**data)


def candidate(**overrides: object) -> GradingCandidate:
    session = overrides.pop("session", None) or grading_session()
    candidate_student = overrides.pop("student", None) or student()
    testing_for_rank = overrides.pop("testing_for_rank", rank("YELLOW_STRIPE"))
    status = overrides.pop("status", GradingCandidate.Status.REGISTERED)
    built = build_candidate(
        session=cast(GradingSession, session),
        student=cast(Student, candidate_student),
        testing_for_rank=cast(Rank, testing_for_rank),
        notes=cast(str, overrides.pop("notes", "")),
    )
    for key, value in overrides.items():
        setattr(built, key, value)
    built.save()
    if status == GradingCandidate.Status.WITHDRAWN:
        built = apply_candidate_update(
            built,
            status=GradingCandidate.Status.WITHDRAWN,
            withdrawal_reason=GradingCandidate.WithdrawalReason.ABSENT,
            actor=user(f"withdrawer-{built.pk}@example.com"),
        )
    return built


def earlier_double_registration(**overrides: object) -> GradingCandidate:
    """A second unsettled registration of one student.

    Registering one is refused since the 2026-10-18 one-grading-at-a-time
    rule; this builds the data a database from before it may still hold.
    """
    with patch("gradings.services.validate_no_unsettled_registration"):
        return candidate(**overrides)


def assessment(**overrides: object) -> CandidateAssessment:
    built_candidate = cast(
        GradingCandidate, overrides.pop("candidate", None) or candidate()
    )
    generated_by = cast(
        User,
        overrides.pop(
            "generated_by",
            user(
                f"generator-{User.objects.count()}-"
                f"{CandidateAssessment.objects.count()}@example.com"
            ),
        ),
    )
    # A status is reached through the services, as in the app; anything else
    # is refused rather than silently dropped, which left tests that asked
    # for an IN_PROGRESS assessment testing a NOT_STARTED one.
    status = overrides.pop("status", CandidateAssessment.Status.NOT_STARTED)
    if overrides:
        raise TypeError(f"assessment() does not set {sorted(overrides)}")
    generated = generate_candidate_assessment(built_candidate, generated_by)
    if status == CandidateAssessment.Status.IN_PROGRESS:
        return start_assessment(generated)
    if status == CandidateAssessment.Status.COMPLETED:
        return complete_assessment(generated)
    return generated


def start_assessment(assessment: CandidateAssessment) -> CandidateAssessment:
    return update_candidate_assessment(
        assessment,
        status=CandidateAssessment.Status.IN_PROGRESS,
    )


def complete_assessment(
    assessment: CandidateAssessment,
    assessor: User | None = None,
) -> CandidateAssessment:
    assessment.refresh_from_db()
    if assessment.status == CandidateAssessment.Status.NOT_STARTED:
        assessment = start_assessment(assessment)
    assessment.items.filter(required=True).update(
        result=CandidateAssessmentItem.Result.MET,
        assessor=assessor or user(f"bulk-assessor-{assessment.pk}@example.com"),
        assessed_at=timezone.now(),
    )
    return update_candidate_assessment(
        assessment,
        status=CandidateAssessment.Status.COMPLETED,
    )


def master(email: str = "master@example.com") -> User:
    finaliser = user(email)
    grant_permission(finaliser, FINAL_GRADING_DECISION_PERMISSION)
    return finaliser


def promoter(email: str = "promoter@example.com") -> User:
    promotion_user = user(email)
    grant_permission(promotion_user, PROMOTE_STUDENT_PERMISSION)
    return promotion_user


def finalised_outcome(
    built: GradingCandidate,
    *,
    proposed: str = CandidateOutcome.Outcome.PASS,
    final: str = CandidateOutcome.Outcome.PASS,
    conditional_requirements: str = "",
) -> CandidateOutcome:
    suffix = f"{built.pk}-{CandidateOutcome.objects.count()}"
    proposed_outcome = propose_for_candidate(
        built,
        proposed,
        "Ready for final decision.",
        user(f"proposer-{suffix}@example.com"),
    )
    return finalise_candidate_outcome(
        proposed_outcome,
        final,
        "Final decision recorded.",
        conditional_requirements,
        master(f"master-{suffix}@example.com"),
    )


def auth_client(email: str = "grading-api@example.com", **overrides: Any) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user(email, **overrides))
    return client


def served(client: APIClient, item: CandidateAssessmentItem) -> dict[str, Any]:
    """The item as `client` is served it (items are read through the list)."""
    listed = client.get(
        f"/api/gradings/assessment-items/?assessment={item.assessment_id}"
    )
    [row] = [r for r in results(listed) if r["id"] == item.pk]
    return dict(row)


def admin_request(email: str = "grading-admin@example.com") -> HttpRequest:
    request = RequestFactory().post("/admin/gradings/gradingsession/")
    request.user = user(email)
    return cast(HttpRequest, request)


def locked_completed_candidate() -> tuple[GradingCandidate, CandidateAssessment]:
    session = grading_session(status=GradingSession.Status.OPEN)
    built = candidate(session=session)
    generated = assessment(candidate=built)
    start_assessment(generated)
    complete_assessment(generated)
    transition_grading_session(session, GradingSession.Status.LOCKED)
    built.refresh_from_db()
    generated.refresh_from_db()
    return built, generated


def override_master(email: str) -> User:
    actor = user(email)
    actor.user_permissions.add(
        Permission.objects.get(
            codename="can_override_locked_session",
            content_type=ContentType.objects.get_for_model(GradingSession),
        ),
    )
    return User.objects.get(pk=actor.pk)


def locked_session_with_undecided_candidate() -> tuple[
    GradingSession, GradingCandidate
]:
    # Graded but with no decision yet - the only state a candidate can be in
    # once a session locks, since locking requires every assessment complete.
    built, _ = locked_completed_candidate()
    return GradingSession.objects.get(pk=built.session_id), built


def staff(email: str, **overrides: Any) -> User:
    """A staff account with a name and, unless an administrator, a rank, so
    a record names them as "KSN Jane Smith"."""
    administrator = overrides.get("role") == User.Role.ADMINISTRATOR
    return user(
        email,
        first_name=overrides.pop("first_name", "Jane"),
        last_name=overrides.pop("last_name", "Smith"),
        rank=overrides.pop("rank", None if administrator else rank("KSN")),
        **overrides,
    )


def client_for(account: User) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=account)
    return client


def sealed(
    session: GradingSession,
    *,
    first_name: str = "Priya",
    last_name: str = "Nair",
    held: str = "WHITE",
    testing_for: str = "YELLOW_STRIPE",
) -> GradingCandidate:
    """A candidate whose assessment is sealed, in an open session."""
    built = candidate(
        session=session,
        student=student(
            first_name=first_name, last_name=last_name, current_rank=rank(held)
        ),
        testing_for_rank=rank(testing_for),
    )
    complete_assessment(assessment(candidate=built), staff(f"marker-{built.pk}@x.org"))
    built.refresh_from_db()
    return built


def pdf_pages(content: bytes) -> list[str]:
    """Each page's text, read back out of a PDF."""
    return [page.extract_text() for page in PdfReader(io.BytesIO(content)).pages]


def pdf_text(content: bytes) -> str:
    """A PDF's words, however its lines happened to wrap."""
    return " ".join(" ".join(pdf_pages(content)).split())
