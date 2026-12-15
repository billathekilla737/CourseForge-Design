# Academic calendar (term scheduling + due dates)

This reference fixes the term anchor dates (start, finals, breaks) used to compute
due dates, and states the default due rule that `scripts/Compute-DueDates.ps1`
applies. It pairs with `scripts/Set-DueDates.ps1`, which writes the computed dates
onto a course's assignments and quizzes.

## Source of truth (re-check yearly)
The authoritative dates are the MGCCC academic calendar:
**https://mgccc.edu/about/academic-calendar/**

These dates SHIFT every academic year (a term start can move several days, breaks
land on different weekdays, finals weeks move). Treat the values below as a
**snapshot for Fall 2026 only**. Before scheduling any term, open the calendar page,
confirm the start / finals / break dates for that specific term and format, and
update this file. Do not assume last year's offsets carry forward.

## MGCCC term formats
A course is offered in one of several **formats**; each has its own start date,
number of instructional weeks, and finals window:

- **Full-term (15-week)** — the standard semester.
- **1st 8-week (1st term)** — the first half of the semester.
- **2nd 8-week (2nd term)** — the second half of the semester.
- **13-week** — a late-start full-ish term.
- **4-week** — short intensive (e.g. intersession / mini-term).

Face-to-face and online sections of the "same" term can start on **different days**
(online sections often start a few days after the face-to-face start). Always pull
the row that matches BOTH the term and the delivery mode.

## Fall 2026 anchor dates (snapshot)
Start dates:
- **Full-term & 1st-term FACE-TO-FACE start:** Thursday, August 20, 2026.
- **Online 15-week start:** Monday, August 24, 2026.
- **13-week start:** Tuesday, September 8, 2026.
- **2nd 8-week start:** Wednesday, October 14, 2026.

Breaks (no class):
- **Labor Day:** Monday, September 7, 2026.
- **Fall Break:** Monday-Tuesday, October 12-13, 2026.
- **Thanksgiving:** Monday-Friday, November 23-27, 2026 (a full no-class week).

Finals:
- **Full-term finals:** December 7-11, 2026 (grades due Friday, December 11 at noon).
- **1st-term (1st 8-week) finals:** October 8-9, 2026.

### Online / eLearning terms (source: https://mgccc.edu/elearning/elearning-calendar/)
Online sections are scheduled from the **eLearning calendar**, which is a DIFFERENT page
from the main academic calendar and lists each online term's own begin/end. These rows do
not publish a finals *window*; they publish a single **"Classes End & Grades Due"** date,
and that is the hard deadline to schedule against. Verified for Fall 2026 on 2026-08-18:

| Online term | Begins | Ends / grades due |
|---|---|---|
| August 15-week | Mon Aug 24 | ends Thu Dec 3; grades due Fri Dec 4, noon |
| August 8-week | Mon Aug 24 | ends Thu Oct 15; grades due Fri Oct 16, noon |
| August 4-week | Mon Aug 24 | ends Thu Sep 17; grades due Fri Sep 18, noon |
| **September 13-week** | **Tue Sep 8** | **classes end & grades due Fri Dec 11, noon** |
| September 4-week | Mon Sep 21 | ends Thu Oct 15; grades due Fri Oct 16, noon |
| October 8-week | Mon Oct 19 | ends Thu Dec 10; grades due Fri Dec 11, noon |
| October 4-week | Mon Oct 19 | ends Thu Nov 12; grades due Fri Nov 13, noon |
| November 4-week | Mon Nov 16 | ends Thu Dec 10; grades due Fri Dec 11, noon |

Other September 13-week milestones: 90% refund Fri Sep 18, mid-term grades posted
Fri Oct 16, last day to request a withdrawal Tue Nov 3.

**Trap:** a Canvas course's `end_at` is the padded ACCESS end and can sit two weeks past
the real deadline (course 735790 had `end_at` = Dec 24 against a Dec 11 noon grade
deadline). Never schedule a final from `end_at`. Place the final far enough before the
grades-due date to actually grade it.

When calling `Compute-DueDates.ps1`, pass these as:
- `-StartDate` = the start row that matches the term + mode (e.g. `2026-08-24` for the
  online 15-week).
- `-FinalsEnd` = the last day of the finals window (e.g. `2026-12-11` full-term).
- `-Breaks` = the break ranges, e.g.
  `'2026-09-07','2026-10-12..2026-10-13','2026-11-23..2026-11-27'`.

## Machine-readable term calendar
The scripts read the block below to look up a term's instructional anchors WITHOUT
asking the instructor. `scripts/Get-TermCalendar.ps1` parses the first fenced
`json` code block in this file, infers the term name from a start date
(month >= 8 -> "Fall <year>", months 1-4 -> "Spring <year>",
months 5-7 -> "Summer <year>"), and returns that term's `finalsEnd` + `breaks`.

