# The demo site

A demo anyone can try, with made-up data and no consequences. It is the same image as a
real install, started with `KUKGRADE_DEMO_MODE=1`. A real club never uses this.

## What a visitor gets

The sign-in page offers three shared accounts, each one click away:

<!-- prettier-ignore -->
| Account | What it shows |
| --- | --- |
| **Instructor** | Building a grading, ticking and commenting on an assessment, recommending a verdict. Cannot make the final decision. |
| **Master** | The final decision on each candidate, promoting students, correcting a mark after a grading is locked, the audit log. |
| **Administrator** | Students, staff accounts, the syllabus and the audit log. Cannot grade, and cannot grant themselves the Master's authority. |

None is a superuser, so the real permission boundaries are on show. The club is
made up (about fifty students, a school prefix of `123-4`) and is built almost entirely
through the same services the application uses, so the promotion ledger is genuine; to
build quickly, most marks are written in one step, so the audit log names only a few of
them. It holds:

- two **completed** gradings, with promotions, a Fail, a Conditional and a Pass the Master
  gave against the instructor's recommendation;
- a DBN with two **stripes** from those gradings: the first short of the 75% of the syllabus a
  first national testing needs (shown as a warning in their history), the second past it;
  another DBN who failed well short of 75% (no stripe, and a warning beside their readiness on
  the student list), and one with two stripes from before KukGrade and no grading yet;
- a student who has **left**: inactive for five years, their details kept, ready to reinstate;
- a **locked** grading whose instructors' recommended verdicts are waiting for the Master,
  including a Pass for a DBN: when the Master confirms it, it becomes a stripe, not a promotion.
  The Master also proposed Conditional for that DBN, so the board shows both proposals, most
  senior first, flagged "Instructors disagree".
  One mark was changed with a reason before the lock, the Master corrected another after it
  (flagged "after the lock" on the board and the record);
- an **open** grading today, some assessments finished, some part way (with comments, a DBN
  testing for JKN among them, with one mark the Master changed and said why), some
  not started, and one candidate withdrawn. Signed in as the Instructor, you can fix a slip in
  the Instructor's own marks on an assessment still part way without giving a reason, or
  reword one of the Instructor's comments on it; as the Master, changing one of those marks asks
  why, and only a comment's author can reword it;
- a **cancelled** grading the administrator has archived (under "Archived gradings", ready to
  restore);
- a **planned** grading with a few candidates registered, and many students not yet in any
  grading so the cohort builder can be tried (including a Jo Kyo Nim candidate);
- some imported historical records, grouped into people: some linked to students and some
  waiting to be sorted, with the workbook's own key to what its outcomes mean;
- a past-gradings workbook uploaded and not yet saved, with one of each thing to check;
- a student list uploaded and not yet saved, with rows ready, one already in KukGrade and
  rows to fix.

Uploading a file is closed (see below), so the two open imports are there to work through
instead.

## What is closed

Everything works except what would hurt the other people using it, or outlive the next reset:
changing a password (it would sign everyone else out of that account), changing the accounts
themselves, and uploading files. The server refuses these; the page says so.

## Many people at once

Any number of people can be signed in to the same account: each sign-in has its own session. A rate limit counted per account (PDF exports, 60 a minute in the demo) is
shared by everyone signed in to it, so one visitor asking too often holds the others back
for a minute.
Everyone shares one club, so you see each other's changes. The app runs one worker with 16
threads in demo mode, and the sign-in limit is raised to 60 a minute for each address, because
visitors share offices and schools.

## It resets itself

Every `KUKGRADE_DEMO_RESET_HOURS` (default 6, at whole hours from midnight club time) the club is
wiped and built again in one step, which takes a few seconds. Anything a visitor typed goes with
it. The accounts stay, so a visitor who is signed in stays signed in. The sign-in page and a
banner tell visitors when the next reset is.

The demo refuses to build or reset on a database that holds any account other than its own
three, so setting the flag on a real install stops it rather than wiping it.

## Running it

Use a machine of its own, with no route to anything you care about (for example a small VM
whose firewall refuses traffic to your other networks). The demo brings no tunnel or proxy of
its own; it expects the one you already run.

1. Start it. It runs `latest`, the newest stable release; add `KUKGRADE_VERSION=<tag>` to run
   another release or a release candidate from
   [Releases](https://github.com/TheRedTower/KukGrade/releases):
   `KUKGRADE_HOST=demo.example.org docker compose -f deploy/compose.demo.yml up -d`
2. Connect your tunnel to the demo's network, once. If it is a plain container:
   `docker network connect kukgrade-demo <your-cloudflared-container>`. If it is in a Compose
   file, add the network to it instead:

   ```yaml
   services:
     cloudflared:
       networks: [default, kukgrade-demo]
   networks:
     kukgrade-demo:
       external: true
   ```

3. In Cloudflare, give the tunnel a public hostname whose service is `http://kukgrade-demo:6942`.

The file is built so that a taken-over app could reach nothing:

- the app is on a network with **no way out**, and the only thing on it is your tunnel, which
  keeps its own route to the internet. Nothing else on your machine can reach the demo, and the
  demo cannot reach them;
- it is read-only, has no privileges, and is limited in memory, processors and processes;
- it mounts nothing and publishes no port. The database, secret key and uploads live in memory
  and are gone when it restarts (and rebuilt from nothing, in a few seconds).

Then run `deploy/check-proxy-count.sh` against it once, to confirm the proxy count
(`DJANGO_NUM_PROXIES`, 1 by default here): a wrong count lets visitors share one sign-in limit,
or choose their own address. Consider a Cloudflare rate-limiting rule as well.

A new release reaches it with two commands, run from the repository folder on the demo's
machine (with `KUKGRADE_VERSION` set if it runs a fixed tag rather than `latest`):

```sh
KUKGRADE_HOST=demo.example.org docker compose -f deploy/compose.demo.yml pull
KUKGRADE_HOST=demo.example.org docker compose -f deploy/compose.demo.yml up -d
```

The data is rebuilt on every start, so there is nothing to migrate or back up. Every release's
image is started in exactly this way (demo mode, read-only, in-memory data) by the release
workflow's smoke test before it is published. Expect strangers to type silly things; the next
reset clears them.
