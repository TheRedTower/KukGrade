# Architecture

KukGrade is a **modular monolith**: one Django/DRF backend, one React frontend and
one PostgreSQL database, shipped as a single container. There are no microservices
and no background worker; one will be added only when something genuinely has to run
asynchronously.

```mermaid
flowchart LR
    U[Browser] -- HTTPS --> C
    subgraph C [One container]
        direction LR
        F[React + TypeScript<br/>built static files] --- B[Django + DRF API<br/>Gunicorn]
        B --- D[(PostgreSQL 17)]
    end
```

<!-- prettier-ignore -->
| Layer | Technology |
| --- | --- |
| Backend | Python 3.14, Django 5.2 (LTS), Django REST Framework, drf-spectacular, ReportLab (the PDFs), django-pgtrigger (the kept records' database triggers) |
| Frontend | React 19, TypeScript, Vite, React Router, TanStack Query, openapi-fetch, plain CSS on design tokens, one shipped typeface (Pretendard) |
| Database | PostgreSQL 17 |
| Testing | pytest (pypdf to read the PDFs), Vitest and React Testing Library; Playwright for the width check (dev only) |
| Quality | Ruff, mypy, ESLint, Stylelint, Prettier, GitHub Actions |
| Packaging | One multi-stage `Dockerfile`; WhiteNoise serves the built frontend |

## Repository layout

```
backend/    Django project and apps (API, domain rules, tests)
frontend/   React app (screens, components, generated API types)
deploy/     Docker Compose files for running the image anywhere
docs/       This documentation
Dockerfile  The production image
```

## Backend apps

<!-- prettier-ignore -->
| App | Owns |
| --- | --- |
| `kukgrade` | Settings, routing, the error envelope, pagination, query filters, serving the frontend |
| `accounts` | Email-first staff users, role groups, per-user authority permissions, password policy, first-administrator setup |
| `audit` | The append-only `AuditEvent` log and the single `record()` function that writes it |
| `ranks` | The seeded rank catalogue |
| `students` | Students, status, WKSA IDs, rank and grading history |
| `syllabus` | Syllabus items, per-rank and age-band requirements, and the cumulative resolver |
| `gradings` | Sessions, candidates, assessment snapshots, outcomes, promotions, imported legacy records, the PDF exports (`gradings/exports/`) |
| `data_imports` | Import batches and stored rows; roster import and the historical workbook adapter |
| `about` | What is running and on what terms: the project's own facts (`project.py`), its documents read from the repository's files, the Kuk Sool Won pledge, and the credits written when an image is built |
| `health` | Liveness and database checks used by the container health check |

## Principles

**The backend is the authority.** Permission checks, grading rules and syllabus
rules live in the backend and are exposed through the API. The frontend reflects
what the server says is allowed (for example, a candidate carries `can_be_moved`, and an
assessment `marks_open`), and never hard-codes or re-derives a rule. Which syllabus a
grading covers has one resolver, `syllabus.services.effective_syllabus_requirements`: the
cumulative requirements through the testing rank for the candidate's age band, used by the
syllabus screen, assessment generation and the PDF sheets.

**Services own every state change.** Each app has a `services.py` that validates a
change, writes it in a transaction, and records its audit event in that same
transaction. The view calls the service: a serializer reads and checks the request
and never saves (`kukgrade.serializers.ModelSerializer` refuses to), and the view hands
what it checked to the service with the acting user, so a change is validated and
audited the same way every time. Every viewset is a `KukGradeViewSet`
(`kukgrade/viewsets.py`): no PUT, so an edit is a PATCH of what changes; a delete goes
through the app's own delete service; and every bulk action has one shape (`run_bulk`). The Django admin does not write grading or student
data at all: it shows it, and recovers accounts. `kukgrade/test_writes_through_services.py`
checks all of this by reading the code: a write it finds anywhere else, an admin page that
can change a record, or an API write left to DRF fails the build, unless it is listed there
with its reason. `gradings/test_closed_states.py` calls each service that writes in every
closed state of what it writes (a locked, decided, completed or archived grading; a Left or
deleted student).

**Models refuse the worst mistakes themselves.** Deletion rules, and the immutability of
finalised outcomes, promotions, audit events and imported source text, are enforced in the
models and their querysets, so they hold from a shell or a bulk query, not only through
the API. Workflow rules are different: what a grading session may become (it starts in
draft and moves only through `transition_grading_session`), when its date may change, and
who may be registered for it, when a registration may change, move or be reinstated, and how
an outcome moves from proposed to final, are enforced by the services, under the session's lock, in one place. The database still
refuses an invalid status; a registration is always the same student's, and a final decision
never changes.

**Permissions fail closed.** Every API viewset declares a `permission_map` per action;
an action that is not declared is denied. Checking that map is the project's default
permission class, so a new viewset cannot skip it. A view that is not a viewset has no
actions to map, so it is refused to everyone until it names its own permission classes,
as sign-in, the health check and the About pages do. A Master action lists its authority in the same entry
(`finalise` needs `can_make_final_grading_decision`), so each action's whole rule is in one
place and the permission tests see all of it. The two gates applied to every request (a required password
change, and the demo's closed changes) are decided on the resolved view's name, never
its path (`kukgrade/middleware.py`). Django permissions are the authority; the
`role` field is only a label that decides group membership.

**History is reproducible.** Generating an assessment copies every requirement's text
into immutable per-candidate rows, so editing the syllabus later cannot change a past
grading. Promotions, finalised outcomes, item comments (but for their author rewording one
while the candidate is being marked), mark changes and audit events
are immutable, by one guard (`kukgrade/kept.py`); imported records are voided, never
deleted. The database holds the same line with triggers (django-pgtrigger), so raw SQL,
`psql` or a later migration is refused too. It also keeps what a final decision rests on:
an assessment item's copy of the syllabus never changes, and once a candidate's final
decision is recorded their registration, assessment, every mark and its comments and
changes are refused a change, a delete or an addition (`gradings.models.kept_once_decided`);
only an item's link back to the live syllabus may clear, when that syllabus goes. A finished import (imported, cancelled or
expired) stays as it ended. Emptying a table with `TRUNCATE` is left to its owner: it is
how Django resets a test database. The few services that change a kept row on
purpose (such as removing the proposals with their assessment or session, the demo's
reset) go through `kept.bypass_update`, `kept.bypass_delete` or `kept.bypassing` with
their reason, and a test keeps the list of modules allowed to.

**Marks are logged, never rewritten.** An item is Met or Not met; a category's result is
worked out from its items and never stored. Free text on an item is a log of
comments (`AssessmentItemComment`), each keeping its author and time, holding shortfalls and
positive observations alike; its author may reword one (`edited_at`) only while the session
is open and the assessment in progress, which the database holds too (`kept.WINDOW`); the assessment's overall observation is
`CandidateAssessment.notes`, and there is no separate praise field. Every change to a mark
after the first carries a written reason in an append-only log
(`AssessmentItemResultChange`), except a quiet change (`quiet`): a person fixing their own
mark (or an unmarked item) while the session is open and the assessment in progress, on an
item no change has needed a reason for (`assessment_services.quiet_change_allowed`, which
the write, the served `reason_required` and the database's `kept.WINDOW` trigger follow).
A quiet change is kept (served in `changes` flagged `quiet`), left out of the item's history
on screens, the record and its PDF, and named by one line in the audit log; there is no reopen. After the session locks only the
authorised Master may change a mark, always with a reason, or add a comment, until that
candidate's final decision; those entries carry `after_lock`.

**One lock protocol.** Concurrent grading writes lock the grading session first, then
any students in ascending id order, and validate only against rows re-read under those
locks (`gradings/locking.py`). Bulk endpoints process each row independently in its own
savepoint and report per-row errors, so one bad row does not block the rest. Imported
history takes the same shape: a student, then the people from the history in ascending id,
then their records. A decision about a person names the `version` it was made on and is
refused once the person has changed since; a deferred database trigger refuses a decided
person whose records do not carry the decision (`gradings/legacy_person_services.py`).

**The schema is the contract.** Every request and response is declared in the backend
and published as `backend/schema.yml` (OpenAPI). The frontend's TypeScript types are
generated from it, and CI fails if either drifts. See [api.md](api.md).

## Frontend

React with React Router and TanStack Query; styling is one stylesheet per feature on
the design tokens in `frontend/src/theme.css` (a warm gold-on-charcoal palette with
light and dark themes). API types are generated into `frontend/src/api/schema.ts`, and
`frontend/src/api.ts` holds the fetch functions. They call one `openapi-fetch` client typed
from those paths, so each call's path, parameters, body and answer are the schema's and
none is written by hand; the client adds the CSRF token and turns the error envelope into
an `ApiError`. Tests stand in for the server with `stubFetch` (`appTestSupport.ts`).
`frontend/src/queryKeys.ts` names every
query and mutation the app keeps (`keys`; a lint rule refuses a key written anywhere else)
and says what to read again after the changes several screens make (`refresh`), so a screen
that changes data and one that shows it agree. A screen never works out a rule from a
status: the server serves it (`can_*`, `marks_open`, `being_marked`), and what a status
means for display (is this item met, is this decision final) is a named helper in
`frontend/src/statusFacts.ts`; a lint rule refuses a status compared with its value
anywhere but there and the badge and label modules. `frontend/src/queries.ts` says how long
reference data is kept: ranks, age bands, the choices and the About pages are read once a
visit, the site settings every five minutes, and records again on every visit. Every screen
is in the one bundle; only the About documents' Markdown reader is loaded on its own.

Two behaviours worth knowing:

- **Sign-in state has four values**, not three: `loading`, `authenticated`, `anonymous`
  and `error`. `anonymous` needs a real answer from the server that nobody is signed in (a 401, or a
  403 with `authentication_required`). A dropped
  connection or a 5xx is `error`, with a retry, so a backend hiccup never signs
  someone out mid-grading. Signing out clears local state only after the server
  confirms. Before it ends the session, it asks screens with unsaved work to save
  (`SIGNING_OUT_EVENT`) and waits, a few seconds at most, for writes marked
  `LANDS_BEFORE_SIGN_OUT` (`frontend/src/pendingWrites.ts`); the final decisions
  board's saves are the ones marked today.
- **API errors** arrive in one envelope and are surfaced as an `ApiError` carrying
  `status`, `code` and per-field `fields`, so domain-rule failures can be shown as a
  message without inspecting individual fields.

## The production image

A multi-stage build compiles the frontend, installs locked Python dependencies and
copies a finished, minimal filesystem into a fresh image. It contains the app,
PostgreSQL 17 and nothing else needed to run or repair it: no tests, documentation,
build tools or package-manager caches. Its first process starts as root only to hand the
data folder to the app's user, then runs the database and the app as an unprivileged user
(UID 10001); started as that user already, as the external-database recipe does, it never
has root and that recipe can be read-only with all capabilities dropped. Base images are
pinned by digest and kept current by Dependabot.

On start, `kukgrade.serve` starts the image's own PostgreSQL (unless `POSTGRES_HOST`
points elsewhere), applies migrations, then starts one Gunicorn worker. The Django admin
site is not mounted on the network app. See [installation.md](installation.md).

## Decisions worth knowing

- **Why one worker?** The rate limits (sign-in, password change, setup, PDF exports and
  import uploads) count in process-local memory. Scaling out needs a shared cache first.
- **Why no SQLite?** A SQLite fallback once existed and could not actually run this
  application, so it was removed rather than half-supported.
- **Why no syllabus versioning?** Copying requirement text into each assessment already
  makes history reproducible. An explicit published-version entity is deferred.
- **Why is "Master" not a role?** The authority to decide, promote and override is
  granted per person, so a school can assign it to one instructor without a third tier
  of role.
