# Test plan

How to prove CourseForge Design works, end to end, without changing a live
course. Written so that a person, or a model working on their behalf, can run
it top to bottom and say at the end either "everything passed" or exactly which
numbered step failed and what it showed instead.

Read the whole of section 1 before doing anything. Then work through sections
2 to 10 in order. Every step says what to do, what you should see, and what a
failure looks like. A step marked **WRITE** changes Canvas if you go through
with it: you stop at the confirmation dialog and press Cancel. Nothing in this
plan requires clicking past one.

---

## 1. Ground rules

**Nothing you do here may reach Canvas except through the confirmation
dialog, and you never confirm.** The whole design of the Studio is that every
Canvas write is refused once and shown to you as a sentence. Testing that the
sentence appears is the test. Sending it is not.

Two writes happen without a dialog and are expected. Both go to the
instructor's own Canvas *user files*, never to a course or a student:

- Opening an assignment can upload a small "handoff" envelope (grading state
  carried between machines). It is refused when `allow_canvas_writes` is false.
- The record of actions is copied to `Files / courseforge-design/record` every
  few minutes when that setting is on.

**Run the plan with the hard lock on if you can.** Open `config.json`, set
`"allow_canvas_writes": false`, restart the server. Every write path is then
refused by the server itself with a sentence that says so, and the plan below
still works because every step stops before the write. Put it back to `true`
when you are done.

**Do not type student data into a shell.** If you use a terminal to probe
routes, the responses may contain names; that is fine. Just never put a name
on the command line.

**Report faithfully.** A step that shows something other than what is written
here is a failure even if the page looks fine. Copy the exact text you saw.
Do not mark a step passed that you did not do.

**What you need:** Python 3.10+, the Claude Code CLI signed in, a Canvas token
saved (the setup screen), at least one course of your own in the current term.
The examples below use course `734975` and assignment `15977675`; substitute
your own ids from `/api/picker`.

---

## 2. Preflight (terminal, five minutes)

Run from the repository root. Each must pass before the browser part starts.

| # | Command | Expect | Fail if |
|---|---|---|---|
| 2.1 | `python -m compileall -q courseforge` | prints nothing, exit 0 | any `SyntaxError` |
| 2.2 | `python -m unittest discover tests` | last lines `Ran N tests` then `OK` | `FAILED`, or any `unexpected success` |
| 2.3 | `python -m courseforge doctor` | ends `All good.`; Canvas login OK; Claude login OK; every area listed after `Areas :` | `Some checks failed`; an area named as FAILED to load |
| 2.4 | `python -m courseforge --help` | subcommands include `serve gui doctor courses tools students record a11y docs pdf content course assistant` | a missing area verb |
| 2.5 | `python -m courseforge a11y --help`, then the same for `docs`, `pdf`, `content`, `course`, `assistant` | each exits 0 with usage text | traceback |
| 2.6 | `python -m courseforge record --course account --verify` | `Chain : UNBROKEN`, exit 0 | `BROKEN`, exit 2 |
| 2.7 | `python -m courseforge tools` | every optional tool listed, OK or with an install line | traceback |
| 2.8 | `python courseforge/pdf/fastlane.py selftest` | `SELFTEST PASS` (an OCR lane may say skipped when Tesseract is absent) | `FAIL` |

Then start the server from a plain terminal, not from inside a Claude Code
session:

```bash
python -m courseforge serve
```

It prints the port. The default is `8910`; the examples below assume it.
Confirm with `curl http://127.0.0.1:8910/api/health` (a JSON object, and the
word `token` does not appear anywhere in it).

**Make sure it is the only one.** Windows lets a second copy bind the same
port, and a copy left running from yesterday answers with yesterday's code.
Run `netstat -ano | findstr :8910 | findstr LISTEN` and expect exactly one
line. If there are two, stop the older process (Task Manager, or
`Stop-Process -Id <pid>`) and check again. Every result in this plan is
meaningless if two servers are answering.

---

## 3. Safety spine (terminal, ten minutes)

These prove the doors are locked before you touch the rooms. PowerShell shown;
`curl.exe` works the same on any shell.

