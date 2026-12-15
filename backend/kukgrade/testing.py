"""Test helpers shared across apps.

Every list endpoint returns a page envelope, so tests unwrap through `page`
and `results` rather than indexing the response directly. Keeping it in one
place means a future change to the envelope updates one function, not every
test. `interleave` forces the schedule a cross-operation race test needs.
"""

from __future__ import annotations

import ast
import functools
import pkgutil
import threading
import time
from collections.abc import Callable, Iterator
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Any, NamedTuple
from unittest.mock import patch

from django.db import connection, models

from kukgrade import kept

# Test-client responses are annotated as Any: the object returned by
# APIClient is Django's monkey-patched WSGI response, which gains .json()
# from the test client rather than from DRF's Response, and django-stubs
# exposes no public type for it.


def migrate_to_latest() -> None:
    """Forward to the newest migration of every app: a migration's own test
    goes back to before it, and the tests run next on the same worker need
    every column there is now, not only those its migration made."""
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def page(response: Any) -> dict[str, Any]:
    """Return the full page envelope, asserting its shape."""
    payload: dict[str, Any] = response.json()
    assert set(payload) == {"count", "next", "previous", "results"}, payload
    return payload


def results(response: Any) -> list[Any]:
    """Return just the rows from a paginated list response."""
    rows: list[Any] = page(response)["results"]
    return rows


def _waiting_on_lock(backend_pid: int | None) -> bool:
    if backend_pid is None:
        return False
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s",
            [backend_pid],
        )
        row = cursor.fetchone()
    return row is not None and row[0] == "Lock"


