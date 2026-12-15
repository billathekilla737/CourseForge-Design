# Adding a feature to the Visit area

The Visit area (`courseforge/visit/`, `web/js/visit.js`) is the hour an
instructor spends with an instructional designer on one course. A new feature
goes in **its own files** and plugs in through the points below; `visit.js`,
`visit/core.py`, `visit/routes.py`, `index.html` and `core.js` do not change.

## Who is reading the screen

One instructional designer drives; an instructor is often watching, in the
office or on a shared screen. Write every label, message and tooltip in plain
words an instructor would use. No jargon ("dry run", "manifest", "verb",
"slot", "body"), no file paths on screens an instructor sees, no internal ids.
Sentence case. Say what a button does and whether it changes Canvas.

## Rules that do not move

1. **No student data, ever.** Every Canvas call goes through `app.content`,
   the client scoped to course content; `canvas_policy.check_scope("content",
   ...)` refuses students, rosters, submissions, grades, enrollments, users and
   `include[]=assignment_visibility`. Never work around it or loosen it.
2. **Nothing reaches Canvas on one click.** Any Canvas write happens inside a
   job, after `req.app._gate(kind, payload, sentence, req.confirm, detail=...,
   what=...)`; the page calls it with `runJobConfirmed`. After a successful
   write call `ledger.record(app.course_dir(cid), area, sentence, url=...,
   count=..., kind=..., undo={"route": ..., "body": ...})`. Copy the shape from
   `courseforge/a11y/routes.py` (`push_`). Reads need no gate.
3. **Accessibility.** WCAG AA in light and dark: 4.5:1 for text, 3:1 for
   control edges and focus rings. Use the colour tokens in `web/style.css`
   (`--ink`, `--muted`, `--panel`, `--bg`, `--line`, `--zone`, `--zone-soft`,
   `--danger`, `--warn`, `--edit`, `--gold`, `--navy`); never a new hex colour.
   Gold and azure are never text on a light surface. Every control has a label
   or `aria-label`; every status change goes through `setStatus`/`announce` or
   a `role="status"` node; everything works from the keyboard.
4. **Standard library only** on the server (plus what `requirements.lock`
   already has). No new packages, no CDN, no network call other than Canvas
   unless the feature is explicitly about checking outside links.

## Server

A feature is one module, `courseforge/visit/<name>.py`, imported by name near
the top of `visit/routes.py` (today: `safety`, `board`, `checks`, `sections`,
`estimate`; the order is the order their "start here" lines appear on the
report card). It is imported at start-up, so it registers itself at import:

```python
from ..routing import HTTPError, route
from . import core

@route("GET", "/api/visit/{cid}/<name>", "visit")
def state(req):
    return compute(req.app, req.params["cid"])

@route("POST", "/api/visit/{cid}/<name>/run", "visit")
def run(req):
    cid = req.params["cid"]
    def job(log):                      # log("message", done, total); log.item(...)
        return do_it(req.app, cid, log)
    return req.job("visit.<name>.run", job)      # long work is always a job

core.CARD_EXTRAS.append(card_extra)        # fn(app, cid) -> {"first": [{"text", "href"}], "<name>": {...}}
core.SUMMARY_EXTRAS.append(summary_extra)  # fn(app, cid, summary) -> {"title": str, "lines": [str]} | None
```

- `req.app`, `req.params`, `req.body` (dict), `req.q("name", "default")`,
  `req.confirm`; raise `HTTPError(400, "a sentence for the person")`.
- Keep the feature's own files under `core.vdir(app, cid)` (the course's
  `visit/` folder); `core._read(path, default)` and `core._write(path, data)`
  read and write JSON safely. `core.session(app, cid)` is the current visit.
- Errors raised inside a job reach the page as their message, so raise
  sentences: `raise RuntimeError("Canvas did not answer; nothing was changed.")`.
- A `CARD_EXTRAS`/`SUMMARY_EXTRAS` hook must be fast and must not call Canvas:
  it runs every time the report card or summary is painted.
- Useful existing pieces: `gateway.items(app, cid, gateway.KINDS["pptx"])`
  (Word/PowerPoint files and their scans), `course_pdfs.state(app, cid)`,
  `a11y.workdir.load_manifest(...)` (pages as last read), `ledger.read(...)`,
  `audit.record(...)` (the tamper-evident record), `app.courses()` (the
  designer's course list), `app.cfg.base_url`.

## Page

One script, `web/js/visit_<name>.js`, and optionally `web/css/visit_<name>.css`
(both are already linked from `index.html`). The script is a plain IIFE, no
modules, and registers itself:

```js
(function () {
  'use strict';
  const base = cid => '/visit/' + encodeURIComponent(cid) + '/<name>';

  // A tab in the Visit area, shown between Questions and Summary:
  Studio.visit.tabs.push({ id: '<name>', label: 'Plain label',
    open: async (cid, body, rest) => { body.innerHTML = '...'; } });

  // Or a section under the report card (fill `el`, or return an HTML string;
  // leave it empty and it is removed):
  Studio.visit.cardExtras.push(async (cid, card, el) => { ... });
})();
```

Globals already on the page (see `web/js/core.js`, `components.js`):
`$(sel)`, `esc(text)` (always escape anything not written by you),
`api(path, {body})` (GET, or POST when `body` is given; paths start after
`/api`), `runJob(title, () => api(...), onDone)`, `runJobConfirmed(title,
token => api(..., {body: {..., confirm: token}}), onDone, {title, verb})`,
`setStatus(text, 'ok'|'err')`, `announce(text)`, `firstLine(msg)`,
`pill(text, 'v-pass'|'v-warn'|'v-fail'|'v-unknown')`, `emptyState(text,
buttonLabel, onClick)` (returns a node), `fmtDate(iso)`, `openModal(html,
{cls, label})` / `closeModal()`, `onLeave(fn)`, `S` (page state; `S.health`,
`S.courses`), `Studio`.

Existing classes worth reusing: `.btn`, `.btn.primary`, `.btn.danger`,
`.btn.sm`, `.chip` (`aria-pressed`), `.callout`, `.callout.warn`,
`.callout.bad`, `.hint`, `.muted`, `.empty`, `.gwTable`, `.srOnly`,
`.vsExtra`, `.vsNoPrint` (hidden on paper), `.vsSec`, `.vsFind`.

## Tests

`tests/test_visit_<name>.py`, `unittest`, no network. `tests/test_visit.py`
has a fake Canvas and a fake app to copy. Test the behaviour a person would
notice, and that nothing writes to Canvas without the gate. There is no
JavaScript runner: check a script with `node -e "new Function(require('fs')
.readFileSync('<file>','utf8'))"` and, where it matters, assert on its source.

## The path

Every Visit tab sits under the path: the order of a visit and the one thing to
do next (`core.guide_from`, `GET /api/visit/{cid}/guide`). A feature that
changes where the visit stands (something answered, approved, fixed) calls
`Studio.visit.refreshGuide()` so the bar is read again. A tab whose id is a
step of the path (`ask`, `signoff`, `summary`) is marked as the current step;
any other tab is a side tab and the bar simply points at what is next.