`finalsEnd` is the LAST day of the full-term finals window (the instructional end),
NOT the Canvas course `end_at` (which is the padded access-end, e.g. Dec 25). Break
entries are either a single `yyyy-MM-dd` day or a `yyyy-MM-dd..yyyy-MM-dd` range, the
same format `Compute-DueDates.ps1 -Breaks` accepts. Re-check and extend yearly.

```json
{
  "Fall 2026": {
    "finalsEnd": "2026-12-11",
    "breaks": ["2026-09-07", "2026-10-12..2026-10-13", "2026-11-23..2026-11-27"],
    "formats": [
      {"id": "f2f-full", "label": "Full term, face-to-face", "start": "2026-08-20", "end": "2026-12-11", "online": false},
      {"id": "f2f-8wk-1", "label": "1st 8-week, face-to-face", "start": "2026-08-20", "end": "2026-10-09", "online": false},
      {"id": "f2f-13wk", "label": "13-week, face-to-face", "start": "2026-09-08", "end": "2026-12-11", "online": false},
      {"id": "f2f-8wk-2", "label": "2nd 8-week, face-to-face", "start": "2026-10-14", "end": "2026-12-11", "online": false},
      {"id": "online-aug-15wk", "label": "August 15-week, online", "start": "2026-08-24", "end": "2026-12-03", "online": true},
      {"id": "online-aug-8wk", "label": "August 8-week, online", "start": "2026-08-24", "end": "2026-10-15", "online": true},
      {"id": "online-aug-4wk", "label": "August 4-week, online", "start": "2026-08-24", "end": "2026-09-17", "online": true},
      {"id": "online-sep-13wk", "label": "September 13-week, online", "start": "2026-09-08", "end": "2026-12-11", "online": true},
      {"id": "online-sep-4wk", "label": "September 4-week, online", "start": "2026-09-21", "end": "2026-10-15", "online": true},
      {"id": "online-oct-8wk", "label": "October 8-week, online", "start": "2026-10-19", "end": "2026-12-10", "online": true},
      {"id": "online-oct-4wk", "label": "October 4-week, online", "start": "2026-10-19", "end": "2026-11-12", "online": true},
      {"id": "online-nov-4wk", "label": "November 4-week, online", "start": "2026-11-16", "end": "2026-12-10", "online": true}
    ]
  },
  "Spring 2027": {
    "finalsEnd": "2027-05-07",
    "breaks": ["2027-01-18", "2027-02-08..2027-02-09", "2027-03-15..2027-03-19", "2027-03-26"]
  },
  "Summer 2027": {
    "finalsEnd": "2027-08-06",
    "breaks": ["2027-05-31", "2027-07-05..2027-07-09"]
  }
}
```

If a term is NOT present in this block, `Get-TermCalendar.ps1` returns nothing and
the caller must fall back to asking the instructor for finals + breaks.

`formats` (optional, per term) lists the term's formats with their first and last
day of class, so "Build a whole course" can offer "Which term is this course in?"
instead of a typed date. They are copied from the dates above and nothing else:
face-to-face starts from "Fall 2026 anchor dates", the 1st 8-week end from its
finals (Oct 9), the full-term end from full-term finals (Dec 11); online rows from
the eLearning table, where the end is the "classes end" date, not the later
grades-due date. The 2nd 8-week and 13-week face-to-face rows end on the full-term
finals end (Dec 11), since this file gives them no finals of their own: re-check
both against the college calendar. A term with no `formats` (Spring 2027 and
Summer 2027 for now) offers none, and the dates are typed.

## DEFAULT due rule
`Compute-DueDates.ps1` lays the instructional weeks onto consecutive calendar weeks
starting from the term start and assigns due dates by this rule:

1. **Each instructional week's items are due the MONDAY AFTER that week, at 23:59**
   (11:59 PM) — that is, the Monday that begins the next calendar week. (Both the
   weekday and the time are overridable: `-DueWeekday`, `-DueTime`.)
   - **Week-1 anchor:** Week 1's due day is the chosen weekday (default Monday) that
     is the FIRST such weekday MORE THAN 6 days after the start date, so Week 1
     always gets a full first week. This makes the schedule independent of the
     start's day-of-week: a Thursday face-to-face start (Aug 20) and the Monday
     online start (Aug 24) produce the SAME due-date table.
2. **Skip any calendar week that is entirely a break.** Thanksgiving week
   (Nov 23-27) is a full no-class week, so the instructional weeks step over it and
   resume the following week.
3. **If a computed due-Monday is itself a holiday** (Labor Day, a Fall Break day),
   shift it forward to the next non-holiday weekday.
4. **The LAST module (the final) is due on the finals-window end date at 23:59**, not
   on a Monday — e.g. the full-term final lands on December 11.

The exact weekly cadence this produces is a sane default, **not gospel** — the
instructor approves the table before it is applied. Show the week-by-week table,
get sign-off, then run `Set-DueDates.ps1` (dry-run first).
