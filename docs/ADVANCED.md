# CourseForge Design: technical details

The [README](../README.md) is the short version for designers. This page
keeps everything else: each area in full, the safety rules, what follows you
to another PC, setup from git, the command line, configuration, updates and
the repository layout.

CourseForge Design is CourseForge Studio with grading and everything about
students taken out, for instructional designers working on someone else's
course. What was removed and why is in [CUT-LIST.md](CUT-LIST.md).

---

## What each area does

Find a course on the home page (the courses you are enrolled in as designer,
teacher or TA, or the search box: a name, a course code like `ENG 1113`, an
instructor's name, a Canvas course id, or the course's link pasted from the
browser's address bar), open it, and you get these areas.
Use any of them alone. The search uses Canvas's own course search when your
account administers a sub-account; otherwise it searches your enrolled courses
and opens any course by id.

| Area | What it is for |
|---|---|
| **Accessibility** | Brings an existing course up to ADA / Ally: restyles every page, assignment, discussion, quiz description and the syllabus with a gate that proves the visible text did not change, then pushes in place. Fixes PowerPoint and Word files (alt text, slide titles, header rows). Fixes PDFs with a PDF/UA-1 engine (OCR layer, tag tree, title and language, fonts) validated with veraPDF, describes figures with Claude, and uploads over the originals so links keep working. Edits text inside PDFs and Office files (a former instructor's name in every handout). Two jobs, named as such on the tab row: **Fix accessibility** (Pages, PowerPoint, Word, PDFs) makes a file usable by a screen reader; **Find and replace** (in PDFs, in Office files) changes the words inside one and has nothing to do with accessibility. |
| **Build** | Drafts a page, syllabus, assignment, graded discussion, quiz or study guide in the school's Canvas-safe template, checks it against the style rules, and places it in the module you choose, unpublished by default. A quiz's questions are read and edited on the draft, and a draft's module, points and group can be changed or the draft written again. **Build a whole course** takes a course that is new to the instructor from an empty shell to a skeleton, an outline, the first weeks or the full term (see below). A course plan file for sending a whole course at once. Rubrics. |
| **Tools** | Export a course to `.imscc`, import a cartridge, copy a course into a sandbox. Roll due dates to a new term from the academic calendar with a week-by-week table to approve. Tidy the course menu. Back up a quiz before rewriting it, keeping its question groups. Cross-reference the course against the state learning outcomes for its program. |
| **Assistant** | A Claude Code session for the course, in the browser. Say what you want in plain English. It drives the same verbs as the buttons, and every time it wants to change Canvas a card appears asking you to Allow or Deny. No answer means no. It has no student verbs and cannot read a roster. |
| **Reports** | Two things you show somebody else. An accessibility score with a before and an after, measured from the originals kept on this machine, so "this course went from 35 to 100" is a sentence you can say to a dean. And every syllabus checked against the statements your college requires -- ADA, academic integrity, attendance, Title IX -- as one table. Neither writes anything. |
| **Record** | Every change CourseForge made in the course, written down as it happened: what, when, and on whose account. Each entry carries the fingerprint of the one before it, so an edit after the fact shows up. Kept in your own Canvas files as well as on the PC. The manual is [RECORD.md](RECORD.md). |

Four rules hold everywhere:

- **Nothing reaches Canvas on one click.** Every write is refused once by the
  server, shown to you as a plain sentence, and sent only when you confirm that
  exact change. It checks first, always, and shows what would happen.
- **The tool proves before it pushes.** Restyled HTML must pass a visible-text
  comparison; fixed PDFs must survive an independent text and render check or
  they are deleted and queued for a person; documents that fail verification
  are never uploaded.
- **No students, ever.** Every Canvas call goes through one client scoped to
  course content. It refuses submissions, grades, enrollments, users and
  conversations before anything is sent (`canvas_policy.py`), so no screen,
  verb or Assistant prompt can fetch a roster.
- **What it did is written down.** Every Canvas write goes into a chained,
  tamper-evident record kept in your own Canvas files, naming the designer
  whose token made it. See [RECORD.md](RECORD.md).

### What follows you to another PC

Saved work goes into **your own** Canvas user files, one folder per course,
so a second computer you sign in on can pick it up. A token still has to be
pasted there, and Claude still has to be signed in.

| Follows you | How |
|---|---|
| Pushed pages, files, quizzes, settings | Live Canvas |
| Assistant chats | **Files → courseforge-design → courses → `<course id>`**, `assistant-<course>.json`. The transcript follows you; Claude's session id does not resume on another PC |
| Unpublished Build drafts | Same folder, `build-<course>.json` |
| Accessibility work in progress | This PC only |
| Record / audit chain | **Files → courseforge-design → record**. Uploaded as evidence; the other PC does not yet boot from it |

---

## Requirements

- **Python 3.10+** (3.12 recommended)
- **Claude Code CLI**, installed and signed in: <https://claude.com/claude-code>
- A **Canvas API token** for your own account (the setup screen walks you through it)
- Optional, for the PDF fixer's OCR and compliance proof: **Tesseract**, **veraPDF** and a **Java** runtime.
  The first launch offers to install all three. Tesseract and Java come from
  winget; veraPDF has no package anywhere, so the app fetches the project's
  own installer, checks it against a known hash and runs it unattended into
  your user folder, where no administrator rights are needed. You can decline:
  everything else works without them, and the accessibility area says what is
  missing where it matters, with an Install button on the card.
  Later, `python -m courseforge tools` reports the same thing,
  `python -m courseforge tools --install --yes` does the install, and
  `python -m courseforge tools --ask-again` brings the first-run offer back.
- Optional, to convert old `.ppt` and `.doc` files: **Microsoft PowerPoint and
  Word** (any Microsoft 365 install), or **LibreOffice**. Without either, old
  files are listed and flagged but left for converting by hand.

## Setup

```bash
git clone https://github.com/billathekilla737/CourseForge-Design
cd CourseForge-Design
pip install -r requirements.lock
pip install -e .
```

`requirements.lock` pins hashes for the libraries that parse course files. Re-check with `python -m pip_audit -r requirements.lock` when you bump them.

Someone who does not use git can instead take
[the latest zip](https://github.com/billathekilla737/CourseForge-Design/archive/refs/heads/main.zip),
unpack it anywhere, and run `CourseForge Design.vbs`. Every update after that
is the button in the launcher window.

Copy the example config (only `base_url` needs changing if you are not at MGCCC):

```bash
cp config.example.json config.json
```

On Windows PowerShell: `Copy-Item config.example.json config.json`

Your Canvas token does **not** go in that file. Start the app and it will show a
**Connect to Canvas** button; paste the token there. It is checked against
Canvas, then stored encrypted under your user profile
(`%APPDATA%\CourseForge-Design\canvas.token.enc`, readable only by your Windows
account on this machine). A token saved by the old canvas-grader or CourseForge
tools is found and migrated the first time you save.

Check everything:

```bash
python -m courseforge doctor
```

To try it without touching a live course, follow "How to test this build" in
[CUT-LIST.md](CUT-LIST.md). [TEST-PLAN.md](TEST-PLAN.md) is Studio's full plan
and still has grading steps; skip those.

## The visit

For the hour an instructor spends with a designer on one course. **Visit** is
the first tab in every course, and none of it writes to Canvas.

Opening a course lands on its hub, and the **Visit** card leads it: where the
visit stands and the next step as its button.

**What the visit is for.** Starting a visit asks what the instructor needs
today: **Make this course accessible** or **Build this course**. Each has its
own path and the two are not mixed; **Switch** on the bar changes it mid-visit.
A visit for building follows the steps of Build a whole course (Set up, Outline,
Write, Sign off, Put it in Canvas, Wrap up) and is spent in Build, where the
strip under the area bar says what comes next.

**Picture descriptions.** A description written by Claude is a draft. It is not
in the file, and never goes to Canvas, until a person accepts it, changes it or
marks the picture as decoration: **Review picture descriptions** on the
PowerPoint, Word and PDF tabs shows one picture at a time with the text around
it. In a visit, drafts appear under Questions for the instructor to be checked
with them. **Report a bad description** saves the example on this computer
only (the data folder's `bad-descriptions`), for the developer; **Export as a
zip** makes one file to email. Nothing is sent anywhere by the program.

**The path.** A visit has an order, and every Visit screen shows it in a bar
under the tabs: **Get ready, Ask the instructor, Fix it, Sign off, Wrap up**,
each with where it stands ("2 questions to ask", "7 things found", "6 things
to approve"), and one line saying what to do next with the button that does
it. **Start the visit** and **End the visit** live in that bar. Starting takes
the instructor's name, marks where the summary begins, and goes straight to
the first thing to do with them (the questions, if there are any). On the step
you are on, the button offers the one after it, so no screen leads back where
you came from. "Fix it" has no finish line; move on when you have fixed what
you can today, and once the instructor has signed off the path goes on to
wrapping up. While a visit is in progress, the course's other areas
(Accessibility, Build, Tools) show a strip with **Back to the visit**, because
that is where the fixing happens.

1. **Get courses ready** (home page, under Across courses, or the button on a
   course's report card). Search for the visiting instructor's courses by
   name, course code or a pasted Canvas link and add them to the list; your
   own courses are folded away underneath. Ahead of the visit it reads the pages, downloads and
   checks the PowerPoint, Word and PDF files (converting old `.ppt` and `.doc`,
   and by default repairing copies of the PDFs here), and checks the syllabus
   for the required statements. Tick tomorrow's courses and start it before you
   leave; the CourseForge Design window has to stay open. A step that fails is
   named and the rest carry on. Pages that were already read are left alone,
   because reading them again clears a restyle in progress.
2. **Report card.** One page to open with: the score before and now, a short
   "start here" list, what was found in each kind of file in plain words, the
   syllabus statements, and how many questions are waiting. "Fix it" on the
   path lands on the "start here" list; each line opens the place to fix it.
3. **Questions for the instructor.** Everything only they can answer, one at a
   time: what a picture shows (they say it, you type it, **Tidy it with Claude**
   shortens it to a description of at most 110 characters that you can still
   edit), what an untitled slide is about, whether a bold line is meant as a
   heading. Answers are saved where Review and Upload already look, marked as
   written by a person, so a later "Describe images with Claude" leaves them
   alone. Answers about PDF pictures need one more click, **Write them into the
   PDFs**, which also checks the files again.
4. **Summary.** What was changed in Canvas during the visit (from the record),
   the score, what is still with the instructor and what is still with the
   designer. **Print or save as PDF**, or **Copy as text** for an email.

The Visit tab has four more parts, and the home page one:

5. **More checks.** Four things the accessibility scans do not look at. One
   button reads the course and saves the results on this computer.
   - *Files nothing links to*: course files that no page, assignment,
     discussion, quiz description, the syllabus or a module points at. Ask the
     instructor whether they are still used before fixing them. Quiz questions
     and announcements are not read, so a file used only there shows up too.
   - *Videos to check for captions*: every embedded or linked video with the
     page it is on. Whether a video has captions cannot be told from here, so
     each has a tick you set once you have looked.
   - *Links that do not work*: every outside link is tried, eight at a time,
     with an 8 second limit. Nothing but the request goes out: no Canvas token
     and no cookie, and an address on a local or private network is never
     opened. "Open it by hand" means the site turned the check away or was slow;
     the link may well work.
   - *Dates, terms and contact details*: an earlier term's name, a full date in
     an earlier year, office hours and email addresses. Only clear cases are
     listed; **This is fine** takes one off the list.
6. **Sign-off and undo.**
   - *Instructor sign-off* lists what is fixed on this computer and not in
     Canvas yet. The instructor's name, a tick and **Record the instructor's
     approval** keep who agreed, when, with which designer and to exactly what,
     in the course's visit folder and in the tamper-evident record. It is a
     record, not a lock: uploads still ask first, and work prepared after a
     sign-off is shown as not covered.
   - *Undo this visit* lists every change CourseForge made in Canvas since the
     visit started. **Undo this** puts one back; **Undo everything from this
     visit** walks them newest first. Each one shows the usual confirmation
     before anything changes, and the walk stops if you cancel. A change with
     no way back says why. Only the most recent restyle of the pages can be put
     back, because Restore keeps the originals of the last restyle only.
7. **Other sections.** When the instructor teaches several sections of one
   course (same course code, same term), the answers given here are carried to
   the files that are byte-for-byte the same in the other sections, so nobody
   is asked twice. A person's answer in the other section is never replaced.
   It writes to this computer only; upload the sections together from **ADA
   file compliance** or **Batch Course Restyle** on the home page.
8. **Status and follow-ups** (bottom of the report card). Where the course
   stands (not started, in progress, waiting on the instructor, done) and
   notes for later, each with an optional date. **Your course board** on the
   home page gathers them: follow-ups overdue or due in the next 7 days, then
   the courses by status. It is this designer's own board, kept on this
   computer.

A time estimate appears beside **Get them ready** once this computer has
prepared a course, worked out from how long earlier runs took.

Its files live in `<course>/visit/`: `prep.json`, `policies.json`, `ask.json`,
`session.json`, `sessions.json` (earlier visits), `checks.json`,
`checks-marks.json`, `signoffs.json`, `undone.json`, `board.json` and
`carried.json`. Beside the course folders: `visit-prep-history.jsonl` (how long
each prep took) and `visit-board-index.json` (the home page's board).

### Presenter view

**Presenter view** in the header (Alt+P) is for when the instructor is looking
at the screen, in the office or on a shared screen. Everything is a step
larger, before-and-after panes and the file viewers get more room, and what
only the designer needs is put away: folder paths on this computer, the Claude
model picker, the token button, the storage bar and the scrolling job log.
Buttons, confirmations and errors are never hidden. The choice is remembered.

### Open in Canvas

Pages, assignments, discussions, quizzes, Word and PowerPoint files and PDFs
each carry an **Open in Canvas** link, and the course's own page has **Open
this course in Canvas**. Each opens that item in a new tab, at the Canvas
address this app is connected to.

## Build a whole course

For the instructor who arrives with a course they have never taught and an
empty Canvas shell, with or without material. **Build > Build a whole course**.
You choose how far to go today, and can come back and go further:

| Level | What the instructor leaves with |
|---|---|
| **Skeleton** | A module for every week of the term, named with its dates from the college calendar (a week with no class gets its own module, so students see the gap), a syllabus, a Start Here page and a syllabus quiz. |
| **Outline** | The skeleton, plus a topic for each week (added to the module's name) and an overview page in every week. |
| **First weeks built** | The outline, plus the first weeks (you say how many) fully built: lesson page, assignment, quiz, and a discussion every other week. |
| **Full course** | Every week built, with a final exam in finals week and study guides for the midterm and the final. |

Four steps, the same at every level:

1. **Set up.** It fills the shell that already exists in Canvas; it never
   makes a new course. Find the shell from the home page (paste its Canvas
   link, or search by code or instructor). The form then opens filled in from
   Canvas: title, course code, section, who teaches it, how it meets (when the
   course's code or name says "(Online)" and the like, or its Canvas settings
   do), the start date and the course description. It also says whether the
   shell is empty or what it already holds. You choose the level and check
   the first day of class; **Change any of these** is there if Canvas has
   something wrong. Canvas does not give this app anyone's email, so that box
   stays optional. The last day and the days off come from the college
   calendar; give a number of weeks instead for an 8-week or 4-week term.
2. **Outline.** Add what the instructor brought (Word, PowerPoint, PDF or
   plain text, up to 10 MB each, or paste text); it is read on this computer
   and not uploaded to Canvas. Then a topic and "students can..." for each
   week: type them as the instructor talks, or **Ask Claude to propose the
   outline** and correct it together. A topic you typed is never replaced.
   Each week's ticks say which pieces it gets.
3. **Write.** Claude writes each piece in the school's page design, three at a
   time, from the outline and the matching part of the material. Each piece is
   an ordinary draft: open it to read it, edit it, fix its quiz questions, or
   write it again. It can be stopped and picked up later. With no material, the
   lesson pages are written from what is generally taught about the topic and
   leave marked blanks for the instructor's own examples: read them together.
4. **Put it in Canvas.** **Check what would happen** lists every module and
   piece. Then one confirmation. Everything is created unpublished unless you
   tick otherwise. New modules go after any already in the course; nothing in
   the course is deleted; an item this tool did not create is never changed,
   even one with the same name (it is listed as left alone); an existing
   syllabus is replaced only if you tick it, and is saved here first. Sending
   again adds nothing twice: only what is new or changed goes.

**A course the instructor already started.** When the shell already holds
work (modules, pages, an assignment, a quiz or two, files), the set-up screen
says what is there and asks which way to go:

- **Build on what is there.** The course is read onto this computer: its
  modules and what is in them, the words of every page, assignment, discussion
  and quiz, the syllabus, and the text of its Word, PowerPoint and PDF files
  (the 40 most recent, up to 10 MB each). Each module the instructor made is
  laid on a week of the term, by the number in its name ("Week 3", "Module 3",
  "Unit 3") or, with no numbers, by its order; change any of them in the
  outline's Week column. A "Start Here" or "Welcome" module is the plan's Start
  Here. A week gets only what its module lacks (a week with a quiz is not
  given a second one), its topic comes from the module's name and is never
  replaced, and Claude is shown the instructor's own material for that week
  and told to write beside it, not over it. When it goes to Canvas the new
  pieces join the instructor's module, new weeks' modules go straight after the
  week before, and the instructor's pages, assignments and quizzes are not
  changed. Their modules are renamed to the calendar names unless you untick
  that; their syllabus is kept unless you tick Syllabus.
- **Start fresh.** The old work is still read, as material for Claude to draw
  from, but the weeks start clear. At the last step, **Back up the course now**
  saves Canvas's own copy of the whole course on this computer, and **Clear
  out the old work** deletes the modules, pages, assignments, discussions and
  quizzes that were there. It lists every item and asks first; it is refused
  without a backup made in the last 24 hours, and refused outright if any
  assignment has work handed in. The course's files, its settings and anything
  built here are kept. Canvas will not delete the page set as the course home
  page; it is named and left. The way back is the backup: Roll back on the
  Record tab, or **Tools > Import**, puts the old work in again.

Either way it is the same course in Canvas. A new one is never made.

**When things do not go to plan.**

- *The level is changed later.* Going from Skeleton to Full course, or back,
  re-plans every week. Only a tick you changed yourself for a week is kept.
- *The dates were wrong.* Lay the term out again with the right first day: the
  modules are renamed, and an empty module left over from the earlier layout is
  removed (one with anything in it is named and left).
- *Canvas stops part way through.* What did go in is written in the Record,
  and the message says how much. Put it in the course again and it carries on;
  nothing is created twice.
- *Claude is not available.* The modules can still go in without any written
  piece, so the instructor leaves with the term's frame.
- *Claude's usage limit is reached.* The banner says so, and when it resets
  if Claude said; it is not a sign-in problem. Writing stops at the piece it
  was on, what is written stays, and **Write** carries on after the reset.
- *An old .doc or .ppt.* It is converted on this computer when Word,
  PowerPoint or LibreOffice is installed; otherwise the message says to save
  it as .docx or .pptx.
- *A published course.* The confirmation says what students will see at once
  (renamed modules; new items only if you ticked Publish).
- *Other sections of the same course.* Build one, then use **The
  instructor's other sections** on the last step (below).
- *A piece fails its checks.* **Fix them** on the Write step, or **Fix what
  the checks found** on the piece itself (below).
- *It went into the wrong course, or the instructor changes their mind.*
  **Visit > Sign-off and undo** takes that send back out (below).
- *A number of weeks.* It counts weeks with class in them; a week off in the
  middle is added on top. The line under the steps shows the first and last
  day, so check it against the college's calendar for a short term.

**The syllabus model.** New syllabi follow a model. Out of the box that is a
plain layout that leaves a marked blank where each college statement belongs
(accessibility, Title IX, academic integrity, attendance, withdrawal), because
the program must not invent policy wording. On the set-up screen, **Use its
syllabus as the model** reads one course's syllabus from Canvas and keeps it on
this computer (`syllabus-template.html` in the data folder, never in the
program): its sections and college-wide statements are then copied word for
word, and everything about that course and its instructor is replaced with the
new course's details or a marked blank.

**The term and how weeks are counted.** For a term the college calendar
lists (`knowledge/academic-calendar.md`), **Which term is this course in?**
offers each format with its dates (full term, 13-week, the 8-week and 4-week
sessions, face-to-face and online) and pre-picks the one that fits the course's
Canvas dates. Picking one fills the first and last day. For any other term,
type the dates. A typed number of weeks counts either weeks with class (a week
off is added on top) or weeks on the calendar (a week off is one of them).

**By weeks or by units.** *By units* makes one module for each unit instead of
each week: say how many units and, if they differ, how many weeks each runs.
Dates still come from the calendar, a week off inside a unit is noted on it,
and finals week keeps its own module. Each unit gets an overview, a lesson page
(or one for each week of the unit), an assignment, a discussion and a quiz.
Switching between weeks and units keeps what was typed for each.

**Fixing a piece that fails its checks.** No HTML editing is needed. What code
can fix exactly is fixed first (a second page title, line breaks Canvas
removes, colours that are not the school's, text too faint to read, missing
table headers). Claude is asked only for what is left, told to change no
words, and its answer is thrown away if any word a reader sees changed or the
piece got worse. A picture with no description is never guessed: the designer
types what it shows, or ticks that it is decoration. A piece edited by hand
asks before Claude touches it. Nothing is sent to Canvas.

**The instructor's other sections.** On the last step, the other sections of
the same course and term are listed (paste a link to add one). **Copy this
build** puts the plan, material and written pieces into each ticked section's
own build on this computer; each keeps its own section number, instructor,
syllabus, Start Here page and syllabus quiz (it asks about that section's own
syllabus). **Put it in the ticked sections** shows what
would happen in every section and asks once for all of them. A section whose
course changed since that question is skipped, not guessed at.

**Taking a build back out.** **Visit > Sign-off and undo** lists each send
with **Undo this**. It deletes only what that send created that is still
unpublished, has nothing handed in, and has not been changed in Canvas since
(for a quiz or discussion that is read from the assignment behind it, and an
item Canvas gives no "last changed" time for is kept, not deleted);
it deletes a module only when nothing else is in it, gives a renamed module
its old name back, and puts the old syllabus back only when Canvas still holds
the one it wrote. Everything else is left and named with the reason. The
written pieces stay on this computer, ready to go in again.

**On another computer.** The plan, the outline, what was read from the course
and the record of what was sent travel with the drafts in the designer's
Canvas files, so the build can be carried on from another PC signed in as the
same person. Material too large to carry is named on the Drafts tab; add those
files again there.

Afterwards: set due dates under **Tools > Due dates**, and publish each module
in Canvas when the instructor is happy with it. The plan lives in
`<course>/build/buildout/`.

## Old .ppt and .doc files

Ally marks the old binary Office formats down hardest, and nothing can check
or fix inside them, so the PowerPoint and Word tabs convert them.

1. **Fetch & scan** downloads each `.ppt` or `.doc` and converts it to `.pptx`
   or `.docx` on this computer, with PowerPoint or Word running in the
   background (the same converter as File > Save As), or LibreOffice when
   Office is not installed. The original download is kept beside it. A
   PowerPoint or Word you already have open is never closed.
2. The converted copy is scanned and fixed like any other file: alt text,
   slide titles, header rows, all in Review.
3. **Upload** replaces the old file everywhere in the course. It uploads the
   new file into the old one's folder, rewrites every page, assignment,
   discussion, quiz description and the syllabus that links to the old file so
   it links to the new one (and shows the new name), recreates each module item
   that opened the old file in the same place, pointing at the new one, and
   hides the old file. Nothing is deleted. The confirmation names how many
   links and module items will move, and any accessibility issues still left in
   the file: a converted copy goes up as soon as it passes every safety check
   (it opens; slides, text and pictures match), even with alt text still to
   write, because the old file in Canvas has those issues plus the old format.
4. **Put the originals back** undoes a replacement: the old file is shown
   again, the links and module items open it again, and the converted copy is
   hidden. Links are rewritten from what each page says now, so an edit made
   since is kept.

What it changes in Canvas is recorded beside the file (`replace.json`), so an
undo knows exactly which links and module items to move back.

## Viewing a file

Review on the PowerPoint and Word tabs has **View the deck** (or **View the
document**): page through the file inside the app, as it is now (for an old
format, as converted) or **with your fixes**, which builds the fixed copy on
this computer first and shows exactly what Upload would send. It is drawn by
the bundled `@silurus/ooxml` viewer (MIT), from the copy on this computer; no
fonts or anything else are fetched from the internet. It is close to how
Office shows the file, not identical: unusual fonts, SmartArt and animations
can look different, so it is for checking content and alt text, not for
proofing a design.

On the PDFs tab, every backed-up file has a **View** button: the original as
it came from Canvas, or the **Fixed** copy once Back up & fix has made one,
drawn by the bundled pdf.js from this computer. A scanned PDF looks like
pictures of pages, which is exactly why the Problem column calls it one.

## Running it

**Windows, no terminal:** double-click **`CourseForge Design.vbs`**. A small
window says it is running, with a button that opens the app in your browser.
Closing that window stops the server and any Claude work in flight.

**From a terminal:**

```bash
python -m courseforge serve      # http://127.0.0.1:8910
```

Run it from a normal terminal, not from inside a Claude Code session, so the
Claude CLI can see your login.

## From the command line

Every area's verbs are also commands, which is what the Assistant runs:

```bash
python -m courseforge a11y dump --course 734391
python -m courseforge a11y restyle --course 734391 --look clean
python -m courseforge a11y verify --course 734391
python -m courseforge a11y push --course 734391            # dry run
python -m courseforge a11y push --course 734391 --apply    # asks for a typed yes
python -m courseforge pdf fix --course 734391
python -m courseforge course due-dates --course 734391
python -m courseforge record --course 734391 --verify
python -m courseforge --help
```

A verb that writes to Canvas does nothing without `--apply`, and prints the plan either way.

---

## Configuration

`config.json` keys are documented inline in
[config.example.json](../config.example.json). The ones people change:

| Key | Default | Notes |
|---|---|---|
| `base_url` | `https://mgccc.instructure.com` | Your Canvas host |
| `enrollment_types` | `designer, teacher, ta` | Which of your roles list a course on the home page |
| `model` | `opus` | Model for Build and the fixers (`opus`, `sonnet`, `haiku`) |
| `describe_model` | `sonnet` | Alt text and image descriptions |
| `a11y_look` | `clean` | Restyle look; `clean` scores zero advisory flags in Ally |
| `pdf_jobs` | `0` | PDF engine worker processes; 0 = CPU count minus 2 |
| `assistant_ask_timeout_s` | `1200` | An unanswered Allow/Deny is a Deny after this long |
| `allow_canvas_writes` | `true` | Hard read-only lock when `false` |
| `audit_to_canvas` | `true` | Keep the record of actions in your own Canvas user files |
| `llm_backend` | `cli` | `api` switches to an API key (hosted build; see below) |

`CANVAS_TOKEN`, `CANVAS_BASE_URL` and `CANVAS_GRADER_PORT` override the file.

---

## Updating

Updates install themselves. Each time the launcher window opens it asks GitHub
for the head of `main` before it starts the server. If there is a newer
version it says *Updating*, writes the new files into the install folder and
restarts itself into them, usually within a few seconds. Then it starts as
normal. It does this before the server runs because that is the one moment
nothing is open: no draft half-written and no browser tab on the old front end.

The version line always shows the build, for example
`version 2.0.0a1 (56c6def) · up to date`. The seven characters in brackets are
the commit. When someone reports a problem, that line says exactly what they
are running. Right after an automatic update it says *updated just now*.

It never holds the launch:

* If GitHub has not answered within 15 seconds, the app starts as it is and
  tries again next launch. An install that has already started is waited for,
  so the folder is never left half old and half new.
* Offline, rate-limited, or any other failure: the app starts as it is and the
  version line says *update check failed*.
* If the install itself fails, the app starts the copy it has, the version line
  says *the automatic update did not install*, and the **Update** button stays
  so it can be tried again by hand.
* A restarted copy never updates again in the same launch, so a bad update
  cannot turn into a restart loop.

With `auto_update` off, the launcher only checks and shows the **Update**
button. Pressing it shows what changed since your copy, **Update now** fetches
it, and **Restart now** starts the new copy.

What an update never touches:

* `config.json` — your port, models and settings;
* `data/` — every draft, backup and record;
* your Canvas token, which lives outside the folder entirely;
* `.git`, if this copy is a checkout.

It also refuses to run at all on a checkout with uncommitted changes, and says
which files are in the way. Use `git pull` there instead.

The repository is public, so checks need no GitHub account or token. GitHub
allows 60 unsigned checks an hour from one network address. Each launch uses
one or two, so a campus sharing one address has plenty, and hitting the limit
only means that launch starts without updating.

### Settings

| Key | Default | What it does |
|---|---|---|
| `check_updates` | `true` | Whether the launcher looks at all |
| `auto_update` | `true` | Install a newer version at launch. `false` leaves only the **Update** button. Set it on a machine you develop on if you would rather `git pull` yourself |
| `update_repo` | `billathekilla737/CourseForge-Design` | Pinned. Any other value is refused |
| `update_branch` | `main` | Which branch counts as current |

A colleague who was handed a folder needs no GitHub account, no git and no
terminal for any of this. Studio's repository is refused as an update source, so a Design install never
turns into Studio.

### Publishing a new version

The source is the repository at
[billathekilla737/CourseForge-Design](https://github.com/billathekilla737/CourseForge-Design).
That is what every install checks. Pushing `main` publishes:

```bash
git push origin main
```

Nothing else is needed -- no tags, no release notes, no uploaded files: the
button reads the commit subjects between the user's version and the branch head.

Every push to `main` reaches every designer the next time they open the
launcher, so push only what works. Keep unfinished work on another branch until
it is ready. The updater copies files and does not run pip, so if a change adds
a package to `requirements.lock`, tell designers to re-run the install line
from the README once.

The repository must never carry student data or a token, and neither must
its history. `config.json`, `data/` and every token are gitignored, which is what
keeps that true.

## Colours

The UI wears Mississippi Gulf Coast Community College's colours, taken from the
[MGCCC Graphic Standards](https://mgccc.edu/wp-content/uploads/2026/07/GRAPHIC-STANDARDS-MGCCC.pdf),
page 8. Every token lives in the top `:root` block of `courseforge/web/style.css`
and its `prefers-color-scheme:dark` twin.

| Token | Value | Source |
|---|---|---|
| `--navy` | `#041E41` | MGCCC Navy, PANTONE 282 (official) |
| `--gold` | `#FFB819` | MGCCC Gold, PANTONE 1235 (official) |
| `--azure` | `#57C1E8` | Azure Blue, PANTONE 2985 (secondary) |
| `--grey` | `#C1C6C8` | Grey, PANTONE 428 (secondary) |
| `--edit` (links) | `#006BA6` | the college site's link blue `#007BBB`, one step darker |
| `--sans` / `--serif` | Arial / Georgia | the standards' web fonts |

How they're used. The rule of thumb: **brand colours mark things; they are
not the colour of everything.** Surfaces are neutral, so navy and gold read as
the college rather than as wallpaper.

- **Surfaces:** light mode is a faint sand white (`--bg` `#F7F6F2`, panels
  white, lines `#E3E0D8`); dark mode is warm charcoal (`--bg` `#131416`,
  `--panel` `#1C1D20`). Dark mode used to be navy throughout, which made the
  whole app read blue.
- **Navy** is the header (with its gold rule, in both themes), the hub's course
  band, and in light mode the primary buttons (white text). Inside the header
  the tokens take dark values so every child reads light-on-navy.
- **Gold** is the highlight: selected rows and soft backgrounds are a pale gold
  in light mode (`#FDF2D9`, the website's `#FFEFCE` family) and a dark gold tint
  in dark mode (`#2C2614`). In dark mode gold is also the primary button, with
  the page colour as its text, and the focus ring.
- **Gold is never text on a light surface, nor a fill under white text.** It
  is 1.7:1 on white; azure is 2.1:1. Both pass 8:1 on navy and on the dark
  charcoal, so they appear as text only there. A gold fill under dark text is
  fine.
- **Blue** is kept where it does a job: links (`--edit`), and the
  Accessibility area's own colour.
- **Zones** are deep enough for white text in light mode: Accessibility
  `#00609A` (azure), Build `#7A5600` (gold), Tools `#4F4D48` (warm grey),
  Assistant `#23407A` (navy), Record `#00687A` (teal). In dark mode they are
  `#6CC8F0`, `#FFB819`, `#C9C5BD`, `#A9C4F2` and `#7FD9D3`.

Every text pair meets WCAG AA (4.5:1) and every tab underline, focus ring and
button edge meets 3:1, in both themes and inside the navy header. Check a new
colour against `--bg` and `--panel` before adding it. The college logo and sun
icon are not drawn anywhere: the standards forbid recreating them.

## Layout

```
CourseForge Design.vbs   double-click launcher (hidden console)
run.cmd                  terminal launcher
courseforge/             the app
  server.py              local HTTP API, background jobs, the confirm gate
  routing.py, areas.py   how the areas plug in
  canvas*.py             Canvas client; canvas_policy.py decides what each area may touch
  llm.py                 one seam for every model call (claude_cli.py locally, claude_api.py hosted)
  secrets.py             encrypted token storage
  audit.py               the chained record of what was done, and its Canvas copy
  a11y/ docs/ pdf/ content/ courseops/ assistant/   the areas
  record/                the record of actions
  hub/                   the home page, course search and the course hub
  knowledge/             the remediation, style and Canvas-API knowledge the tool and the Assistant follow
  web/                   the UI (vanilla JS, no build step)
skill/                   the Claude Code skill the Assistant loads
docs/                    manuals, contracts, the school deployment plan
legacy/                  the PowerShell verbs and desktop apps this replaced
tests/                   python -m unittest discover tests
data/                    everything downloaded or produced (gitignored)
```

## Hosting it for a school

The local build uses your Claude Code login and stores work on your machine. A
school-hosted build swaps in an API key, Postgres, single sign-on and a worker
queue behind the same code. The design, the data model, the security controls
and a phased rollout are in [DEPLOYMENT-SCHOOL.md](DEPLOYMENT-SCHOOL.md).

## Documentation

- [CUT-LIST.md](CUT-LIST.md): what was taken out of Studio, and how to test this build
- [RECORD.md](RECORD.md): the record of actions, and how to check it
- [UI-DESIGN.md](UI-DESIGN.md): how the UI is organised
- [AREA-CONTRACT.md](AREA-CONTRACT.md) and [FRONTEND-CONTRACT.md](FRONTEND-CONTRACT.md): how to add an area
- [MIGRATION.md](MIGRATION.md): from canvas-grader and CourseForge
- [DEPLOYMENT-SCHOOL.md](DEPLOYMENT-SCHOOL.md): the hosted build
- [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md): licences of the PDF tools (PyMuPDF is AGPL; read before redistributing)
- `courseforge/knowledge/`: the ADA remediation playbook, the style guide, the Canvas API silent-failure catalogue, the academic calendar, SLO alignment
