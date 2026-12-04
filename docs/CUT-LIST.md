# CourseForge Design: cut list

Drafted and carried out 2026-12-04. What came out of the Studio copy, what
stays, and what changed, for a version instructional designers run with an
instructor sitting beside them.

## Status

Steps 1 to 3 of the order of work below are done. Grading and every
student-facing tool are deleted, not hidden: about 45 server methods, 30
modules, `grade.js` and the inbox, attendance, extension and student screens.
Every Canvas call goes through one content-scoped client, so no code path left
in Design can fetch a roster, a submission or a grade. The home page is new
(`web/js/home.js`): enrolled courses, a course search, Canvas setup, the model
picker. Saved work lives in one Canvas folder per course. Step 4 (college
theme, template course, session view) has not started.

Two things moved to **Cut** during the work, both open to bringing back:

- **Typed instructions** (`instruct.py`). Its plans were built from the
  instructor's term schedule, which is cut. The Assistant covers "move week
  3's quiz after the reading" in one course, with an Allow on every write.
- **The quiz settings editor** (`quizedit.py`). Its only entry point was the
  term schedule. Building quizzes and tests stays in Build, and quiz backup
  stays in Tools. A settings editor reached from the course hub is a follow-up.

One gap found on the way and fixed here (it is still open in Studio): the Word
viewer's bundle was never committed, because `.gitignore` drops every `dist/`
folder. Design now vendors the 5.7 MB that `docx.mjs` loads.

The rule used throughout: **Design works on courses, never on students.** It
should not download a submission, show a grade, or hold a student's name. That
removes grading, and it also removes several things that aren't grading but are
about people (inbox, attendance, extensions, accommodations, the student page).
It also makes Design much easier to defend to IT and to the people whose courses
it touches.

## Cut

### Grading

| What | Files |
|---|---|
| Sync, grade, push | `grader.py`, `gradesync.py`, `gradestatus.py`, and their parts of `server.py` (see "Split" below) |
| Late penalties, curves | `latepolicy.py`, `curve.py` |
| Reading submissions | `extract.py`, `blender.py`, `scripts/blend_extract.py`, `videoread.py`, `studiomedia.py`, `quizgrade.py`, `web/viewer.js` |
| Overlap checks | `overlap.py` |
| Grading notes, teaching signal | `watchnotes.py`, `teaching.py` |
| Grading between two PCs | `handoff.py` |
| Submission folders | `browse.py`, `folder_migration.py` (`folders.py` stays: config, ledger and course files use it) |
| The grading screen | most of `web/js/grade.js` (about 7,000 lines; see "Split") |
| Docs | `docs/GRADING.md`, `knowledge/blind-grading.md` |

### Student-facing tools (not grading, but about people)

| What | Files |
|---|---|
| Canvas Inbox and drafted replies | `inbox.py`, `inboxarea/`, `web/js/inbox.js` |
| Attendance | `attendance/`, `web/js/attendance.js` |
| Deadline extensions | `extend.py`, `extendarea/`, `web/js/extend.js` |
| Testing accommodations | `accommodations.py`, plus the accommodation screens in `grade.js`. Quiz settings themselves stay (see "Keep, but change") |
| One student's page, risk score | `studentsarea/`, `web/js/student.js`, `students.py` |
| Nicknames, name hiding | `nicknames.py`, `identity.py`, `pseudonym.py`, `docs/NAMES.md` |
| "Remind missing" messages | `remind_missing`, `remind_one_student`, `missing_for` in `server.py` |
| Announcements to a class | `announce_draft`, `announce_batch` in `server.py` and `grade.js` |

### Instructor's own week

| What | Files |
|---|---|
| "What's due and waiting to grade" schedule | `schedule.py`, the term calendar in `grade.js` |
| Weekly summary | `weekly.py` |
| Typed instructions, built on that schedule | `instruct.py`, `openInstruct`/`showPlan` in `grade.js` |
| Quiz settings editor, opened from that schedule | `quizedit.py`, `quiz_admin`/`quiz_settings_save` in `server.py` |