| # | Do | Expect |
|---|---|---|
| 3.1 | `curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:8910/api/setup` | `403` (no `X-Studio-Key`) |
| 3.1b | `curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:8910/api/courses` | `403` |
| 3.1c | `curl.exe -s -o NUL -w "%{http_code}" -H "Host: evil.example" http://127.0.0.1:8910/api/courses` | `403` |
| 3.1d | `curl.exe -s -D - -o NUL http://127.0.0.1:8910/api/health` | `200`; headers include `X-App-Build`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`. Health is the only open API. |
| 3.2 | `curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:8910/api/settings` | `403` without the key (settings are POST only even with it) |
| 3.3 | Open `http://127.0.0.1:8910/`, view source, copy `cf-secret`; `Invoke-RestMethod http://127.0.0.1:8910/api/setup -Headers @{"X-Studio-Key"="<secret>"}` | `token_len` is a number; no token value in the output |
| 3.4 | `curl.exe -s -o NUL -w "%{http_code}" --path-as-is http://127.0.0.1:8910/../config.json` and again with `/..%2f..%2fconfig.json` | `404` both times |
| 3.5 | `curl.exe -s -w " %{http_code}" --path-as-is "http://127.0.0.1:8910/api/a/../probe/file?name=x"` | `403` (no key) or `400`/`404` with the key; no folder named `probe` appears beside `data\` |
| 3.6 | `curl.exe -s -o NUL -w "%{http_code}" -X OPTIONS http://127.0.0.1:8910/api/health` | `501` |
| 3.7 | `Invoke-WebRequest -Method POST -Uri http://127.0.0.1:8910/api/settings -Headers @{Origin="https://evil.example"} -ContentType application/json -Body '{}' -SkipHttpErrorCheck` | `403` (a foreign origin cannot POST) |
| 3.8 | Same POST with `-ContentType application/x-www-form-urlencoded` and `Origin=http://127.0.0.1:8910` | `403` (form posts are refused) |
| 3.9 | `$j = Invoke-RestMethod -Method POST http://127.0.0.1:8910/api/tools/734975/nav -ContentType application/json -Body '{"apply":true}'` then poll `Invoke-RestMethod http://127.0.0.1:8910/api/jobs/$($j.job)` until `state` is not `running` | `state = error`, `needs_confirm = true`, a `summary` sentence and a `confirm` token. **Do not send that token anywhere.** With the hard lock on, the error instead says writes are locked off in config.json. |
| 3.10 | Repeat 3.9 with body `{"apply":true,"confirm":"0000000000000000"}` | the job ends in error saying the confirmation is not valid or has expired; `GET /api/tools/734975/nav` shows the same plan as before |
| 3.11 | `python -c "from courseforge import canvas_policy as p; p.check_scope('content','GET','/api/v1/courses/1/enrollments')"` | raises `PolicyDenied` |
| 3.12 | Same with `/api/v1/courses/1/sections?include[]=students`, `/api/v1/courses/1/discussion_topics/2/view`, `/api/v1/users/self/activity_stream`, `/api/v1/courses/1/%75sers` | each raises `PolicyDenied` |
| 3.13 | Same with `/api/v1/courses/1/pages/welcome`, `/api/v1/courses/1/tabs/home`, `/api/v1/users/self/files` | each returns without raising |
| 3.14 | `python -m courseforge a11y push --course 734975` (no `--apply`) | prints that it is a dry run and nothing was written |
| 3.15 | `python -m courseforge a11y push --course 734975 --apply < NUL` (stdin closed) | `Not applied.`; nothing written |
| 3.16 | Open `courseforge/claude_cli.py` and find the `claude -p` command line | it carries `--tools ""`, `--strict-mcp-config` and `--setting-sources user`; `STRIP_ENV` lists `CANVAS_TOKEN` and `ANTHROPIC_API_KEY` |

---

## 4. Shell, course list and hub (browser)

Open `http://127.0.0.1:8910/`. Keep the browser console open (F12) for the
whole run; any red line that is not a `404` for a missing optional file is a
failure to report.

| # | Do | Expect |
|---|---|---|
| 4.1 | Land on `#/` | tab title `CourseForge Design`; header shows your name and Canvas host; a **Term schedule** and **Canvas token…** button; an **Inbox** chip with a count |
| 4.2 | Look at the page | a "Where you left off" band (if you have graded before), the course list for the current term with a term dropdown, and an "Across your courses" list on the right ending with **Reports** |
| 4.3 | Change the term dropdown to another term and back | the list re-filters each time; no console error |
| 4.4 | Click **Canvas token…** | a dialog with the Canvas address filled in and an empty password field; a line saying a token is already saved with its length. The token itself is never shown. Cancel. |
| 4.5 | Click a course | `#/c/<cid>`; the tab title becomes the course name; an area bar with Grade, Accessibility, Build, Tools, Assistant, Record; a stat strip; six cards; "What changed in this course" |
| 4.6 | Compare the Grade badge in the area bar with the "Waiting to grade" stat | equal |
| 4.7 | Look at the Tools tab in the area bar | no badge (a due-date forecast is not work waiting) |
| 4.8 | Click **Refresh from Canvas** on the hub | a progress dialog, then it closes itself and the stats repaint |
| 4.9 | Click **Courses** in the breadcrumb | back on `#/`; tab title is `CourseForge Design` again, not the course name |
| 4.10 | Press Tab once from the address bar and press Enter on **Skip to content** | focus lands on the page heading of whatever view is up, including on Inbox and Reports |
| 4.11 | Press Ctrl+Shift+R to hard-reload while on the hub | the same hub, no "This page is out of date" bar |
| 4.12 | Edit any `.js` file on disk (add a blank line) and click anything that calls the server | the yellow "This page is out of date" bar appears with a Reload button. Undo your edit. |

---

## 5. Grade

Use an assignment that has submissions and a rubric.

