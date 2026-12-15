"""Every write goes through a service (build guard G1).

A record changes only in a service module (`services.py` or `*_services.py`,
any app), where its rules and its audit event live. Anything else that writes
is listed below with its reason; a new write elsewhere fails the build.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

from django.contrib import admin
from rest_framework import mixins

from accounts.test_permission_matrix import routed_viewsets
from kukgrade.admin_mixins import ViewOnlyAdmin
from kukgrade.testing import (
    app_modules,
    is_service_module,
    model_write_calls,
    relative,
)

SAMPLE = """
from django.db import models

class Thing(models.Model):
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

class ThingQuerySet(models.QuerySet["Thing"]):
    def delete(self):
        return super().delete()

class Canvas(Base):
    def save(self):
        super().save()

def writes(outcome, payload):
    payload.update({"a": 1})
    Thing.objects.create()
    Thing.objects.filter(pk=1).update(name="x")
    outcome.proposals.create()
    outcome.save()

def through_a_name(self, chosen):
    found = Thing.objects.filter(pk__in=chosen)
    found.update(name="x")
    self.get_queryset().update(name="y")
    Thing._default_manager.create()
    chosen.update({"a": 1})
"""


def test_the_scanner_tells_record_writes_from_other_calls(tmp_path: Path) -> None:
    path = tmp_path / "sample.py"
    path.write_text(SAMPLE)

    assert [(call.scope, call.call) for call in model_write_calls(path)] == [
        ("Thing.save", "super().save"),
        ("ThingQuerySet.delete", "super().delete"),
        ("writes", "Thing.objects.create"),
        ("writes", "Thing.objects.filter(pk=1).update"),
        ("writes", "outcome.proposals.create"),
        ("writes", "outcome.save"),
        ("through_a_name", "found.update"),
        ("through_a_name", "self.get_queryset().update"),
        ("through_a_name", "Thing._default_manager.create"),
    ]


# A write outside a service module, by "path:scope", and why it is not in one.
CHECKS_ITSELF = "the model's own save: checks the row, then writes it"
ALLOWED = {
    "accounts/groups.py:apply_role_group": (
        "a user's role group follows their role, set when the user is saved"
    ),
    "accounts/groups.py:sync_role_groups": (
        "the role groups' permissions, set from code on every migrate"
    ),
    "accounts/models.py:User.save": "the model's own save: tidies the email address",
    "accounts/models.py:UserManager.create_user": (
        "Django's way to make a user, which createsuperuser and the services call"
    ),
    "accounts/setup.py:complete_setup": (
        "first-run setup, before any account exists: uses its code once"
    ),
    "accounts/setup.py:issue_setup_code": "first-run setup: one code at a time",
    "audit/recording.py:record": "the audit event itself",
    "audit/recording.py:record_many": "the audit events themselves",
    "data_imports/models.py:ImportBatch.save": CHECKS_ITSELF,
    "gradings/legacy_people.py:assign_people": (
        "groups imported records into people, inside the legacy service that "
        "saved them and records the event"
    ),
    "gradings/legacy_people.py:refresh_people": (
        "the same grouping, after a legacy service moves records"
    ),
    "gradings/models.py:CandidateAssessment.save": CHECKS_ITSELF,
    "gradings/models.py:CandidateAssessmentItem.save": CHECKS_ITSELF,
    "gradings/models.py:GradingCandidate.delete": (
        "the model's own delete: refuses a candidate that must be kept"
    ),
    "gradings/models.py:GradingCandidate.save": CHECKS_ITSELF,
    "gradings/models.py:GradingCandidateQuerySet.delete": (
        "a bulk delete refuses a candidate that must be kept, as one delete does"
    ),
    "gradings/models.py:GradingSession.delete": (
        "the model's own delete: refuses a session that must be kept"
    ),
    "gradings/models.py:GradingSession.save": CHECKS_ITSELF,
    "gradings/models.py:GradingSessionQuerySet.delete": (
        "a bulk delete refuses a session that must be kept, as one delete does"
    ),
    "ranks/models.py:Rank.save": CHECKS_ITSELF,
    "students/models.py:Student.save": CHECKS_ITSELF,
    "syllabus/models.py:SyllabusItem.save": CHECKS_ITSELF,
    "syllabus/models.py:SyllabusRequirement.save": CHECKS_ITSELF,
}
# Modules that write by design: the kept-records bypass, and the demo club,
# made up and rebuilt in demo mode only.
EXEMPT = {"kukgrade/kept.py", "demo/seed.py", "demo/reset.py"}


def _writes_outside_services() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in app_modules():
        where = relative(path)
        if is_service_module(path) or where in EXEMPT:
            continue
        for call in model_write_calls(path):
            found.setdefault(f"{where}:{call.scope}", []).append(
                f"line {call.line}: {call.call}",
            )
    return found


def test_every_write_goes_through_a_service() -> None:
    found = _writes_outside_services()
    unexplained = {where: found[where] for where in found.keys() - ALLOWED.keys()}
    assert unexplained == {}


def test_every_allowed_write_is_still_there() -> None:
    assert sorted(set(ALLOWED) - set(_writes_outside_services())) == []


# --------------------------------------------------------------------------
# The writes our code never spells out: Django admin and DRF's own saves
# --------------------------------------------------------------------------


def test_every_admin_page_is_view_only_but_the_accounts_page() -> None:
    writable = {
        model._meta.label
        for model, model_admin in admin.site._registry.items()
        if not isinstance(model_admin, ViewOnlyAdmin)
    }
    # The way back in when nobody can sign in; its forms call the accounts
    # services (accounts/admin.py).
    assert writable == {"accounts.User"}


_DRF_WRITES = (
    (mixins.CreateModelMixin, "create", "perform_create"),
    (mixins.UpdateModelMixin, "update", "perform_update"),
    (mixins.DestroyModelMixin, "destroy", "perform_destroy"),
)


def _drf_saves(viewset: Any, mixin: Any, action: str, perform: str) -> bool:
    if getattr(viewset, perform) is not getattr(mixin, perform):
        return False
    handler = getattr(viewset, action)
    if handler is getattr(mixin, action):
        return True
    source = inspect.getsource(handler)
    return f"super().{action}(" in source or f"self.{perform}(" in source


def test_no_api_write_is_left_to_drf() -> None:
    # A viewset that mixes in DRF's create, update or destroy overrides the
    # step that writes, so DRF never saves a serializer or deletes a row itself.
    left = [
        f"{name}.{action}"
        for name, viewset in routed_viewsets()
        for mixin, action, perform in _DRF_WRITES
        if issubclass(viewset, mixin) and _drf_saves(viewset, mixin, action, perform)
    ]
    assert left == []