These are for someone teaching the course this term. The designer's version of
a calendar is the course calendar in Course tools (kept below).

## Keep as is

| What | Files | Why a designer wants it |
|---|---|---|
| HTML accessibility fixes | `a11y/`, `web/js/a11y.js` | Fix Ally errors on pages, assignments, discussions |
| Word / PowerPoint fixes | `docs/` area, `web/js/docs.js`, `docview.js` | Alt text, headings, reading order |
| PDF fixes | `pdf/`, `web/js/pdf.js`, `pdfview.js`, `verapdf_setup.py` | Tag and prove PDFs |
| Files across courses | `web/js/files.js`, `a11y/batch_files.py` | "Which of this instructor's handouts are a problem?" |
| Accessibility score, syllabus check | `reports/`, `score.py`, `policies.py`, `knowledge/syllabus-policies.json` | A before/after the instructor can take away |
| Content generation | `content/`, `web/js/content.js` | Pages, syllabus, assignments, rubrics, project courses |
| Humanizer | `humanize.py`, `knowledge/humanizer.md` | Every generated piece already goes through it |
| Quizzes and tests | `canvas_content.py` (create quizzes and questions), `content/check_quiz.py` | Build quizzes and tests as course content |
| Course tools | `courseops/`, `web/js/courseops.js` | Due-date rollover onto the term calendar, nav trimming, export/import/clone, SLO alignment, quiz backup |
| Record of changes | `audit.py`, `record/`, `ledger.py`, `web/js/record.js` | What Design changed in someone's course, in plain sentences |
| Plumbing | `canvas*.py`, `confirm.py`, `config.py`, `secrets.py`, `llm.py`, `claude_api.py`, `claude_cli.py`, `htmlclean.py`, `store.py`, `terms.py`, `tools.py`, `update.py`, `launcher.py`, `setup_window.py`, `routing.py`, `areas.py`, `cli.py`, `folders.py` | |

## Keep, but change

**The Assistant** (`assistant/`). Keep it. It's a good fit for walking an
instructor through a change. Drop its use of `identity.py` (student names), and
remove the grading and student verbs from the list it's allowed to call
(`assistant/gate.py`).

