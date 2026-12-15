# Adding to "Build a whole course"

The build-out (Build > Build a whole course) takes a course from an empty or
half-started Canvas shell to a skeleton, an outline, the first weeks or the
whole term. This is the contract for a feature module added to it. Read
`docs/VISIT-EXTENSIONS.md` first: its audience and its rules apply here word
for word.

## The rules that do not move

1. **No student data.** Only `app.content` (the content-scoped client). Never a
   roster, a submission, a grade or an enrolment. `canvas_policy.py` is not to
   be loosened.
2. **Every Canvas write asks first and is written down.** A write runs in a
   job behind `req.app._gate(kind, payload, sentence, req.confirm, detail=...,
   what=...)`, and afterwards `ledger.record(course_dir, "build", sentence,
   url=..., count=..., kind=..., undo={"route", "body"})`. The page reaches it
   only through `runJobConfirmed`. A check that changes nothing needs no gate.
3. **WCAG AA in light and dark.** Colour tokens from `style.css` only; no hex
   or rgb of your own. Keyboard operable, labelled, nothing by colour alone.
4. **Plain language.** The reader is an instructional designer with an
   instructor beside them. No "dry run", "manifest", "push", ids or paths.
5. **Stdlib and what is already installed.** No new packages, no CDN.
6. **No browser pop-ups.** No `alert`, `confirm` or `prompt`.

## Where things are

| File | What it holds |
|---|---|
| `courseforge/content/buildout.py` | the plan, the calendar, the outline, writing, sending |
| `courseforge/content/existing.py` | reading a course that already has work in it; starting fresh |
| `courseforge/content/buildout_routes.py` | routes under `/api/build/{cid}/course` |
| `courseforge/web/js/buildout.js` | the tab's page |
| `data/<course>/build/buildout/` | `plan.json`, `material/`, `existing.json`, `existing/`, `sends.json` |

Useful calls, all stable: `buildout.load(build)`, `buildout.save(build, plan)`,
`buildout.status(app, cid)`, `buildout.planned_items(plan)`,
`buildout.modules(plan)`, `buildout.teaching_weeks(plan)`,
`buildout.canvas_facts(app, cid)`, `buildout.content_hash(draft)`,
`buildout.folder(build)`, `buildout._lock(build)`, `BuildDir(app.course_dir(cid), cid)`
with `.drafts()`, `.draft(id)`, `.save_draft(d)`, `.delete_draft(id)`.
Each written piece is a Build draft whose record carries
`buildout: {key, week, role}`; the plan's `items[key].draft_id` points at it and
`sent[key] = {at, hash, url}` says it is in Canvas.

## A server module

One file, `courseforge/content/<name>.py`, imported in
`content/__init__.py` (already there: `buildout_copy`, `unsend`, `repair`).
It registers its own routes when imported:

```python
from ..routing import HTTPError, route

@route("POST", "/api/build/{cid}/course/<name>", "build")
def handler(req):
    ...
    return req.job("build.course.<name>", job)     # job(log) -> dict
```

A sentence meant for the person is raised as `ValueError` inside the module and
turned into `HTTPError(400, ...)` or `courseops.common.Refused(...)` (inside a
job) at the route.

## A page script

`courseforge/web/js/<name>.js`, loaded after `buildout.js` (the tags are in
`index.html` already for `buildout_copy.js` and `buildout_repair.js`, with
`css/buildout_copy.css` and `css/buildout_repair.css`). It paints into a box
on one of the steps:

```js
(function () {
  'use strict';
  Studio.buildout.canvasExtras.push((cid, st, el, tools) => {
    // st is buildout.status(); el is this feature's own box on the step.
    // tools.repaint() draws the step again with a fresh state.
  });
  // or Studio.buildout.writeExtras for the Write step
})();
```

Page globals, as in `visit.js`: `$`, `esc`, `api`, `runJob`,
`runJobConfirmed`, `askConfirm`, `setStatus`, `announce`, `firstLine`, `pill`,
`fmtDate`, `emptyState`, `S`, `Studio`. Reusable classes: `boPanel`, `gwH`,
`bdActs`, `btn` (`primary`, `danger`, `ai`, `sm`), `hint`, `muted`, `callout`
(`bad`, `ok`), `applyList` (`li.planned`, `li.done`, `li.bad`), `gwTableWrap` +
`gwTable`, `tick`, `boMaterial`.

## Tests

`tests/test_buildout.py` has the fixtures: `Base` (a temp store, a fake app, a
stand-in drafter so no model is called) and `Canvas` (a fake Canvas that
records every write). `tests/test_buildout_existing.py` has `Started`, a course
an instructor already put work in. unittest, no network, no model call:
`python -m unittest tests.test_<name>`.
