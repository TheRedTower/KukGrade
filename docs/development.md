# Development

How to run KukGrade from source, check your changes, and keep dependencies current.
For the shape of the code, see [architecture.md](architecture.md); for how to submit
a change, [CONTRIBUTING.md](../CONTRIBUTING.md).

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/), for a local PostgreSQL
- [uv](https://docs.astral.sh/uv/), which installs Python 3.14 and the backend's dependencies
- Node 22.22.2 or newer (Vite 8 and jsdom 31 require it). CI and the image use the 22
  line in `.nvmrc`; `npm ci` refuses a Node older than `"engines"` in
  `frontend/package.json` allows.
- VS Code offers the extensions in `.vscode/extensions.json` when the repository is
  opened; most editors also read `.editorconfig`.

## Run it locally

```sh
# 1. PostgreSQL, bound to 127.0.0.1 only, data in .local/postgres-18/
docker compose up -d db

# 2. Backend (http://localhost:8000)
cd backend
export DJANGO_DEBUG=true            # development defaults: local database, no secret key needed
uv sync
uv run python manage.py migrate
uv run python manage.py issue_setup_code   # prints the one-time code for a fresh database
uv run python manage.py runserver 0.0.0.0:8000

# 3. Frontend (http://localhost:5173), in another terminal
cd frontend
npm ci
npm run dev
```

The `Makefile` holds the same steps: `make setup` once (it also installs the commit
hooks), then `make backend` and `make frontend` in two terminals. `make` alone lists
every target.

The dev server forwards `/api` to the backend, so the browser only ever talks to
<http://localhost:5173>. Open it, enter the setup code on the setup page and create the
first administrator. The API's health check is <http://localhost:8000/api/health/>.

Each app's migrations were rebuilt from scratch on 13 November 2026, before any club
had installed KukGrade: one `0001_initial` each, plus a seed for the ranks and one for
the syllabus. A database made before then cannot follow them; recreate it (drop the
database, then `migrate`).

With `DJANGO_DEBUG=true` the database defaults match `compose.yaml`, so no `.env`
file is needed. The Django browsable API is available only in debug. See
[configuration.md](configuration.md) for every setting.

## Checks

CI runs all of these on every push and pull request. Run them before opening a pull
request: `make check` runs the backend and frontend checks in order and stops at the
first failure, and `make fix` applies Ruff's fixes and both formatters.

**Commit hooks** (`.pre-commit-config.yaml`). `make hooks` installs them once per
clone; they then run on the files in each commit and stop it when one fails or
rewrites a file (stage the rewrite and commit again):

- the general file checks: trailing spaces, a final newline, LF line endings, valid
  YAML, TOML and JSON, merge-conflict markers, files over 1 MB, private keys and
  left-over debugger calls
- django-upgrade, which rewrites code written for an older Django to the release in
  use (its target is raised with Django)
- Ruff (lint, with its fixes, and format), Prettier, ESLint and Stylelint, run from
  the project's own lockfiles so they match CI; the frontend ones need `npm ci` first

Types, tests and the generated schema and types are too slow for every commit and stay
with `make check` and CI. `uv run --project backend pre-commit run --all-files` runs
the hooks on every file; CI runs the general and Django ones that way and skips the
five it runs as steps of its own. The hooks live in `.git`, which every worktree
shares, so a branch made before the hooks existed needs `dev` merged in (or
`git commit --no-verify`) to commit.

**Backend and frontend.** The `check-backend` and `check-frontend` targets in the
[`Makefile`](../Makefile) are the list, one command a line, in the order CI runs them; the
backend needs the local PostgreSQL. Between them they cover: known vulnerabilities in the
locked packages (pip-audit, `npm audit`), the commit hooks on every file, Ruff, Prettier,
ESLint and Stylelint, mypy and TypeScript, Django's checks (the deploy check included) and
missing migrations, the generated schema and types being up to date, unused frontend files
and exports (knip), both test suites, and the frontend build. `make check-backend` or
`make check-frontend` runs one side. The reformat commit is skipped by blame with
`git config blame.ignoreRevsFile .git-blame-ignore-revs`.

**Production image** (from the repository root):

```sh
docker build --target production -t kukgrade:ci .
.github/scripts/image-smoke.sh kukgrade:ci   # starts it as deployed, signs in, stops it cleanly (--keep-demo leaves the demo on 6943)
```

**Project page** (`site/`, the one page at kukgrade.co.uk; static Astro, no JavaScript):

```sh
cd site
npm ci
npm run build       # dist/; CI also fails on any <script>, <style> or style="" (the page's CSP forbids them)
npm audit --audit-level=high
npm run preview     # http://localhost:4321
```

Its screenshots come from the demo image on port 6943, light and dark:
`npm run shots -- https://localhost:6943` (made-up data only; never a real school's install).
The page says what KukGrade does for Kuk Sool Won of Colchester and nothing else. The
school is affiliated with the World Kuk Sool Association; the software is not, and the
footer says so once.

It follows the visitor's light or dark setting, and a Light / System / Dark switch in the
header (as in the app) overrides it, screenshots included. The switch is radio buttons read
by CSS, so the page still runs no JavaScript; the choice lasts while the page is open.

Cloudflare hosts it as static files (Workers static assets, `site/wrangler.jsonc`: no
Worker code, the headers in `public/_headers`, `404.html` for any unknown address). Every
response is marked `no-transform`, so Cloudflare leaves the page as built: its bot check
(JavaScript detections) would otherwise add a script that the page's policy blocks. Its
Git integration builds from `site/` with `npm run build` and runs `npx wrangler deploy` for
its production branch, and a preview upload for any other branch (each gets a
`*-kukgrade.<account>.workers.dev` link). The production branch is `dev` until it is set
to `prod` in Cloudflare; from then the live page changes only with a release (Releasing,
below).
`npx wrangler deploy --dry-run` checks the configuration locally.

**Width check** (the demo image running on port 6943; see `frontend/e2e/README.md`):

```sh
cd frontend
npx playwright install chromium webkit   # once
npm run test:widths                 # every screen: Chrome at nine widths, WebKit as an iPhone and an iPad (CI: four widths, nine on a release tag)
```

The two `git diff --exit-code` steps prove the committed OpenAPI schema matches the
serializers and the committed frontend types match the schema.

## Getting a change right

Three habits that catch at design and build time what audits used to find later.

### Design questions

Every spec answers each question in writing before code, or says "not affected" and why:

1. **Write paths.** Every way the records this touches can change: API actions, services, Django admin, imports, bulk and sweep jobs, management commands, the demo seed. The rule holds on each, and each is named.
2. **States.** Every status of every record touched, including deleted, closed, Left, archived, locked and decided: what happens, and what the screen shows, in each.
3. **Existing data.** What happens to rows already in the database, and to a database that ran an earlier migration or release.
4. **Undo.** How a mistake is put right, and by whom; if it cannot be, the confirm that guards it.
5. **At once.** Two people, two tabs or the sweep acting together: which lock, and who wins.
6. **Roles.** Who can, who can see, and what each sees when they cannot; the server serves the rule as a field (see [Conventions](#conventions)).
7. **Personal data and audit.** The audit event and what is shown or exported, within [what the audit log may hold](privacy.md#what-an-event-holds).
8. **Docs.** Each promise in `features.md` or `privacy.md` added or changed, and the test that proves it (see [Conventions](#conventions)).
9. **Devices.** iPad mini and phone width; light, dark and system theme.

### Review checklist

Every review round answers each item with findings at `file:line`, or "none: looked at" followed by the paths it read. A round that cannot say where it looked is not clean. Rounds repeat until one finds nothing but wording nits (fix those or list them in the pull request); an agent runs the last at high effort or on a stronger model.

1. **Every path.** Does each rule the change touches hold on every path that makes the same change (see [A rule covers every path](#conventions))? `make check` proves two parts: every write goes through a service (`kukgrade/test_writes_through_services.py`), and every service that writes is called in each closed state, or listed with why it is outside them (`gradings/test_closed_states.py`), so a new service joins that matrix.
2. **Screens ask the server.** Does any screen work out a rule the server owns instead of reading its field (see [Conventions](#conventions))? `make check` fails on a screen comparing a served status with its value, by `===`, a `switch` or a list's `.includes()` or `.has()`, whatever the field or variable is called, as long as the value keeps the type the contract gives it (the rule reads the types `make types` generates; a value retyped as `string` is not seen): a rule is a served field, and a display fact is a helper in `frontend/src/statusFacts.ts` (`frontend/eslint-rules/servedCodes.js`, proved by `frontend/src/lintGuards.test.ts`).
3. **Said once.** Is any rule, choice value or message written in more than one place? `make check` fails on a choice value written out away from its class, or an error message written twice (`kukgrade/test_choices_named_once.py`).
4. **Least permission.** Does each new action and screen grant the least it needs, with a permission test?
5. **Docs are true.** Is every promise the change adds or touches in `features.md` or `privacy.md` true in the code, with its test (see [Conventions](#conventions))?
6. **Nothing left behind.** Is anything the change made unused still there: code, tests, mocks, CSS, doc mentions?
7. **Tests prove it.** Are the tests [Conventions](#conventions) asks for there, and do they reach every path from item 1?
8. **Bad input.** Does empty, wrong-typed or oversized input get a 400 with a plain message, never a 500 or a silent ignore? Does a failed load say so instead of showing an empty list?
9. **At once.** What happens with two requests, two tabs or the sweep at the same moment, and which lock decides?
10. **Audit.** Does every change record its audit event in the same transaction, holding only [what an event may hold](privacy.md#what-an-event-holds)?
11. **History.** Do existing rows, and databases that ran earlier migrations, still work? Does anything kept as final change (see [Principles](architecture.md#principles))?
12. **Layout.** Does every changed screen hold at iPad mini and phone width, in light, dark and system theme?
13. **Copy.** Does every changed screen show plain words: no internal codes or enum values, raw errors or "Failed to"? `make check` fails on "Failed to", three dots for an ellipsis, a code in a screen's text, and a status placed straight into a screen as its code rather than its `_display` label. WKSA IDs and the rank and title abbreviations in [the syllabus](features.md#the-syllabus) (DBN, JKN and the rest) stay.
14. **Load.** Does any list or import add a query per row, or run unbounded?
15. **Decided silently.** Did the code make a decision the spec did not? Raise it with the owner.

### Every miss becomes a guard

When a review, an audit, a smoke test or the owner finds a miss after a change was handed over as done (reported to the owner, in an open pull request, or merged), the fix also adds or extends the check that would have caught it (a test that scans the code, a lint rule, a design question or a checklist item), or says in the pull request why only a person can catch it.

## Conventions

- **Every feature has tests**: a success case, a validation case and a permission
  case where they apply. Sensitive writes also need an audit-event test. A bug fix
  comes with a test that fails without it.
- **A rule covers every path, and every promise has a test.** When a rule says "never" or
  "only when" (a final decision is never erased, outcomes move only in a locked session, a band
  needs a syllabus), find every code path that does that act, not just the one in front of you,
  and test each. Anything `features.md` or `privacy.md` promises is proved by a test; write
  those pages from the code, not from memory. A rule the server owns reaches the screen as a
  field (`can_*`, `next_action`), and the screen never compares statuses to work it out again.
- **Test data is synthetic.** Use `example.com` addresses and made-up names. Never
  commit real student data, exports, secrets or screenshots containing them.
- **Builders live in `testing.py`** inside their own app, never in another app's tests.
- **Frontend tests mock the API at the `./api` module boundary**, or stand in for the
  server with `stubFetch` (`appTestSupport.ts`, never `vi.stubGlobal("fetch")` directly,
  since the client sends a `Request`), with fixtures declared `satisfies <GeneratedType>`,
  so a contract change breaks the test instead of hiding. Answer GET requests with
  `serve({ "/api/students/{id}/": student, ... })`: each key is a schema path and each value
  must be that path's response type, and a list's page comes from `page()`. A test file
  moves to `serve` when a change already touches it.
- **Never hand-write an API type** in the frontend. Declare the shape in the backend
  (`@extend_schema`), regenerate `schema.yml`, then `npm run generate:types`.
- **The "who can do what" table in [features.md](features.md#roles-and-permissions) is generated.**
  Its rows are the role grants in `backend/accounts/groups.py` (each says what it allows),
  the Master authorities and the audit-log rule. After changing a grant, run
  `python manage.py write_permissions_table` from `backend/`; a test fails while the table
  differs, or while an action checks a permission no row holds.
- **Layout numbers live in `frontend/src/layout.css`, nowhere else**, and the page is the
  only thing that scrolls. See [Layout](#layout).
- **Build with the shared pieces, not your own CSS.** There is one piece for each job; see
  [Shared pieces](#shared-pieces).
- **Colours, sizes and every other design value come from `frontend/src/theme.css` (tokens)
  or `layout.css` (widths and the shared pieces), and every class a screen uses is defined.**
  See [Design values](#design-values).
- **A button is `<Button variant="primary|secondary|ghost|danger|danger-quiet|link">`** (or a link given
  `buttonClass({ variant })`), styled in `frontend/src/controls.css` and nowhere else: primary
  for the one thing to do, secondary or ghost beside it, danger for what cannot be undone, danger-quiet for a smaller risky action in a list, link for one that reads as a link,
  `small` inside a table or card, `block` for one as wide as its box, `icon` for one that is only an icon (its words in its `aria-label`). A screen may add a class for its own place and colours (the navigation rail's ink), never its own type. Do not write a new
  `.xyz-btn` class; `tokenRules.test.ts` fails on a button class outside `controls.css`.
- **A badge is `<Badge tone="success|warning|danger|info|neutral">`** (a link given
  `badgeProps(tone)`), and a status the system defines has one component in `StatusBadge.tsx`
  (`SessionStatusBadge`, `StudentStatusBadge`, `AssessmentBadge`, `OutcomeBadge`,
  `RequirementBadge`): the one way to show it, so it cannot look different on two screens.
  Their look is in `controls.css`; a tone is a `data-tone` attribute, written once there for badges, marks and a chosen outcome alike, and the status colours (`--color-status-*`) are tokens in
  `theme.css`, with a dark value each. A button that carries a tone keeps it under the pointer: a
  hover that repaints a button leaves toned ones alone (`:hover:not(:disabled, [data-tone])`), since
  the pointer is still on a button that was just pressed and the choice just made would not show.
- **A hover style is only for a pointer that can hover.** Every `:hover` rule sits inside
  `@media (hover: hover)`: a touch screen leaves `:hover` on whatever was tapped until the next
  touch, so a row or a button would stay shaded as though it were chosen. The one hover written
  outside is a selector paired with itself at rest (`.x, .x:hover`), which keeps a chosen look
  under the pointer. What has the keyboard is styled with `:focus-visible`, never with the hover.
- **No control is left in the browser's own blue.** Every input, select and text box takes the
  theme's focus ring from one rule in `layout.css` (no weight, so a screen's own ring still wins),
  and a radio, tick or progress bar the browser draws takes the theme's gold from `accent-color`
  on the root in `App.css`. A screen sets neither again unless it means another tone.
- **A link in running text is a plain `<Link>` or `<a>`, with no class.** `App.css` gives every
  unclassed link one look (the accent, underlined, the same once visited), and `layout.css`
  gives a name in a `ResponsiveTable` the cell's own colour with an accent underline and a
  full-size target. A link with a class is a component (a button, badge or navigation item)
  and styles itself. A screen never colours or underlines its own links.
- **Text wraps by one inherited rule**, `overflow-wrap: break-word` on `body` in `App.css`: it
  breaks between words, and inside a word only when the word cannot fit on a line of its own.
  A screen does not set `overflow-wrap`, and nothing uses `anywhere`, which lets a table
  squeeze a column to one letter wide and split ordinary words.
  A date never splits: the formatters in `dates.ts` (`formatRecentTime` for "Today 14:30") join its
  parts with no-break spaces (it may break only after a comma), so a screen shows a date only through them.
- **A view calls the service; a serializer never saves.** A viewset is a `KukGradeViewSet`
  and its serializers are `kukgrade.serializers.ModelSerializer`; `perform_create` and
  `perform_update` hand the checked data to the app's service, a delete names its service
  (`ServiceDestroyMixin`), a bulk action goes through `run_bulk`, and an action's own
  query parameters are declared (`query_filters=` on the action, or a query serializer
  read with `read_query`), never parsed by hand. `kukgrade/test_view_machinery.py` holds it.
- **Database changes need a migration** and a test; model rules are tested at the model
  as well as through the API.
- **Keep syllabus and grading rules in the backend.** Components render what the API
  returns.

### Layout

- A screen adds its root class `page` (one width for every page) and writes no width,
  gutter, max-width or breakpoint of its own. Breakpoints (`compact` 40rem, `wide` 56rem)
  are in `layout.ts` and must match the CSS.
- `layoutRules.test.ts` fails if a stylesheet adds `nowrap`, sideways scroll, a fixed
  `min-width`, a width query that is not at a breakpoint, a box that scrolls up and down
  inside the page, a new `auto-fit` grid, a bar at the foot of the window with no layer, a
  button hover that repaints a toned button, a hover outside `@media (hover: hover)`, a
  screen that repeats the root's accent colour, or a `<details>` laid out as a stack or row
  (Safari ignores it, so the parts inside touch: put the layout on its `.disclosure__body`).
- **The page is the only scroller.** A box scrolling inside it traps a swipe and hides what
  is under it. A side panel stays in view with `.split__aside` and `stickyAside`; a bar at
  the foot of the window with `position: sticky; bottom: var(--foot-bar-gap); z-index: var(--z-bar)`,
  a rounded box floating clear of a phone's home bar (and `footBar` when a side panel must stay
  above it), so nothing on the page is drawn over it; long text reads
  in the page, folded in a `.disclosure` if need be.
  The sidebar beside the page and a dialog over it are the two exceptions.
- `.page` stacks its sections itself: header to content is always `--space-6`, section to
  section `--section-gap`. A section never sets its own margin, and a stack clears its
  sections' default margins.
- Every screen must fit at every width; there is no list for parking one that does not. If
  a screen does not fit at some width, look in `layout.css` and at how the screen uses it;
  nowhere else.

### Shared pieces

Before adding a style, look for the piece that already does the job. If there is none and a
second screen will want it, add it to `layout.css` or `theme.css` once, not to the screen.

**Page structure**

<!-- prettier-ignore -->
| For | Use |
| --- | --- |
| A screen's root | `.page` |
| A page's title area (title, subtitle, way back, the page's actions) | `PageHeader`, with `back` and `actions` |
| The one way back: to the page this one was opened from, named by its title, or to the page above when it was opened any other way | `BackLink`, inside a `PageHeader` or on its own (`pageTrail.ts`; a `PageHeader` names its page, and a screen without one calls `usePageLabel`) |
| A record's page until its record is there (loading, not found, could not be loaded, each with the way back) | `RecordPage` with `recordStatus` and `useIdParam` |
| A boxed section | `.card` (`.card--flush` when its contents bring their own padding) |
| A box of sections or fields that is not the page (a card, a form) | `.stack` (`--1` to `--4` and `--6` for parts that sit closer, a step of the space scale) |
| Things side by side on one line | `.row` (`--wrap`, `--inline`, `--1`, `--3`, `--4`) |
| Cards, fields or facts side by side that wrap onto more rows | `.tiles`: each at least `--tile-min` (14rem; `--narrowest` 10rem, `--narrow` 12rem, `--broad` 18rem, `--broadest` 20rem), `.tile-full` for one on a row of its own. A short last row shares its width, so a row never ends in a gap (the width check fails on one that does) |
| A set that always holds the same number of things | `.even-set` around `.even-set__items`: six go 2, 3 or 6 to a row, four 1 or 2, three 1 or 3, so every row holds the same |
| A main column with a side panel | `.split` (`.split--rail` for a narrow menu: above the page on a phone, at its side beside it) |
| A row of buttons or a header | `.action-row` (`--end` for a form's Cancel and Save) |
| A screen's one primary action, kept at the foot of the window where a thumb reaches it | `ActionBar` (`status` for what it says beside the buttons; on a phone the buttons take the bar's width, the primary lowest). The only bar a screen pins to the foot of the window (`layoutRules.test.ts`) |
| One thing in full on a page of its own, so Back works, never a panel inside a list | `DetailPage` (`eyebrow` for where it sits in the work, `progress`, and `actions` for its `ActionBar`) |
| How far through the work, in words and as a bar | `Progress` ("52 of 80 people sorted") |
| Queues of work, each opening its own list, with how many wait in it | `QueueList` (an empty queue still shows; `current` marks the one open beside it) |
| A page beside the list it was opened from, where there is room (a laptop); only the page when narrower | `SplitView` (`.split-view`) |
| Key figures | `.stats` (side by side, wrapping only when a label's longest word no longer fits) |
| A section that folds open | `.disclosure` on a `<details>` |
| A list with no bullets | `.list-plain` |
| Words a phone's row has no room to show (still read out) | `.visually-hidden--phone` |
| A row of choices too long for the screen | `ScrollRail`: a plain native scroller (swipe or wheel, snap to an item, an edge fade; arrows page it on a pointer screen and are hidden on touch). The one place a screen may scroll a row sideways |

**Tables, lists and filters**

<!-- prettier-ignore -->
| For | Use |
| --- | --- |
| Every table (cards on a narrow page) | `ResponsiveTable` (see below) |
| A list with nothing to show yet | `EmptyState` and `LoadingState` |
| Page controls | `Pagination` (it writes "Showing 1–10 of 25 students" itself; `flush` at the foot of a flush card), fed by `usePagedQuery` |
| A list's filters and page, kept in the address so a reload, a shared link and Back keep them | `useUrlFilters` (changing a filter goes back to the first page) |
| A set of filters | `.filter-bar` (`.filter-bar__count` for how many results they leave) |
| A search box | `SearchField` (`.field--search`, which draws its own magnifier): the list follows as you type, with no Search button |

A `ResponsiveTable` has one `primary` column (the card's title) and at most one
`actions: "inline"` column. `empty` replaces the table when there are no rows. `selected`
marks the row a side panel shows, and `.row-target` on the control that selects it makes a
tap anywhere on the row or card a tap on that control (the row's other buttons still answer
for themselves). `flush` drops the border for a table that fills a card, and `detail` shows
what a row's own button opened beneath it, across the table. Rows sit in the middle of their
line, and an `actions` column's buttons sit side by side at the end of the row, on one line
while it is a table; a screen does not wrap them in its own box or build its own row grid.

**Forms and controls**

<!-- prettier-ignore -->
| For | Use |
| --- | --- |
| A labelled text box, select or date box | `.field`, through `Field`, which writes the label, required star, error and help and wires them to the control. `.field--sentence` for a form's own labels, `.field__hint` for help, and `aria-invalid` draws the error edge. One size and one iOS date-box fix, in `layout.css`; `.form-text-input` and `.form-select-input` share it |
| A drop-down of `{value, label}` options | `Select` inside a `Field` (`all` adds a filter's "All ..." entry) |
| A pick-one row of buttons (a switch, or filter chips with counts) | `ChoiceGroup` |
| A checkbox with its words | `.check` |
| A modal (a sheet on a phone) | `Dialog` |
| A modal that asks to confirm | `ConfirmDialog`: a form, so Enter confirms; Cancel before the action, and focused first when the action is destructive |
| A form's save | `useMutation` (no hand-rolled busy and error flags) |
| Writes to one thing that must land in the order they were made | A mutation `scope`: each assessment item has its own, as `useItemWrites` sets up; a session's staged decisions and their recording share one |
| A screen that warns about unsaved edits across many rows | `useDirtySet` |
| A Copy button | `useClipboard` |

**Text, messages and marks**

<!-- prettier-ignore -->
| For | Use |
| --- | --- |
| Text | A heading element (`h1` to `h4`, sized once in `layout.css`) or a type role: `.eyebrow` and `.eyebrow--muted` for small capitals, `.item-title` for the name a row or tile is about, `.subtext` for a sentence under a heading, `.meta` for a time, count or by-line, `.menu-link` for a place to go in a menu, rail or row of tabs, `.section-title` (`--display` for the About page's name) for a section's title, and one look for inline `code`. A screen stylesheet sets no `font-size` or `font-weight` of its own (`tokenRules.test.ts` counts it as `ownType`) |
| A boxed message | `Alert` |
| One line of error text | `ErrorText` |
| A short status label | `Badge`. Its text is centred; a `Button`'s text reads from the start when it wraps, so an arrow stays beside its words. One rule each in `controls.css`, never a per-screen text-align |
| A single symbol, initials or a number in a circle | `.mark` (`--success`, `--warning`, `--danger`, `--neutral`; `--small`, `--large`, `--display`); a screen may set the circle's size and colours |
| An icon | `Icons.tsx` |
| A rank-to-rank line | `RankTransition` (and `CandidateRanks`) |
| A link that opens a new tab, out of the app (`href`) or to a page of it kept beside this one (`to`) | `ExternalLink` (it says so to a screen reader) |
| An email address | `EmailAddress`, which lets it wrap after the `@` or before a dot |
| A Korean name | `lang="ko"`, which keeps it whole |
| Joining class names | `cx` |

### Design values

- **The one typeface is Pretendard** (`--font-sans`, loaded in `main.tsx` and served by the
  app itself, never a font host): Latin as in Inter and Korean to match, but no hanja, so
  text in Chinese characters would fall back to a system font and needs a different typeface.
- **The scales.** A value that sits between two steps takes the nearer one; if a design
  really needs a new step, add it to the scale for everyone.

  <!-- prettier-ignore -->
  | Scale | Tokens |
  | --- | --- |
  | Type size | `--font-size-xs` to `-3xl` (eight steps, 0.75rem to 2rem) |
  | Type weight | `--font-weight-normal` to `-title` (400 to 800) |
  | Corners | `--radius-xs`, `-sm`, `-control`, `--radius` and `-pill` |
  | Elevation | `--shadow-xs` to `-lg` and `--shadow-up` |
  | Focus and validation marks | `--ring-*` and `--edge-accent` |
  | Space | `--space-1` to `-7` (0.25rem to 3rem; a hairline offset of 0.2rem or less and a clearance over 3.25rem are not steps) |
  | Letter-spacing | `--tracking-label`, `-display` and `-tight` |
  | Line height | `--line-height-tight`, `-snug` and `-body` |
  | Change time | `--duration`, the only one (a `transition` names what changes, never `all`) |

- **Motion.** A change the person asks for that redraws the page (the sidebar, the theme, a
  settings or About section) goes through `smoothly` (`smoothly.ts`; `SmoothNavLink` for a
  link between views of one screen), a view transition styled in `layout.css` that a browser
  without one, or reduced motion, skips; `e2e/motion.spec.ts` checks both. What opens takes
  the `reveal` animation.
- **Stylelint** (`stylelint.config.mjs`, part of `npm run lint`) rejects invalid CSS and what
  is already at zero everywhere: a named colour, an id selector, `!important` (the
  reduced-motion rule in `theme.css` is the one exception) and a word-splitting
  `overflow-wrap: anywhere` or `word-break: break-all`.
- **`tokenRules.test.ts`** fails on anything a stylesheet holds outside the tokens, with no
  list of exceptions: raw colours, dark-mode patches, `!important`, its own type, space,
  letter-spacing, line-height, transition, radius and shadow literals, z-index, and a button
  class of its own. It also fails on a `var()` fallback, a token that is used but not defined
  (or defined but never used), a design token defined outside those two files, and a class
  used in the code that no stylesheet defines.

## Search

One function, `kukgrade/search.py`, is every list's search box; a list declares the text it offers
(`search("search", (…fields…))` in its viewset: a column, or an expression for text a screen shows
such as `label_of` a status or `date_words` a date). It matches every word, ignores accents and
case, finds part of a word, forgives a slip in a word of letters (PostgreSQL `pg_trgm`) and ranks
the results. Do not write a list's search by hand (`icontains`, or filtering in Python or in the
browser): it will not behave like the others. Wrap prose (notes, summaries) in `ExactOnly` so only
names and titles are matched by likeness. `kukgrade/test_search.py` holds the behaviours.

## Query budget

`backend/gradings/test_query_baseline.py` holds the hot paths to a ceiling, and the
roster and list tests hold their counts flat as data grows. Measured 2026-11-05:

<!-- prettier-ignore -->
| Request                                                                                                | Queries        | Ceiling |
| ------------------------------------------------------------------------------------------------------ | -------------- | ------- |
| Mark an item (first mark, or a later change with a reason), with the assessment's counts in the answer | 18 (76 before) | 20      |
| Comment on an item                                                                                     | 11 (26 before) | 14      |
| Item list for an assessment (page of 9)                                                                | 4              | 6       |
| Assessment summary (a lone mark no longer asks for it)                                                 | 2              | 4       |
| Student list (any length of page)                                                                      | 2              | 4       |
| A session's roster (any number of candidates)                                                          | 12 or fewer    | 12      |

Marking an item once cost 76: about fifty of those statements were the database
re-checking constraints that `Model.save()` had just validated (`full_clean()` runs a
statement per foreign key and a few per CHECK and UNIQUE constraint, and the write is then
checked again by the database anyway). The hot writes (an item's update, its comment and
change rows, and audit events) now use `kukgrade.modelchecks.clean_without_database_checks`:
Python still judges field types, choices and the model's own `clean()`, and the foreign keys
and constraints stay the authority (`test_hot_writes_still_refused.py`). Use it only where a
service already decides every value. When a change lowers a path, lower its ceiling in the
same change and update this table.

## Dependency updates

Nobody edits dependency versions or base-image digests by hand.
[Dependabot](../.github/dependabot.yml) opens a weekly pull request when a Python
package, an npm package, a GitHub Action, a commit hook repository in
`.pre-commit-config.yaml`, or a base image pinned in the `Dockerfile` has a newer
version. Each updates the manifest and its lockfile together and runs the full
CI. Merge one once its checks are green.

- Minor and patch updates arrive grouped; a major version gets its own pull request.
- A new Python or Node _line_ is never proposed automatically: it is a decision. Change
  `python:3.14-slim` in the `Dockerfile`, `requires-python` and the tool targets in
  `backend/pyproject.toml` (then `uv lock`), `backend/.python-version`, `node:22-alpine`
  and `.nvmrc` (which CI reads), together. A new Django release also raises
  django-upgrade's `--target-version` in `.pre-commit-config.yaml`.
- Held back on purpose (ignored in the Dependabot config): Django 6 and django-stubs 6
  (Django 5.2 is long-term support to 2028), djangorestframework-stubs 3.17 and later
  (they need django-stubs 6) and TypeScript 7 (`openapi-typescript` does
  not support it yet). Security updates are still taken.
- An override in `frontend/package.json` or `site/package.json` lifts a package that a
  tool pins below its security fix. Today: for the project page, `css-what` 7 to 8.1
  (three advisories on deeply nested or malformed selectors), which Astro's `svgo` and
  its `css-select` still ask for as `^7` and use only on our own images (the built page
  is the same byte for byte; css-what 8 loads only as a module, from Node 20.19, below the
  22.12 the site already needs). Its key names the package alone: with a ranged key,
  npm 10 (the one CI runs) left svgo's own copy at 7. Unranged, it holds every copy at 8,
  a later major included, so run `npm explain css-what` whenever Astro moves: it shows
  the range each tool asks for. `domutils` 3 to 4.1 (six advisories on deeply nested
  documents) is the same case: the same `css-select` asks for `^3`, and the built page did
  not change. Remove an override once the tools ask for the fixed version themselves.
- An advisory with no fixed release is ignored by its ID, in `ci.yml` and the `Makefile`
  alike, only when KukGrade cannot reach the fault. Today: GHSA-rr9w-vmjp-9cg9 in Pillow,
  which ReportLab brings in (`ImageMath` division on a crafted image, which nothing here
  does). Remove the ID once Pillow has a fix.
- A package whose output is committed can fail CI until you add a follow-up commit to the
  Dependabot branch: `drf-spectacular` needs `schema.yml` regenerated,
  `openapi-typescript` needs `npm run generate:types`, `ruff` may need `ruff format`,
  and `prettier` may need `npm run format`.
- The PostgreSQL image is not tracked automatically: a new major version is a data
  migration (see [installation.md](installation.md#updating)).

## Releasing

Two long-lived branches carry the whole flow:

- **`dev`** is where work lands and where every release is tried first. Pull requests
  target it, and its CI must be green.
- **`prod`** is stable. It only ever receives what `dev` has already proved, never a
  change of its own. Proper releases are cut from it.

```text
feature branch ──PR──▶ dev ──tag vX.Y.Z-rc.N──▶ try it ──pin release/X.Y.Z──PR (merge commit)──▶ prod ──tag vX.Y.Z──▶ release
```

The version is a single number in `backend/kukgrade/version.py`, kept equal to
`backend/pyproject.toml` and `frontend/package.json` by a test.

1. **Bump the version** on `dev` in a pull request, as for any change.
   Pull requests and merges check every screen at four widths only. Before tagging, run
   the full nine-width check on `dev` (Actions, CI, Run workflow); the tag's own CI run
   repeats it, alongside the publish. It can start straight after a merge: a run started
   by hand never cancels the one the merge started, only another run started by hand.
2. **Cut a release candidate on `dev`**: `git tag v0.2.0-rc.1 && git push origin v0.2.0-rc.1`.
   The [Publish image](../.github/workflows/publish.yml) workflow builds
   `ghcr.io/theredtower/kukgrade:0.2.0-rc.1` for amd64 and arm64 on native runners, runs
   `manage.py check --deploy` and `.github/scripts/image-smoke.sh` on each, and only then
   publishes it. It never moves `latest`, and its About page and sidebar name it by its tag
   (`0.2.0-rc.1`, from the build argument `KUKGRADE_BUILD_PRE_RELEASE`), so a candidate is never mistaken for the final release. A production-ready build is still tried this way
   first.
3. **Try it.** Run the candidate as a real deployment (the image tag goes in the compose
   file), work through the checks that matter for the change, and fix what turns up on
   `dev`. Each fix is a new candidate (`-rc.2`, ...).
4. **Promote**: pin a branch at the candidate's commit (`release/X.Y.Z`), so work merged
   into `dev` since cannot come along, open a pull request from it into `prod` and merge it
   with a merge commit (not a squash), so `prod` holds the same commits the candidate proved.
   Nothing is committed to `prod` directly.
5. **Release**: tag the merge on `prod` as `vX.Y.Z` (no `-rc`). The workflow publishes
   `0.2.0`, `0.2` and `latest`, plus the major from 1.0. The demo site runs `latest`
   unless it is pinned to a tag ([demo](demo.md)).
6. **A fix to the newest release** takes the same road without what else is on `dev` (a
   stable tag moves `latest`, so an older line is not patched this way):
   - Make it on `release/0.2.1`, branched from the commit the newest release was promoted
     from (`git rev-parse v0.2.0^2`, which holds even once its `release/` branch is
     deleted), and raise the version to `0.2.1` there. Nothing from `dev` is ever merged
     into that branch.
   - Bring it into `dev` from a second branch that merges it with `dev`. Conflicts are
     settled there, and `dev` keeps its own version: set it back there if the merge took
     `0.2.1`. Once that is merged (with a merge commit, as `dev` requires), the release
     branch's tip is on `dev`.
   - Tag the candidate (`v0.2.1-rc.1`) on that tip and try it. A fix that turns up goes on
     `release/0.2.1` and into `dev` the same way, as the next `-rc.N`.
   - Promote `release/0.2.1` and tag `v0.2.1`.

   There is no shortcut into `prod`: no change reaches it that `dev` does not already hold.

The project page at kukgrade.co.uk is still built from `dev`. To have it change only with
a release, set its production branch to `prod` in Cloudflare (Workers & Pages, kukgrade,
Settings, Build, Branch control).

The workflow enforces the rules rather than trusting memory: a tag whose number is not
`VERSION` fails, a `-rc` tag must be on a commit that is on `dev`, and a stable tag must be
on a commit that is on `prod`. Running the workflow by hand from a branch does everything
except push, to rehearse a release.

Each tag also gets a page under
[Releases](https://github.com/TheRedTower/KukGrade/releases), with notes written from the
pull requests merged since the last one; a candidate is marked as a pre-release. If a
release changes what a role can do, or cannot be undone by going back to the release
before it, say so at the top of its notes.

The package is public, so a tag can be pulled without signing in.

### How the repository is protected

GitHub enforces the branch rules above, so they hold for everyone:

- `dev` and `prod` take changes only through a pull request that merges with a merge
  commit (no squash or rebase), and only once the four CI checks pass (Backend, Frontend,
  Frontend tests (non-UTC timezone), Production image). Force-pushes and deletion are
  blocked. The owner can bypass this only through a pull request.
- Tags matching `v*` cannot be moved or deleted.
- Secret scanning with push protection, Dependabot alerts and security updates, and private
  vulnerability reporting (the route [SECURITY.md](../SECURITY.md) names) are on.
- Branches are deleted when their pull request merges.
