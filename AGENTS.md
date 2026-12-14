# AGENTS.md - KukGrade

KukGrade is the grading app for Kuk Sool Won instructors, administrators and the authorised Master; students never use it. This file routes: the rules and facts live in the files it names.

## Where things live

<!-- prettier-ignore -->
| Path | What it holds |
| --- | --- |
| `backend/` | Django/DRF: one app per domain; `services.py` owns every change; `schema.yml` is the API contract |
| `frontend/` | React/TypeScript; `src/api/schema.ts` is generated from `backend/schema.yml` |
| `docs/` | [docs/README.md](docs/README.md) is the index: features, architecture, development, API, privacy, roadmap |
| `deploy/`, `Dockerfile` | the production image and the compose files that run it |
| `site/` | the project page (Astro) |
| `work/` | the owner's private records (audits, specs, decisions, releases), a separate repo: present only on the owner's machine, entry `work/AGENTS.md` |

## Route by task

Read the docs named, then use the skills (Claude Code skills; another agent follows the docs alone).

<!-- prettier-ignore -->
| Task | Read | Skills, in order |
| --- | --- | --- |
| New feature or behaviour change | [features](docs/features.md), [architecture](docs/architecture.md), [roadmap](docs/roadmap.md) "Needs a decision first", [development](docs/development.md#design-questions) "Design questions" (the spec answers each) | `superpowers:brainstorming`, `superpowers:writing-plans`, then `superpowers:executing-plans` (or `superpowers:subagent-driven-development` for independent tasks) |
| Unfamiliar area of the code | [architecture](docs/architecture.md) | the `feature-dev:code-explorer` agent |
| Writing any code | [development](docs/development.md) (checks, conventions) | `superpowers:test-driven-development` |
| Bug, failing test or flake | the failing test's area in [architecture](docs/architecture.md) | `superpowers:systematic-debugging` |
| API request or response | [api](docs/api.md), `backend/schema.yml` | declare it in the backend, then `make types` |
| Model or migration | [architecture](docs/architecture.md) "History is reproducible" | `superpowers:test-driven-development` |
| Screen, style or wording | [architecture](docs/architecture.md) "Frontend", [development](docs/development.md) layout rules | `frontend-design:frontend-design`, `design:ux-copy`, `design:accessibility-review`; `run` to see it |
| Before opening a PR | [CONTRIBUTING](CONTRIBUTING.md) | `superpowers:verification-before-completion`, `simplify`, then `code-review` rounds per the [review checklist](docs/development.md#review-checklist); Codex reviews the PR |
| Change touching sign-in, permissions, uploads, imports, the audit log or personal data | [SECURITY](SECURITY.md), [privacy](docs/privacy.md) | add `claude-security:claude-security` (scan this branch's changes) before the PR |
| Full audit, security review or code health check | `work/audits/CONTEXT.md` (owner's machine) | `ponytail:ponytail-audit`, `claude-security:claude-security` (whole codebase), `engineering:tech-debt`, `design-skills:accessibility-audit`; `claude-security:attack-surface-analysis` only when the owner asks |
| Release | [development](docs/development.md) "Releasing", [installation](docs/installation.md) | `engineering:deploy-checklist` |
| Docs | [docs/README.md](docs/README.md) | `engineering:documentation`, `design:ux-copy` |
| This file, a `CONTEXT.md` or a skill | this file | `mattpocock-skills:writing-for-agents` |

`/steward` and `/ship` watch a PR to merge; only the owner starts them.

## Rules that hold everywhere

Each line is the rule; the link holds its detail.

- The backend is the authority: permission, grading and syllabus rules live in backend services and reach React through the API ([architecture](docs/architecture.md#principles)).
- Every API shape is declared in the backend; `backend/schema.yml` and `frontend/src/api/schema.ts` are generated, never hand-written ([api](docs/api.md)).
- Every state change goes through a service that writes its audit event in the same transaction ([architecture](docs/architecture.md#principles)).
- Student details, attendance, grading comments and outcomes are personal data; every API action and screen grants the least it needs ([SECURITY](SECURITY.md), [privacy](docs/privacy.md)).
- Audit events name a student by WKSA ID and record only that typed text was written or changed ([privacy](docs/privacy.md)).
- History stays reproducible: final decisions, marks, promotions and audit events are kept as written, and comments once the assessment is completed; a finished session is archived ([architecture](docs/architecture.md#principles), [features](docs/features.md)).
- Every grading assesses the cumulative syllabus through one resolver; changing a mark after it is first set needs a written reason, except a person fixing their own mark before the assessment is completed, while the item has no reasoned change ([architecture](docs/architecture.md#principles)).
- Test data is made up; secrets, credentials, production exports and real student data stay out of the repository ([CONTRIBUTING](CONTRIBUTING.md)).
- Ask the owner before building anything under the roadmap's "Needs a decision first", and before a new dependency or a large schema or workflow choice ([roadmap](docs/roadmap.md)).
- Every miss becomes a guard: a miss found after a change was handed over as done is fixed together with the check that would have caught it, or the PR says why only a person can ([development](docs/development.md#every-miss-becomes-a-guard)).
- A change ships with its tests (success, validation, permission), its migration and its doc updates, and passes `make check` ([CONTRIBUTING](CONTRIBUTING.md)).

## Done

Done is a traced checklist: every item in the task's spec, design, mock-up or request names the file and line that builds it and, where code changed, the test that proves it, or is marked missing. Changed behaviour works in the running app (`run`), `make check` passes, and the final message gives that checklist, the files changed, the commands run and the risks left.