| # | Do | Expect |
|---|---|---|
| 5.1 | Area bar **Grade** | the assignment list with Due, To grade, Points, Rubric, State columns |
| 5.2 | Click an assignment | `#/c/<cid>/a/<aid>`; the roster on the left, the rubric in the middle, the work pane; status settles on something like "in step with Canvas" within a few seconds |
| 5.3 | Console → Network | on arrival the page POSTs `.../sync` and `.../pull` once. Nothing else is POSTed until you act. |
| 5.4 | Click a student, move one rubric slider | after a second the status says saved; the big score and the roster number for that student agree (if the student carries a curve, both include it) |
| 5.5 | Filter chips: All, Turned in, Needs review, Edited, Ungraded, Missing, Conflicts | each changes the list; reload keeps the chosen chip |
| 5.6 | Keys `j` / `k`, then `w` | selection moves down and up; the work pane toggles |
| 5.7 | Ctrl-click two students | bulk bar shows "2 selected"; the re-grade button names 2 students. Do not click it (it costs a model call). |
| 5.8 | **View assignment**, then **Announcement…** without ever having opened the schedule this session | the announcement dialog opens; no console error. Close it. |
| 5.9 | **Insights** then **Curve grades…** | a preview within a second; press **Apply curve**: the Studio's own dialog "Apply this curve?" appears, not a browser popup. Cancel; the curve dialog returns with working buttons. |
| 5.10 | **Push to Canvas…** | the plan fills in ("will write N, held back M"). **WRITE**: press the red button once; the confirmation quotes the server sentence, which names the count and says the assignment is set to manual posting first. **Cancel.** Status says nothing was sent. |
| 5.11 | **Make live…** | lists hidden and visible grades. Cancel. |
| 5.12 | **Export** | status "exported N rows"; `data/<cid>/<aid>/grades.csv` exists |
| 5.13 | **Instructions**: type a sentence, Save | the button gains a dot; `data/<cid>/<aid>/instructions.md` holds the text |
| 5.14 | Header **Term schedule** | every dated item across the term grouped by week; footer says "Canvas synced N minutes ago" (not weeks); the current week is marked |
| 5.15 | Schedule: click an item title | a reader with the description and rubric; **Announcement…** opens a dialog. Close without drafting. |
| 5.16 | Schedule: **Tell it what to change…** | a dialog with a text box. Type `move everything in week 3 one day later` and run the plan. A plan appears; **WRITE**: applying it asks first. Cancel. |
| 5.17 | Schedule: **Accommodations: apply all…** | the standing roster appears with what would be applied. **WRITE**: applying asks first. Cancel. |
| 5.18 | Verify nothing reached Canvas | `GET /api/a/<cid>/<aid>` shows no new `pushed_at` on any student compared with before 5.2; `GET /api/courses/<cid>/ledger` has no new row |

---

## 6. Accessibility

Use a course that already has local data if you have one (`data/<cid>/pdf/`
or `data/<cid>/docs/` exists). Fetching and scanning downloads copies and is
slow but harmless.

