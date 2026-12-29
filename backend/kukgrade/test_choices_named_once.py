"""Choices and messages are written once (build guard G3).

A choice is named through its class (`GradingSession.Status.LOCKED`), never
by its stored value written out, outside the module that defines it; and each
error message a person reads is written in one place, so a change of wording
or of a value reaches every use.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from django.apps import apps
from django.db.models import TextChoices

from kukgrade.testing import app_modules, choice_literals, relative

SAMPLE = """
def f(session, entry, table, chosen):
    if session.status == "LOCKED":
        pass
    Thing.objects.filter(status__in=["OPEN"])
    if entry["name"] in chosen:
        pass
    table.setStyle(hAlign="LEFT")
    ROSTER = (("Leo", "WHITE"),)
"""


def test_the_scanner_finds_a_choice_written_out_where_it_acts_as_one(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sample.py"
    path.write_text(SAMPLE)

    found = choice_literals(
        path,
        values={"LOCKED", "OPEN", "LEFT", "WHITE", "name"},
        choice_fields={"status", "belt_colour"},
    )

    assert [value for _line, value in found] == ["LOCKED", "OPEN"]


def defined(body: list[ast.stmt], outer: tuple[str, ...]) -> Iterator[str]:
    for node in body:
        if isinstance(node, ast.ClassDef):
            if any(ast.unparse(b).endswith("TextChoices") for b in node.bases):
                yield ".".join((*outer, node.name))
            yield from defined(node.body, (*outer, node.name))


def _project_choices() -> Iterator[type[TextChoices]]:
    """Every choice class the code defines, found by reading the code: a
    class is listed whether or not anything has imported it yet."""
    for path in app_modules():
        names = list(defined(ast.parse(path.read_text()).body, ()))
        if not names:
            continue
        module = importlib.import_module(relative(path)[:-3].replace("/", "."))
        for name in names:
            found: Any = module
            for part in name.split("."):
                found = getattr(found, part)
            yield found


def test_every_choice_class_is_seen_whatever_was_imported_first() -> None:
    names = {choices.__qualname__ for choices in _project_choices()}

    assert {"ImportStep", "Tone", "GradingSessionStatus"} <= names


def test_each_choice_is_written_out_only_where_it_is_defined() -> None:
    homes: dict[str, set[Path]] = {}
    for choices in _project_choices():
        for value in choices.values:
            homes.setdefault(value, set()).add(Path(inspect.getfile(choices)).resolve())
    choice_fields = {
        field.name
        for model in apps.get_models()
        for field in model._meta.get_fields()
        if getattr(field, "choices", None)
    }

    written_out = [
        f"{relative(path)}:{line} {value!r}"
        for path in app_modules()
        for line, value in choice_literals(
            path, values=set(homes), choice_fields=choice_fields
        )
        if path.resolve() not in homes[value]
    ]
    assert homes, "no choice class found: the scan is reading nothing"
    assert written_out == []


# The errors a person reads, from Django and DRF.
ERRORS = {
    "ValidationError",
    "PermissionDenied",
    "NotFound",
    "ParseError",
    "Http404",
    "APIException",
}


def _text(node: ast.expr) -> str | None:
    """A message as written: an f-string's values read as {}."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(part.value) if isinstance(part, ast.Constant) else "{}"
            for part in node.values
        )
    return None


def _holding_messages(tree: ast.Module) -> Iterator[ast.AST]:
    """Where messages are written: an error's arguments, and a module-level
    string constant (`OTHER_REASON_MESSAGE = "..."`) an error is given later."""
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and all(isinstance(t, ast.Name) and t.id.isupper() for t in node.targets)
            and _text(node.value) is not None
        ):
            yield node.value
    for call in ast.walk(tree):
        if (
            isinstance(call, ast.Call)
            and ast.unparse(call.func).rsplit(".", 1)[-1] in ERRORS
        ):
            yield call


def _whole_strings(holders: Iterable[ast.AST]) -> list[tuple[int, str]]:
    """Each whole string with a space in it (a field name such as "reason"
    is not a message) under `holders`, each once."""
    seen: set[int] = set()
    found: list[tuple[int, str]] = []
    for holder in holders:
        for node in ast.walk(holder):
            if not isinstance(node, ast.expr) or id(node) in seen:
                continue
            text = _text(node)
            if text and " " in text and len(re.findall(r"[A-Za-z]+", text)) > 1:
                # An f-string's parts are not messages of their own.
                seen.update(id(part) for part in ast.walk(node))
                found.append((node.lineno, text))
    return sorted(found)


def messages(path: Path) -> list[tuple[int, str]]:
    """Every message `path` writes for a person to read."""
    return _whole_strings(_holding_messages(ast.parse(path.read_text())))


def strings(path: Path) -> list[tuple[int, str]]:
    """Every whole string in `path`, wherever it is written."""
    return _whole_strings([ast.parse(path.read_text())])


MESSAGES = """
def f(other, rank):
    raise ValidationError(
        {"student": [ValidationError(f"Already in '{other.title}' for now.")]}
    )
    raise ValidationError({"rank": [f"No syllabus for {rank} yet."]})
    raise ValidationError({"reason": ["Say why."]})

OTHER_MESSAGE = "Say what the other reason is."
"""


def test_the_scanner_reads_each_message_whole_and_once(tmp_path: Path) -> None:
    path = tmp_path / "sample.py"
    path.write_text(MESSAGES)

    assert [text for _line, text in messages(path)] == [
        "Already in '{}' for now.",
        "No syllabus for {} yet.",
        "Say why.",
        "Say what the other reason is.",
    ]


def test_each_error_message_is_written_once() -> None:
    modules = list(app_modules())
    said = {text for path in modules for _line, text in messages(path)}
    # A message copied anywhere counts, not only into another error: into a
    # list of errors built up, say.
    places: dict[str, list[str]] = {}
    for path in modules:
        for line, text in strings(path):
            if text in said:
                places.setdefault(text, []).append(f"{relative(path)}:{line}")
    assert {text: where for text, where in places.items() if len(where) > 1} == {}