**House style** (`style.py`, `brand.json`, `knowledge/style-guide.md`, the
restyler's "looks" in `a11y/restyle.py` and `a11y/preview.py`). Today it's one
instructor's taste. In Design it becomes the college's style, and the restyle
step becomes "make this course look like the college theme without changing the
words". `content/diff_content.py` already checks that wording survived a
restyle, which is the guarantee you promise instructors.

**Getting into courses** (`config.py` `enrollment_types`, `canvas.py`
`courses()`). Each designer signs in with their own Canvas token and their own
Claude subscription. Their account already reaches the instructors' courses,
so no instructor hands over a key. Studio only lists courses where you're
enrolled as teacher or TA, which would miss most of an instructor's courses.
Design needs two ways in: courses the designer is enrolled in (add `designer`
to the roles), and a search for any course their account can open, by name,
course number or instructor, which is what they'll use when someone walks in.
If their access comes from subaccount admin rights, the search uses Canvas's
account course list. If it comes from enrollment, the enrolled list covers it.
Build both and let the first real token show which one applies.

**Moving state between PCs** (`statesync.py`, `content/sync.py`,
`assistant/sync.py`). It carries nicknames, attendance and accommodations;
strip those three. Work stays in the designer's own Canvas user files, which is
already how Studio saves (it writes to whoever owns the token), so the design
office only has to raise the designers' Canvas storage quota. Change the folder
layout so each instructor's course gets its own folder there, since one
designer will hold work for many instructors' courses.

**Quiz settings** (`quizedit.py`). Cut for now; see Status. When it comes
back, it keeps the checks (time limit, attempts, availability dates, shuffle)
and leaves out listing students and granting extra time.

**The course hub** (`hub/`, `web/js/hub.js`). It shows "graded" figures and
attendance. Remove both. The hub becomes the session screen: this course, its
accessibility score, what's been changed today.

**Studio names.** "CourseForge Studio" is in `__init__.py`, `index.html`, the
launcher, `run.cmd`, the `.vbs`, docs, the updater's repo URL, and the data
folder name. Rename all of it, and point `update.py` at the Design repo so a
Design install never pulls Studio's updates.

## Split (tangled, can't just delete)

**`server.py`** (4,245 lines). Every grading module connects through this one
file, which is good news: nothing in the kept areas imports grading code. What
has to go: about 45 `App` methods (`workspace`, `push`, `pull`, `curve`,
`mark_reviewed`, the `handoff_*` family, `accommodation_*`, `schedule*`,
`remind_*`, `quiz_admin`, and so on) and their routes in `make_handler`.
`JobSink`/`Jobs`, `health`, `courses`, `setup_state`, `save_token`,
`instruct_*` stay.

**`web/js/grade.js`** (7,056 lines). Despite the name, it also holds the home
page: the course picker, the term calendar, typed instructions, and the sync
banner. Plan: move the picker and instructions into a new `home.js`, then delete
the rest.

**`__main__.py`, `launcher.py`.** Both import `blender` (for the optional-tools
check) and `__main__` imports `students`. Remove those lines.

**`hub/routes.py`.** Imports `attendance` and `gradestatus` for its figures.

## New (not cuts, but the reason for the fork)

- **Template course.** A course the design office builds once. Design compares
  an instructor's course to it (missing pages, missing syllabus sections,
  module layout) and offers to fill the gaps. `content/manifest.py` and
  `content/place.py` already know how to create pages from a manifest, so a
  template can be a manifest.
- **College theme.** One theme file the restyler applies, replacing the
  current looks.
- **Session view.** Who is in the office, which course, what was changed, and a
  printable summary to hand the instructor at the end. Built on `ledger.py`.

## Decisions

1. **Access:** each designer uses their own Claude subscription and their own
   Canvas account, which already reaches instructors' courses. Instructors never
   hand over keys.
2. **Tokens:** one per designer, so the record of changes names who did what.
3. **Quizzes:** stay. Designers build quizzes and tests as course content and
   edit their settings. Only the accommodation pieces go.
4. **Saved work:** lives in each designer's Canvas user files. The college will
   raise designers' storage quota.

## Order of work

1. Rename to CourseForge Design, point the updater at this repo.
2. Split `grade.js` and `server.py`, delete the grading and student code, get
   the tests passing.
3. Strip names out of the Assistant and `statesync.py`. Add the Designer role
   and the course search, and lay out saved work one folder per course.
4. Then the new work: college theme, template course, session view.

## How to test this build

1. Install and start it as the README says. It runs on port 8910, so Studio
   can stay open beside it.
2. **Connect to Canvas** with your own token. The header should show your name.
3. The home page lists courses where you are designer, teacher or TA. If one
   you expect is missing, check your role in it in Canvas.
4. **Find a course**: try a course code (`ENG 1113`), an instructor's surname,
   and a bare Canvas course id. If your account administers a sub-account the
   name and teacher searches reach every course in it; if not, the page says so
   and only the course id reaches beyond your enrollments. Note which you got:
   that answers the open question about how designers' access is set up.
5. Open a found course. It should stay on the home page under "Opened from a
   search" afterwards.
6. On a sandbox course, walk each tab: Accessibility (fetch, restyle, dry-run
   push), Build (draft a page, place it unpublished), Tools (due-date dry run),
   Assistant (ask for a small change and answer the Allow card), Record (the
   change from step 6 should be there, under your name).
7. Check **Files → courseforge-design → courses** in your own Canvas files: a
   folder per course you saved work in.
8. Anything that mentions grading, students, the inbox or attendance is a
   leftover. Note where you saw it.