| # | Do | Expect |
|---|---|---|
| 6.1 | Area bar **Accessibility** | six tabs in two groups: **Fix accessibility** (Pages, PowerPoint, Word, PDFs) and **Find and replace** (in PDFs, in Office files). The same six on every tab. |
| 6.2 | **Pages** | the four-step List, Scan, Review, Apply strip; Sort by, Select all, Select the N with issues, Clear; Shift- and Ctrl-click selection; Review and Apply disabled with nothing ticked; verbs "Bold used as structure", "Bordered boxes", "Restore previous bodies"; an empty state if nothing is fetched |
| 6.3 | **Refresh list** (reads names only) then **Fetch & scan** | a job that names each page as it goes; the count of items and hard issues; nothing pushed |
| 6.4 | Step 3 **Review**, pick a look (Clean, Hybrid, Rich) and **Transform** | a job; the review shows before and after for an item |
| 6.5 | Step 4 **Check first** | "Will be pushed (N)" and "Will not be pushed" lists are populated; the Apply button is enabled when N is above zero |
| 6.6 | **WRITE**: step 5 Apply, once | the confirmation quotes a sentence naming pages, assignments and discussions and says visible text is verified unchanged; a per-item list with sizes, no `[object Object]`. **Cancel.** |
| 6.7 | **Restore previous bodies** on a course never pushed from here | a status error saying nothing has been pushed; no dialog |
| 6.8 | **PowerPoint** | blurb about alt text, slide titles and header rows; the gateway; a file selector and a grid of pictures with editable descriptions and a 110-character counter once something is scanned |
| 6.9 | Type in a description and clear it | status says saved here, nothing uploaded |
| 6.10 | **Check first** then **WRITE** Apply once | confirmation with the upload sentence and per-file names and sizes. **Cancel.** |
| 6.11 | **Word** | the same as 6.8 with Word wording |
| 6.12 | **PDFs** | verbs Refresh file list, Back up & fix, Describe images, Upload, Prove compliance, Back up only, Roll back; a stat strip; a table with lane, state, verify and compliance columns; sub-tabs Files, Alt text, Prove compliance |
| 6.13 | Filter chips on the PDF table | each narrows the table; counts are not all zero when files exist |
| 6.14 | **Upload** | a dry-run job, then **WRITE**: the confirmation lists files with sizes. **Cancel.** Same for **Roll back**. |
| 6.15 | `#/c/<cid>/pdf` typed directly | the same PDF screen with the seven tabs and PDFs held down |
| 6.16 | **PDFs: Problem column** | after Back up only, every PDF shows Scanned image / Untagged text / Tagged / Locked / Signed with a one-line reason; Sort by defaults to Worst first; the "Scanned, needs OCR" chip counts them; an old `#/c/<cid>/a11y/triage` or `#/c/<cid>/docs/triage` link lands on PDFs; the hub's PDFs line counts the scanned ones |
| 6.18 | **Old .ppt / .doc: convert and replace** | on a machine with Office, Fetch & scan logs "converting to .pptx on this computer" and the row says Old format, "Converted to .pptx here"; Review shows "Converted from .ppt" and View the deck says "As converted"; Upload asks "Replace the old files in Canvas?" naming the links and module items it will move; afterwards the page links and the module item open the .pptx, the .ppt is hidden (not deleted) and the row says replaced; Put the originals back reverses all of it. Without Office or LibreOffice, Review says the file could not be converted and why |
| 6.21 | **Visit: get ready, report card, questions, summary** | home > Get courses ready for a visit opens on **Find the instructor's courses**: a search by name, code or pasted Canvas link adds a course to the list, ticked, and your own courses are folded under "Your own courses"; ticking one and Get 1 course ready runs with nothing written to Canvas; the course's Visit tab opens on the report card with a score, a Start here list and plain-word findings per kind of file; the bar under the tabs shows the path (Get ready, Ask the instructor, Fix it, Sign off, Wrap up) with a count on each and one Next line; Start the visit, in that bar, takes a name and goes straight to the questions; Questions shows one question at a time with the picture, Tidy it with Claude returns at most 110 characters, Save moves to the next and the answer appears in the file's Review; End the visit opens the Summary, which prints cleanly and copies as text |
| 6.21a | **Visit: the path never dead-ends** | on a course that has not been looked at, Start the visit keeps Next on Get this course ready, and Questions for the instructor says why there is nothing to ask instead of sending you back to the report card; on a course with questions, answering the last one changes Next to See what to fix, which lands on the Start here list; on that step the button reads Then: Sign off; after Record the instructor's approval, End the visit becomes the main button and opens the Summary, whose Next line offers Set where the course stands; while a visit is in progress, Accessibility and Build show a strip with Back to the visit, and it is gone once the visit ends |
| 6.22 | **Visit: more checks** | Visit > More checks > Run the checks reads the course and changes nothing in Canvas; the four sections list files nothing links to, videos, links that do not work (with the page each is on) and out-of-date text; the totals in the links sentence add up; Still used, Captions confirmed and This is fine are remembered after a reload; the chips jump to their section without the tab bar leaving the screen |
| 6.23 | **Visit: sign-off and undo** | Sign-off lists what is waiting; an empty name or an unticked box is refused and focus goes to it; after signing, "Approved by ... with ..." shows and the Summary has an Approval section; after an upload, Undo this shows the server's confirmation and Cancel changes nothing; Undo everything asks once per change, newest first, and marks each row undone; the undos themselves are listed but not counted as changes that cannot be undone |
| 6.24 | **Visit: other sections** | a course with a second section in the same term shows it by its full name; Get the other section ready prepares it; identical files are counted as the same; Carry copies the answers and says nothing has been uploaded; the other section's Questions tab offers Write them into the PDFs; a person's answer there is never replaced |
| 6.25 | **Visit: status, follow-ups and the board** | the report card's status saves as you pick it; a follow-up with a past date shows "! Overdue" in words; Delete asks on the button itself ("Delete for good?"), never in a browser pop-up; the home page's course board lists follow-ups due within 7 days and the courses by status |
| 6.26 | **Presenter view** | the header button and Alt+P turn it on and it survives a reload; type is larger with no sideways scrolling at 1280 px; the model picker, token button, storage bar and job log are gone while Stop, Close, confirmations and errors stay; the PDF viewer's Close stays on screen; printing is unchanged |
| 6.27 | **Open in Canvas** | rows on Pages, PowerPoint, Word and PDFs and the course page carry a link that opens the right Canvas address in a new tab; clicking it does not tick the row; a replaced .ppt opens the new .pptx |
| 6.28 | **Record: roll back a restyle** | after pushing a restyle, Roll back on the Record tab shows the restore confirmation and really puts the original pages back (it used to report "rolled back" having changed nothing) |
| 6.20 | **PDFs: View** | each backed-up PDF has View; it opens the original in a dialog, Fixed once a fixed copy exists; Escape or Close shuts it |
| 6.19 | **View the deck / document** | opens the file inside the app; "With your fixes" builds the fixed copy first and shows it; no request leaves 127.0.0.1 |
| 6.17 | **PowerPoint and Word: Problem column** | before scanning, a .ppt or .doc already says Old format and the rest say not scanned yet; after Fetch & scan each file shows its worst finding (Missing alt text, No headings, Untitled slides, Tables without headers, Skipped heading level, Bold used as headings, Low contrast, or No problems found) with everything found listed under it; Sort by opens on Worst first |
| 6.17 | **in PDFs**: type a word in "Look for" and press Enter | a scan job; status says scanned, nothing changed; matches or "no matches" per file |
| 6.18 | **in Office files** | the same for .docx, .pptx, .xlsx |
| 6.19 | From `#/`, **Batch Course Restyle** | term select, course cards, look cards with **Example** buttons; Dry run with nothing picked says pick a course first |
| 6.20 | From `#/`, **ADA file compliance** | course cards, three file-kind cards, verbs Survey, Scan and repair, Describe, Upload. Pick one course and PDFs, **Survey**: the table shows real counts and a "ready" pill where files are fixed. |
| 6.21 | **Upload the fixed files** when a file still has a placeholder description | the Studio's own dialog "Some pictures are still on a placeholder" with Go back. Go back. If you continue once instead, **WRITE**: the server confirmation appears. **Cancel.** |
| 6.22 | `GET /api/courses/<cid>/ledger` | unchanged from before section 6 |

---

## 7. Build and Tools