def interleave(
    first: Callable[[], object],
    second: Callable[[], object],
    *,
    pause_first_at: str,
) -> tuple[object | BaseException, object | BaseException]:
    """Force the one schedule a cross-operation race needs.

    `first` runs until it calls `pause_first_at` - the audit `record()` its
    service calls after taking its locks, reading what it validates and
    writing its change, but before it commits - and is held there. `second`
    then starts. `first` is released once `second` has either finished or is
    seen waiting on a lock in pg_stat_activity.

    Under the lock protocol `second` has to wait, and then runs against what
    `first` committed. Without it, `second` runs straight through against
    the state `first` is about to change - the interleaving each test below
    asserts can no longer happen. The hold is an Event and the poll only
    observes whether `second` is blocked yet: no sleep decides the order.
    """
    real = pkgutil.resolve_name(pause_first_at)
    reached = threading.Event()
    release = threading.Event()
    results: list[object | BaseException] = [None, None]
    second_backend: list[int] = []
    threads: list[threading.Thread] = []

    def pausing(*args: object, **kwargs: object) -> object:
        if threading.current_thread() is threads[0] and not reached.is_set():
            reached.set()
            if not release.wait(timeout=15):
                raise TimeoutError(f"{pause_first_at} was never released")
        return real(*args, **kwargs)

    def run(index: int, target: Callable[[], object]) -> None:
        try:
            if index == 1:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    row = cursor.fetchone()
                    assert row is not None
                    second_backend.append(row[0])
            results[index] = target()
        except BaseException as exc:
            results[index] = exc
        finally:
            connection.close()

    threads.append(threading.Thread(target=run, args=(0, first)))
    threads.append(threading.Thread(target=run, args=(1, second)))
    with patch(pause_first_at, side_effect=pausing):
        threads[0].start()
        while not reached.wait(timeout=0.01):
            if not threads[0].is_alive():
                break
        assert reached.is_set(), f"never reached {pause_first_at}: {results[0]!r}"
        threads[1].start()
        deadline = time.monotonic() + 15
        while (
            threads[1].is_alive()
            and not _waiting_on_lock(second_backend[0] if second_backend else None)
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        release.set()
        for thread in threads:
            thread.join(timeout=20)
    assert not any(thread.is_alive() for thread in threads), "a thread never finished"
    return results[0], results[1]


def render_admin_pages(settings: Any) -> None:
    """Serve admin pages in a test: the network app does not mount the admin
    (kukgrade.urls_admin does). Call with pytest's `settings` fixture."""
    settings.ROOT_URLCONF = "kukgrade.urls_admin"


def arrange(queryset: models.QuerySet[Any], **fields: Any) -> None:
    """Put kept rows into the state a test needs, which the services would
    have made another way (an optional requirement) or never make (to prove
    a later check refuses it). It passes every refusal on the model, so it is
    for tests only; the allowlist test (kukgrade/test_kept.py) refuses it
    anywhere else."""
    kept.bypass_update(queryset, reason="A test arranges the state it needs.", **fields)


# --------------------------------------------------------------------------
# Reading the code: what the build guards scan
# --------------------------------------------------------------------------

BACKEND = Path(__file__).resolve().parent.parent


@functools.cache
def _app_module_paths() -> tuple[Path, ...]:
    found = []
    for path in BACKEND.rglob("*.py"):
        parts = path.relative_to(BACKEND).parts
        if parts[0] in {".venv", "node_modules"} or "migrations" in parts:
            continue
        if path.name.startswith("test") or path.name in {"testing.py", "conftest.py"}:
            continue
        found.append(path)
    return tuple(found)


def app_modules() -> Iterator[Path]:
    """Every module of the app's own code: not migrations, tests or test helpers."""
    yield from _app_module_paths()


def relative(path: Path) -> str:
    return path.relative_to(BACKEND).as_posix()


def is_service_module(path: Path) -> bool:
    return path.name == "services.py" or path.name.endswith("_services.py")


class WriteCall(NamedTuple):
    line: int
    scope: str
    call: str


# A write whatever the receiver.
_ALWAYS_WRITES = {
    "save",
    "delete",
    "bulk_create",
    "bulk_update",
    "get_or_create",
    "update_or_create",
}
# A write only on a manager or a queryset: a dict has `update` too.
_MANAGER_WRITES = {"create", "update", "add", "set", "remove", "clear"}
_QUERYSET_STEPS = {
    "filter",
    "exclude",
    "all",
    "select_for_update",
    "select_related",
    "prefetch_related",
    "order_by",
    "only",
    "defer",
    "annotate",
    "using",
    "get_queryset",
}


@functools.cache
def _model_names() -> tuple[set[str], set[str]]:
    """The names of every class whose own save or delete writes (models,
    abstract ones too, querysets and managers), and every manager attribute a
    model instance has: `objects` and its related managers."""
    from django.apps import apps

    def subclasses(cls: type) -> Iterator[type]:
        sub: type
        for sub in cls.__subclasses__():
            yield sub
            yield from subclasses(sub)

    bases: tuple[type, ...] = (models.Model, models.QuerySet, models.Manager)
    classes = {base.__name__ for base in bases} | {
        cls.__name__ for base in bases for cls in subclasses(base)
    }
    managers = {"objects", "_default_manager", "_base_manager"}
    for model in apps.get_models():
        for field in model._meta.get_fields():
            if field.one_to_many or field.many_to_many:
                accessor = getattr(field, "get_accessor_name", None)
                managers.add(accessor() if accessor else field.name)
    return classes, managers


def _on_a_manager(node: ast.expr, managers: set[str], held: AbstractSet[str]) -> bool:
    """Whether `node` is a manager or queryset: reached through one, or a
    local name (`held`) the function set from one."""
    while True:
        if isinstance(node, ast.Name):
            return node.id in held
        if isinstance(node, ast.Attribute):
            if node.attr in managers:
                return True
            node = node.value
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in _QUERYSET_STEPS:
                return True
            node = func
        else:
            return False


def model_write_calls(path: Path) -> list[WriteCall]:
    """Every call in `path` that writes a record, with the function or method
    it is in. `super().save()` counts only in a model, queryset or manager class.

    shortcut: a queryset passed in as an argument, an aliased method
    (`make = Thing.objects.create`) and a write handed over as a callback are
    not followed; follow them if one is ever found."""
    classes, managers = _model_names()
    found: list[WriteCall] = []

    def held_in(function: ast.AST) -> set[str]:
        return {
            target.id
            for assign in ast.walk(function)
            if isinstance(assign, ast.Assign)
            and _on_a_manager(assign.value, managers, set())
            for target in assign.targets
            if isinstance(target, ast.Name)
        }

    def visit(
        node: ast.AST,
        scope: list[str],
        in_model: bool,
        held: frozenset[str] = frozenset(),
    ) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                is_model = any(
                    # A generic base, QuerySet["Thing"], is named by its value.
                    ast.unparse(
                        base.value if isinstance(base, ast.Subscript) else base
                    ).rsplit(".", 1)[-1]
                    in classes
                    for base in child.bases
                )
                visit(child, [*scope, child.name], is_model)
                continue
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                inner = held | held_in(child)
                visit(child, [*scope, child.name], in_model, inner)
                continue
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                name = child.func.attr
                receiver = child.func.value
                on_super = (
                    isinstance(receiver, ast.Call)
                    and isinstance(receiver.func, ast.Name)
                    and receiver.func.id == "super"
                )
                if (name in _ALWAYS_WRITES and (in_model or not on_super)) or (
                    name in _MANAGER_WRITES and _on_a_manager(receiver, managers, held)
                ):
                    found.append(
                        WriteCall(
                            child.lineno,
                            ".".join(scope) or "<module>",
                            ast.unparse(child.func),
                        ),
                    )
            visit(child, scope, in_model, held)

    visit(ast.parse(path.read_text()), [], in_model=False)
    return sorted(found)


def _constants(node: ast.AST) -> Iterator[ast.Constant]:
    """The string constants in `node`, but not a subscript's key."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node
    for name, child in ast.iter_fields(node):
        if isinstance(node, ast.Subscript) and name == "slice":
            continue
        for each in child if isinstance(child, list) else [child]:
            if isinstance(each, ast.AST):
                yield from _constants(each)


def _a_code(value: str) -> bool:
    return value == value.upper() and any(letter.isalpha() for letter in value)


def choice_literals(
    path: Path,
    *,
    values: set[str],
    choice_fields: set[str],
) -> list[tuple[int, str]]:
    """Every choice value in `path` written out where it acts as a choice: in
    a comparison (a code in capitals, or any value set against a choices
    field, `x.kind == "intro"`), or given to a choices field by keyword
    (`status=`, `status__in=`, `old__status=`)."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Compare):
            operands = [node.left, *node.comparators]
            against_a_field = any(
                isinstance(operand, ast.Attribute) and operand.attr in choice_fields
                for operand in operands
            )
            found += [
                (constant.lineno, constant.value)
                for operand in operands
                for constant in _constants(operand)
                if constant.value in values
                and (_a_code(constant.value) or against_a_field)
            ]
        elif (
            isinstance(node, ast.keyword)
            and node.arg
            and set(node.arg.split("__")) & choice_fields
        ):
            found += [
                (constant.lineno, constant.value)
                for constant in _constants(node.value)
                if constant.value in values
            ]
    return sorted(found)
