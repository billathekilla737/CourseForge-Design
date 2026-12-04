# CourseForge Design

An app for the college's instructional designers. It runs on the designer's own
computer and uses Claude (AI) to help an instructor fix, restyle and build their
Canvas course, with the designer driving and the instructor sitting beside them.

It is built from CourseForge Studio, the instructor's version, with grading and
everything about students taken out. It never downloads a roster, a submission
or a grade. See [docs/CUT-LIST.md](docs/CUT-LIST.md) for what was removed, what
stays, what's coming next, and how to test this build.

## What it does

| Tab | What it's for |
|---|---|
| **Accessibility** | Fixes pages, PowerPoints, Word files and PDFs to meet ADA and Ally standards. |
| **Build** | Drafts pages, assignments, quizzes and study guides in the college's style, then places them in a module. Everything it writes goes through the humanizer. |
| **Tools** | Lays due dates onto the term calendar, backs up or copies a course, tidies the course menu, and aligns learning outcomes. |
| **Assistant** | Ask for a change in plain English. It asks before it changes anything. |
| **Record** | A log of every change made in the course, and who made it. |
| **Reports** | A before-and-after accessibility score, and a check that the syllabus has the statements the college requires. |

## How it works for a designer

- **Find the course.** The home page lists the courses you're enrolled in as
  designer, teacher or TA. When someone walks in, type their course name, code
  (`ENG 1113`), their name, or the Canvas course id into **Find a course**.
- **Your own accounts.** Each designer signs in with their own Canvas token and
  their own Claude subscription. Instructors never hand over a key.
- **Your work is kept in your Canvas files.** Drafts and the record of changes
  are saved to your own Canvas user files, so another computer you sign in on
  can pick them up.
- **The instructor approves every change.** Nothing changes in a Canvas course
  until it is confirmed.

## What you need

- A Windows PC
- [Python 3.10 or newer](https://www.python.org/downloads/). When installing, check **Add Python to PATH**.
- [Claude Code](https://claude.com/claude-code), installed and signed in
- A Canvas access token (the app shows you how to get one)

## Install (one time)

1. [Download the ZIP](https://github.com/billathekilla737/CourseForge-Design/archive/refs/heads/main.zip) and unzip it anywhere.
2. Open the folder that has **CourseForge Design.vbs** in it.
3. Click the folder's address bar, type `cmd`, and press **Enter**. A black window opens.
4. Paste this line into it and press **Enter**:

   ```
   python -m pip install -r requirements.lock
   ```

## Start it

1. Double-click **CourseForge Design.vbs**.
2. In the small window that opens, click **Open CourseForge Design**.
3. First time only: click **Connect to Canvas** and paste your token.

Closing the small window shuts the app down. Design runs on port 8910, so it can
sit beside CourseForge Studio (port 8900) on the same computer.

**Updates:** automatic. Each time the small window opens it checks this
repository, and if there is a newer version it installs it and restarts itself
before anything else starts. The version line shows which build you are on
(for example `version 2.0.0a1 (56c6def) · up to date`). Quote it when you
report a problem. Design only ever updates from this repository, never from
Studio.

**Something not working?** Open the black window again (Install, step 3) and run
`python -m courseforge doctor`. It checks your Canvas token, your Claude login
and the optional tools.

## Learn more

- [The cut list: turning Studio into Design](docs/CUT-LIST.md)
- [The Record, and how to check it](docs/RECORD.md)
- [Everything else: setup from git, command line, settings, developer notes](docs/ADVANCED.md)