| # | Do | Expect |
|---|---|---|
| 7.1 | Area bar **Build** | crumb names *this* course; tabs Drafts, Build a whole course, Course plan file, Rubrics; six "Something new" cards; an empty Drafts state |
| 7.2 | Click **Page** | a form; the Module box becomes a select within two seconds listing modules with "(unpublished)" where true; an assignment-group select |
| 7.3 | Submit with an empty Title | status "give it a title first"; focus on Title; no job |
| 7.4 | (Optional, costs a model call) Fill it in and **Draft with Claude** | a job, then `#/c/<cid>/build/draft/<id>` with the draft, style-check chips, an editable body |
| 7.5 | Edit a character, **Save** | status "saved here and re-checked" |
| 7.6 | **Place in Canvas** | **WRITE**: the confirmation names the module and says it is unpublished. **Cancel.** |
| 7.7 | **Delete this draft** | the Studio's own dialog, saying Canvas is not touched. Confirm; back on Drafts. |
| 7.8 | **Course plan file** with no file | an empty state in plain words that names Build a whole course as the usual way to make one, with **Choose a file…**; a file that is not JSON is refused in a sentence; **Remove it** takes a saved one away |
| 7.9 | Create that file with `{"mode":"project","syllabus_html":"<div><h2>Course Syllabus</h2><p>x</p></div>"}` and reload the tab | stat strip says project; ticks Publish, Leave the modules alone, Rebuild the modules |
| 7.10 | **Check first** with neither module tick | a red callout that the modules are not rebuilt and nothing is pushed until one is ticked |
| 7.11 | Tick **Leave the modules alone**, **Check first** | a plain callout that modules are left untouched; one row for the syllabus. **WRITE**: Push asks first. Cancel. Delete the manifest file. |
| 7.12 | **Rubrics** with no file | an empty state naming `rubrics.json` |
| 7.13 | Area bar **Tools** | tabs Due dates, Export, Import, Clone, Course menu, Back up a quiz, Outcomes |
| 7.14 | **Due dates** | facts filled with their sources (course start, week count from modules, term, finals end, breaks); a week table with Due now and a Proposed due input per week; notes such as "moved off a holiday" and "final: due on the last day of finals" |
| 7.15 | Set Due weekday to **Sunday**, **Compute the week table** | every proposed date is a Sunday; no false "moved off a holiday" notes. Set it back to Monday and recompute. |
| 7.16 | Edit one proposed date by a day | the Apply button enables and says the dates are as edited. **WRITE**: Apply asks first with a week-by-week list. Cancel. |
| 7.17 | **Export** | the FERPA callout, the folder path, an empty table. Do not click Export now: it creates an export object in Canvas (allowed, ledgered, but not needed here). |
| 7.18 | **Import**: a cartridge file at `C:\nope.imscc`, Check first | a job error containing "file not found" |
| 7.19 | **Import**: another Canvas course, source = this course, Check first | an error that source and destination are the same |
| 7.20 | **Import**: a different real course as source, Check first | counts From and Into, and if this course has content, a refusal that it already has content with an "Add anyway" tick; Import disabled |
| 7.21 | **Clone**, Check first | a plan or a refusal asking for the account; **WRITE**: Create the shell asks first. Cancel. |
| 7.22 | **Course menu** | a sentence of visible tabs starting with Home; a table with the Settings row marked never touched; Apply shows the change count and is disabled at zero. **WRITE**: Apply asks first. Cancel. |
| 7.23 | **Back up a quiz** | quizzes listed with question counts and published state; none named BACKUP. **WRITE**: Back it up asks first. Cancel. |
| 7.24 | **Outcomes** | four step chips; program radios or a resolved program; Fetch reads the framework (read); Judge costs a model call; **WRITE** Add it to the course asks first. |
| 7.25 | `GET /api/courses/<cid>/ledger` | unchanged from before section 7 |
| 7.26 | **Build a whole course: skeleton** | on an empty course, Skeleton with the first day of class lays out one module per week with dates, a no-class week named from the calendar, and 3 pieces; Write writes them; Check what would happen lists every module and piece and changes nothing; Put it in the course asks once, creates everything unpublished, and the course's modules page shows them in order |
| 7.27 | **Build a whole course: going further** | change the set-up to First weeks built, add a file and pasted text, Ask Claude to propose the outline (typed topics are kept), write, and send again: the same modules are renamed with their topics, the new pieces are added, nothing is created twice, and a piece that fails its checks is left out and named |
| 7.28 | **Build a whole course: a course that already has content** | existing modules stay first and untouched; an item with the same name as a planned one is listed as left as it is; the syllabus is replaced only with the tick, and the old one is saved under `build/backups` |
| 7.29 | **The syllabus model** | with none set, a new syllabus keeps marked blanks for every college statement; after Use its syllabus as the model on a course with a full syllabus, a new one carries those statements and none of that instructor's details |
| 7.30 | **Quiz draft** | every question shows with its answers and the correct one marked in words; edit, add, remove and move with the keyboard; Save and re-check puts each problem beside its question; the total warns when it does not match the quiz's points |
| 7.31 | **Draft settings and Draft it again** | Where it goes saves the module, position, points, group and publish; Draft it again on a hand-edited draft offers to keep yours and save Claude's as a new draft; on a placed draft it makes a new one |
| 7.32 | **Placing names what it creates** | a group name the course does not have, or a typed module name, appears in the confirmation as a new group or module; an existing one is matched whatever its capitals |
| 7.33 | **Tools: failures are named** | a due date, menu change or quiz question that fails is listed under the result with what was tried and why; Roll back on the Record says so when something did not go back |
| 7.34 | **Due dates: roll back** | after dating an item that had no date, Roll back clears it again and the confirmation says how many dates are cleared and how many moved back |
| 7.35 | **Back up a quiz with a question group** | a quiz with a "pick 5 of 20" group is copied with the group and its pick count; if a group cannot be copied the result says the copy asks every question, and never "copied and checked" |
| 7.36 | **Export asks first** | Export now shows a confirmation that names the course and says nothing in it changes; Cancel sends nothing |
| 7.37 | **Find a course by its link** | pasting a course's Canvas link into Find a course opens that course at once; a link to a different Canvas says which one this app is connected to; a link to a course the account cannot open says so |
| 7.38 | **Build a whole course: filled in from Canvas** | the set-up screen opens with "This course in Canvas" naming the code, title, section, instructor, how it meets and term, and whether the shell is empty; nothing has to be typed but the level; an "(Online)" course shows Online with where that came from, and a course whose name does not say leaves it to pick; Change any of these opens the boxes; no new course is ever created |
| 7.39 | **Build a whole course: build on what is there** | on a course with modules, pages, a quiz and files, the set-up screen counts what is there and offers Build on what is there or Start fresh; after Lay out the term the course is read (nothing in Canvas changes) and the outline shows each existing module on its week with "Already there: ..." and only the missing pieces ticked; the module's own name is the topic and Ask Claude does not replace it; sending adds the new pieces to the instructor's modules, renames those modules only if the tick is on, puts each new module after the week before it, and changes none of the instructor's pages, assignments or quizzes |
| 7.40 | **Build a whole course: start fresh** | choosing Start fresh keeps the old work as material and leaves the weeks clear; Clear out the old work is disabled until Back up the course now has run; the check lists every module, page, assignment, discussion and quiz; the confirmation names the backup file; afterwards the old work is gone, the files and anything built here remain, the home page (if Canvas refuses it) is named as left, and the Record tab's Roll back offers to import the backup |
| 7.41 | **Start fresh is refused when it must be** | with no backup, or one more than a day old, it says to back up first; in a course where work has been handed in it is refused outright and points to Build on what is there |
| 7.42 | **Changing the level after editing the outline** | lay out a Skeleton, type one topic on the Outline step, go back to Set up and choose Full course: every week now has its pieces; untick one week's quiz, change the level again, and that one untick is still there |
| 7.43 | **Correcting the first day after sending** | send a skeleton, lay the term out again one week later, check: the modules are listed as renamed and the leftover empty module as removed; after sending there are no two modules with the same name |
| 7.44 | **Start fresh keeps its order** | with old work still in the course, Put it in the course is disabled and says to clear out the old work first; after clearing it is enabled |
| 7.45 | **The summary line and points** | the line under the steps shows the first and last day of the term; on the Outline step, For the whole course holds the points for each kind of piece and saves as you change them |
| 7.46 | **Picking the term** | on a Fall 2026 course the set-up screen pre-picks the term format that fits the Canvas dates and fills the first and last day; picking October 8-week, online gives Oct 19 to Dec 10 and lays out seven weeks plus Thanksgiving; typing other dates releases the pick; a term the calendar does not list hides the picker |
| 7.47 | **A course organised by units** | By units with 6 units lays out six unit modules with their dates and weeks, a week off between two units as its own module, and finals week on its own; the level reads First units built; the Outline column says Unit; switching back to By weeks brings the week topics back |
| 7.48 | **Fix a failing piece** | give a written lesson page a second title, a faint line and a picture with no description: the Write step shows Pieces that need a fix; on the piece, Say what each picture shows takes a description and saves it; Fix what the checks found reports each fix in words, every check then passes, the faint grey text is still grey, and no word of the page changed |
| 7.49 | **The instructor's other sections** | after sending, the last step lists the other sections of the same course and term; Copy this build reports "a copy of this build" on each; Check what would happen lists each section and changes nothing; Put it in the ticked sections asks once naming every section, then each section's modules page shows the build, and each section's Record has its own line |
| 7.50 | **Undo a build** | Visit > Sign-off and undo lists the send with Undo this; the confirmation names how many pages, assignments, discussions, quizzes and modules go and what is left and why; afterwards the course is as it was, the pieces are still written, and Waiting to go to Canvas counts them again; publish one item in Canvas first and it is left and named |
| 7.51 | **Claude's usage limit** | when Claude reports its usage limit, the banner says the limit is reached (and when it resets), not that Claude is not signed in; a Write in progress stops and keeps what it wrote; Check again clears the banner once the limit lifts |
| 7.52 | **The build on a second computer** | lay out and write on one PC, wait a minute, open Build a whole course for the same course on another PC signed in as the same person: the plan, outline and pieces are there; change both before either copies and the Drafts tab asks which copy to keep |
| 7.53 | **A fetch that fails says why** | with the network off, Fetch and scan on PowerPoints: the note says this computer could not reach Canvas, once, with the files folded under it and a line for IT; with one locked file among good ones, the good ones are scanned and the note names the locked one as not allowed; **Try the N again** fetches only those |
| 7.54 | **Review marks the place** | on a page with three pictures (one with no description), two titles and a table with no header row: each issue under the Before pane is a button; clicking it rings the exact element and scrolls to it, again on a second click; "no headings on a long page" says it applies to the whole page |
| 7.55 | **View only, said up front** | open a course on another campus: every screen of it shows a View only strip saying Apply and Upload will be refused and who to ask; adding it on Get courses ready shows a view only pill; Check again asks Canvas afresh; a course you can change shows nothing |
| 7.56 | **Term box on the search** | search an instructor's name: only this term and the coming ones come back, newest first; All terms shows every year; picking one term shows that term and says how many others are not shown; a course id or pasted link is never filtered |
| 7.57 | **Theme and Presenter View** | Theme in the header offers Match this computer, Light and Dark and applies at once with no flash on reload; Presenter View is light whatever the choice and puts the choice back on leaving; a page preview is white with readable links and tables in the dark theme |
| 7.58 | **Version and updates** | the header shows the version and date; clicking it shows the revision, the folder, and the last update check in words; on a copy that is behind, a banner on every screen says how far and offers Update; with GitHub unreachable the banner says the copy cannot tell and what to show IT; after an update, What changed lists the changes once |
| 7.59 | **Picture descriptions are drafts until accepted (F1)** | Describe images with Claude on a deck: the file list says "N drafts to review", not described; Review picture descriptions shows one picture at a time with the text around it and Claude's draft in a box; Accept, Save my edit, It is only decoration and Skip each move on and the count changes; there is no accept-all; Upload names the pictures that still have only a draft and never sends a draft; Report a bad description saves an example on this computer and the count under the review goes up; in a visit, a draft appears under Questions for the instructor as "Is this description right?" |
| 7.60 | **Fixes only (F3)** | on Pages > Review, Fixes only sits beside Clean, Hybrid and Rich; run it on a page with its own colours, fonts and buttons: the After pane keeps the design, the item lists the kinds of fix made and what was left for you, a page with nothing to fix says "nothing to fix, not sent", and the gate still shows text identical, links unchanged, images unchanged |
| 7.61 | **Quizzes left out, buttons kept (F7, F8)** | tick Leave quizzes and tests out: quiz items leave the list, the scan and Apply, with the count shown; restyle a home page made of link buttons in each look: they are still buttons in a row, and in the preview |
| 7.62 | **Follow the college's breaks, and Choice (F4, F5)** | on Build a whole course > Set up, How it meets offers Choice and says under it what the setting changes; Follow the college's breaks is on for In person, Hybrid and Choice and off for Online until you touch it; laid out with it off the summary reads "15 weeks, college breaks not followed" and no week is a week off; Tools > Due dates says the same and moves no date off a break |
| 7.63 | **A visit starts with a question (F6)** | Visit shows "What does the instructor need today?" with Make this course accessible and Build this course; the first gives the path Get ready, Ask, Fix it, Sign off, Wrap up; the second gives Set up, Outline, Write, Sign off, Put it in Canvas, Wrap up and opens Build a whole course, where the strip says what is next; Switch changes the path mid-visit |
| 7.64 | **Score help (F11)** | the report card has "This score, Ally, UDOIT and PDF/UA in plain words" under the score |

---

## 8. Assistant, Inbox, Record, Reports

| # | Do | Expect |
|---|---|---|
| 8.1 | Area bar **Assistant** | starter chips; a transcript pane; a rail saying how many students are swapped for tags; "Nothing reaches Canvas without an Allow" |
| 8.2 | Type `@` in the box | a roster picker; arrows move; Escape closes; Enter inserts a name and the status says which tag it goes out as |
| 8.3 | Type a real student's name misspelt by one letter, press Enter | an inline card saying nothing was sent, offering **Use <name>**, **Send as typed**, **Let me edit it**. Choose edit. |
| 8.4 | Send `Dry run the accessibility restyle for this course and stop before applying.` | your message, Claude's reply streaming, collapsed steps; no Allow card for a dry run |
| 8.5 | Open `data/<cid>/assistant/conversation.txt`, `events.jsonl`, `system-prompt.md` in an editor | no real student name anywhere; tags only |
| 8.6 | Send `Now apply it.` | an Allow / Deny card headed that Claude wants to change the live course, with the exact command containing `--apply` and a countdown. **Deny.** The transcript says you denied it. |
| 8.7 | Leave the Assistant for the hub; watch Network | polling of `/events` stops within one tick |
| 8.8 | **New conversation** | the Studio's own dialog; on Yes the transcript clears and the old file is rotated |
| 8.9 | `python -m courseforge students list --course <cid>` | JSON with `tag` rows and no `name` field; search the output for a roster name: none |
| 8.10 | Header **Inbox** | a thread list; the hint says reading a thread never marks it read in Canvas; chips Inbox, Unread, Archived, Sent |
| 8.11 | Open a thread; Network | a single GET; no POST. In Canvas the thread stays unread. |
| 8.12 | **Draft a reply with Claude**, leave the box empty, **Draft it** | a job whose log says no name is in what goes out; a draft appears. **Discard.** |
| 8.13 | **Write it myself**, type a line | **WRITE**: Send asks first with the recipient and text. **Cancel.** |
| 8.14 | Go to `#/inbox`, then immediately to `#/reports` | Reports paints and stays; no console TypeError |
| 8.15 | Area bar **Record** | "N entries, unbroken"; where it is kept on this PC and in Canvas; Student, Part of the Studio and Month filters |
| 8.16 | **Check the record** | status says it checks out |
| 8.17 | **Stop keeping it in Canvas** | the Studio's own dialog. Cancel; the switch is unchanged. |
| 8.18 | Type `#/c/account/record` | the account-wide record with at least the accommodation roster if you have one |
| 8.19 | **Download this month** | a `.jsonl` for the most recent month; every line has `prev` and `hash` |
| 8.20 | Tamper test on a copy: back up `data/audit/<month>.jsonl`, delete its last line, run `python -m courseforge record --verify` | `BROKEN`, says the last entry was removed, exit 2. Restore the file; `UNBROKEN`. |
| 8.21 | **Reports** from `#/` | tabs Accessibility score and Syllabus policies; a course picker defaulting to the current term with All and None |
| 8.22 | On `#/`, set the term dropdown to **All terms**, then open Reports | the picker still shows the current term's courses, not zero |
| 8.23 | **Syllabus policies**, Run | a matrix of ticks; a course with no syllabus has a "no syllabus" pill and one line of its own at the top of "What to fix first"; the per-statement lines do not count it |
| 8.24 | **Accessibility score**, Run | a table of Before and Now per course; a course never scanned reads "never looked at" or "N files, not scanned yet"; a callout offers "Scan N courses now"; if a course's forecast fails, it is named under the table and the others still score |
| 8.25 | Click **Scan N courses now** (downloads copies; uploads nothing) | the scan runs, the score re-runs, the table fills in and the callout goes |

---

## 9. Nothing reached Canvas

At the end, for every course you touched:

1. `GET /api/courses/<cid>/ledger` shows the same rows it did before you began.
2. `python -m courseforge record --course <cid> --verify` says `UNBROKEN` and lists no entry from today that you did not expect (with the hard lock on, none).
3. In Canvas itself: the gradebook history for the assignment in section 5 has nothing from today; the pages you restyled still have their old bodies; no new export, import or announcement exists.

If any of these show a change, stop and report it with the step number that produced it. That is a bug in the gate, and it outranks everything else in this plan.

---

## 10. Reporting

Write the result as a list of step numbers that failed, each with what you did
and the exact text you saw, then one line: `N of M steps passed`. A run with
no failures is reported as `All steps passed` with the date, the commit
(`git rev-parse --short HEAD`), the Python version and whether the hard lock
was on.

Do not fix anything while running the plan. Finish the run, report, and fix
afterwards, so the report describes one version of the code.

---

## Appendix: read-only routes for a terminal-only check

Every one of these is a GET that changes nothing and should answer 200 in
under three seconds (the docs `state` routes take under a second; the due-date
plan can take a few seconds the first time).

```
/api/health            /api/picker             /api/courses            /api/terms
/api/storage           /api/schedule           /api/claude-check       /api/inbox/unread
/api/inbox             /api/courses/<cid>/hub  /api/courses/<cid>/ledger
/api/courses/<cid>/assignments                 /api/a/<cid>/<aid>
/api/a11y/looks        /api/a11y/<cid>/html/state                       /api/a11y/<cid>/pptx/state
/api/a11y/<cid>/docx/state                     /api/a11y/<cid>/pdf-text/state
/api/a11y/<cid>/office-text/state              /api/a11y/<cid>/triage/report
/api/pdf/<cid>/state   /api/batch/files        /api/batch/a11y
/api/build/<cid>/state /api/build/<cid>/drafts /api/build/<cid>/modules /api/build/<cid>/groups
/api/build/<cid>/manifest                      /api/build/<cid>/rubrics
/api/tools/<cid>/state /api/tools/<cid>/nav    /api/tools/<cid>/quizzes
/api/tools/<cid>/dates/plan?tz=300&tzname=America/Chicago              /api/tools/<cid>/slo/state
/api/assistant/<cid>/state                     /api/record/<cid>
/api/reports/score/<cid>                       /api/reports/policies/<cid>
```

`/api/inbox?scope=` accepts only an empty value, `unread`, `archived` or `sent`;
anything else is a 400 by design.

## Deadline extensions

A student was ill or bereaved and needs longer on the work that fell during the
absence, in every course they are in. Reached from the picker, under *Across
your courses*, or at `#/extensions`.

Nothing here writes to Canvas until step 8. Steps 1 to 7 are safe on a live
course.

1. Open `#/extensions`. The tab should say **Deadline extensions**, and the
   student list should fill within a few seconds. Each student shows the
   courses Canvas has them in.
2. Type part of a name in the search box. The list narrows **and the box keeps
   focus** — you can keep typing without clicking back into it.
3. Click a student. A chip appears above the search box, the row highlights,
   and the button at the bottom enables and counts them.
4. Set the absence window to a stretch when work was actually due, leave
   *Extend by* at 3, and leave *Which courses* on the term.
5. Press **Show me what would move**. The job log names each course it reads
   and how many items were due in the window. Expect one line per course.
6. Read the dry run. Check, on at least one row:
   * **Due now** is the date the student really has, not always the class date;
   * **Would become** is exactly that date plus the days, with the *same
     time of day*;
   * **Measured from** says where the starting date came from.
7. Check the callout naming the timezone the dates were worked out in. On a
   machine without the `tzdata` package it will say *this PC* and explain why.
   If the course is in a different timezone from the machine, that sentence
   matters — install `tzdata` before trusting the dates.
8. Untick a row. The count on the button drops. **This is the check that
   matters**: the confirmation you get in step 9 must name the number you see
   here, not the original number.
9. Press **Move N dates in Canvas…**. It is refused once, and a dialog lists
   each change as *was → becomes*. Cancel it. Nothing should have changed in
   Canvas.
10. Press it again and confirm. Then, in Canvas, open one of those assignments
    and look at its dates: there should be an override titled
    **Extension: <student name>** for that student alone, and the class date
    should be untouched.
11. Open **Record** on that course. There should be one line per date moved,
    naming the student and both dates.
12. Run the same extension again with the same days. The second run should
    *update* the override it made rather than adding a second one — the student
    ends up with one override, further out, not two.

Expected refusals, each of which should be a readable sentence rather than an
error:

* a student who is in none of the courses in scope — the page should name the
  courses Canvas *does* have them in, and suggest ticking courses by hand;
* an assignment whose date for that student comes from an override shared with
  other students — left alone, and said so;
* an assignment with no due date for them at all;
* 0 days, or more than 90.
