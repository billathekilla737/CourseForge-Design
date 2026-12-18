"""The same build for the instructor's other sections.

unittest, no network, no model call (the drafter is a stand-in).

    python -m unittest tests.test_buildout_copy -v
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from courseforge import ledger, routing  # noqa: E402
from courseforge.content import buildout, buildout_copy as bc, generate  # noqa: E402
from courseforge.content.paths import BuildDir  # noqa: E402
from tests.test_buildout import REPO, Base, Canvas  # noqa: E402

TOPICS = "\n".join(f"Topic {n}" for n in range(1, 17))


class NeedsConfirm(Exception):
    pass


def digest(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


class Router:
    """One fake Canvas per course, so each section's writes can be seen."""

    def __init__(self, details):
        self.by: dict[str, Canvas] = {}
        self.details = details

    def at(self, cid) -> Canvas:
        return self.by.setdefault(str(cid), Canvas())

    def course_detail(self, cid, include=None):
        d = dict(self.details.get(str(cid)) or {"name": "Fake Course"})
        d.setdefault("id", cid)
        d["syllabus_body"] = self.at(cid).syllabus
        return d

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(cid, *a, **k):
            return getattr(self.at(cid), name)(cid, *a, **k)
        return call

    def all_writes(self):
        return [w for c in self.by.values() for w in c.writes]


def section(n, teacher):
    return {"name": f"202630 CPT 1113 0{n} Intro to Programming", "course_code": f"CPT 1113 0{n}",
            "teachers": [{"id": n, "display_name": teacher}], "term": {"name": "Fall 2026"},
            "workflow_state": "unpublished"}


class Sections(Base):
    def setUp(self):
        super().setUp()
        self.store._courses[0]["name"] = "202630 CPT 1113 01 Intro to Programming"
        self.store._courses += [
            {"id": 102, "name": "202630 CPT 1113 02 Intro to Programming", "code": "CPT 1113",
             "title": "Intro to Programming", "term_label": "Fall 2026", "teachers": ["Avery Chen"]},
            {"id": 103, "name": "202630 CPT 1113 03 Intro to Programming", "code": "CPT 1113",
             "title": "Intro to Programming", "term_label": "Fall 2026", "teachers": ["Lee Park"]},
            {"id": 104, "name": "202710 CPT 1113 01 Intro to Programming", "code": "CPT 1113",
             "title": "Intro to Programming", "term_label": "Spring 2027", "teachers": ["Sam Rivers"]},
        ]
        self.router = Router({"101": {**section(1, "Sam Rivers")}, "102": section(2, "Avery Chen"),
                              "103": section(3, "Lee Park"), "105": section(5, "Jo Diaz")})
        self.router.by["101"] = self.canvas
        self.app.content = self.router
        self.app.gates = []
        self.after_yes = None

        def gate(kind, payload, summary, token, detail="", what=""):
            self.app.gates.append({"kind": kind, "payload": payload, "sentence": summary, "detail": detail})
            if token != digest(payload):
                raise NeedsConfirm(summary)
            if self.after_yes:
                self.after_yes()
        self.app._gate = gate
        # The build here: an outline with a written piece for every week, and some material.
        self.plan(level="outline", topics=TOPICS, section="01")
        buildout.add_material(self.build, "notes.txt", text="Loops repeat. Variables hold values.")
        self.write()

    # helpers
    def req(self, body=None, cid="101"):
        return routing.Request(app=self.app, handler=None, method="POST", path="",
                               params={"cid": cid}, body=dict(body or {}))

    def run_copy(self, ids, replace=()):
        return bc.copy_run(self.req({"course_ids": ids, "replace": list(replace)})).fn(None)

    def run_send(self, ids, token=None, publish=False, apply=True):
        return bc.copy_send(self.req({"course_ids": ids, "publish": publish, "apply": apply,
                                      "confirm": token})).fn(None)

    def send_confirmed(self, ids, **kw):
        with self.assertRaises(NeedsConfirm):
            self.run_send(ids, **kw)
        asked = self.app.gates[-1]
        return asked, self.run_send(ids, token=digest(asked["payload"]), **kw)

    def sbuild(self, sid):
        return BuildDir(self.store.course_dir(sid), sid)

    def draft_for(self, sid, key):
        plan = buildout.load(self.sbuild(sid))
        did = ((plan.get("items") or {}).get(key) or {}).get("draft_id")
        return self.sbuild(sid).draft(did) if did else None

    def by(self, out):
        return {r["course_id"]: r for r in out["courses"]}


class FindingTheSections(Sections):
    def test_the_other_sections_of_the_same_course_in_the_same_term(self):
        st = bc.state(self.app, 101)
        rows = {r["course_id"]: r for r in st["sections"]}
        self.assertEqual(set(rows), {"102", "103"})                  # never another term
        self.assertEqual((rows["102"]["section"], rows["102"]["teachers"]), ("02", ["Avery Chen"]))
        self.assertEqual(rows["102"]["state"], "none")
        self.assertEqual(rows["102"]["text"], "No build yet")
        self.assertEqual(rows["102"]["href"], "#/c/102/build/course")
        self.assertEqual(self.router.all_writes(), [])

    def test_a_term_is_compared_like_for_like(self):
        """Found in review: the saved list says "202630" and Canvas says "Fall 2026",
        so every pasted section was refused as "not the same term"."""
        mine = bc._term_names({"term_code": "202630", "term_label": "Fall 2026"})
        self.assertTrue(bc.same_term(mine, bc._term_names({"term": "Fall 2026"})))
        self.assertFalse(bc.same_term(mine, bc._term_names({"term": "Spring 2027"})))
        self.assertFalse(bc.same_term(mine, bc._term_names({"term_code": "202710"})))
        # A code on one side and only a name on the other cannot be compared: not refused on a guess.
        self.assertTrue(bc.same_term(bc._term_names({"term_code": "202630"}), bc._term_names({"term": "Fall 2026"})))
        self.assertTrue(bc.same_term(bc._term_names({}), bc._term_names({"term": "Fall 2026"})))

    def test_a_section_that_meets_differently_is_told_to_check_its_calendar(self):
        """An online section does not take the college's breaks; an in-person one does.
        The copy carries the weeks as laid out here, so it says so and changes no dates."""
        facts = {"section": "02", "instructor": "Avery Chen", "format": "Online"}
        row = bc.copy_to(self.app, 101, 102, facts, "Section 02")
        self.assertIn("Check its calendar", row["sentence"])
        self.assertIn("untick Follow the college's breaks", row["sentence"])
        plan = buildout.load(self.sbuild(102))
        self.assertEqual(plan["info"]["format"], "Online")            # the section's own way of meeting
        self.assertEqual([w.get("start") for w in plan.get("weeks") or []],
                         [w.get("start") for w in buildout.load(self.build).get("weeks") or []])   # dates untouched
        # A section that meets the same way is not warned.
        same = bc.copy_to(self.app, 101, 103, {"section": "03", "instructor": "Avery Chen", "format": "In person"},
                          "Section 03")
        self.assertNotIn("Check its calendar", same["sentence"])

    def test_a_unit_course_leaves_its_ties_to_this_sections_modules_behind(self):
        src = {"by": "units", "weeks": [{"n": 1, "existing": {"id": 9}}],
               "units": [{"n": 2, "existing": {"id": 9, "has": ["quiz"]}, "topic": "Genes"}],
               "info": {}, "items": {"x": {}}, "sent": {"x": {}}, "module_map": {"u2": "9"}}
        fresh = bc._fresh_plan(src, 102, {})
        self.assertNotIn("existing", fresh["units"][0])
        self.assertNotIn("existing", fresh["weeks"][0])
        self.assertEqual(fresh["module_map"], {})
        self.assertEqual(fresh["units"][0]["topic"], "Genes")
        # And the fingerprint that says "this copy is up to date" ignores the tie as well.
        self.assertEqual(bc.plan_fp(src), bc.plan_fp({**src, "units": [{"n": 2, "topic": "Genes"}]}))

    def test_a_section_not_in_the_list_is_added_by_its_link(self):
        row = bc.add_section(self.app, 101, "https://canvas.example.edu/courses/105/modules")
        self.assertEqual((row["id"], row["section"], row["teachers"]), ("105", "05", ["Jo Diaz"]))
        rows = {r["course_id"]: r for r in bc.state(self.app, 101)["sections"]}
        self.assertTrue(rows["105"]["added"])
        with self.assertRaises(ValueError) as ctx:
            bc.add_section(self.app, 101, "https://elsewhere.example.org/courses/105")
        self.assertIn("connected to canvas.example.edu", str(ctx.exception))
        self.router.details["106"] = {**section(6, "Jo Diaz"), "name": "202630 ENG 1113 01 Composition",
                                      "course_code": "ENG 1113 01"}
        with self.assertRaises(ValueError) as ctx:
            bc.add_section(self.app, 101, "106")
        self.assertIn("not another section of CPT 1113", str(ctx.exception))
        with self.assertRaises(ValueError):
            bc.add_section(self.app, 101, "101")
        self.assertEqual(self.router.all_writes(), [])


class Copying(Sections):
    def test_the_copy_lands_ready_with_new_drafts_and_nothing_in_canvas(self):
        out = self.run_copy(["102"])
        row = self.by(out)["102"]
        self.assertEqual(row["outcome"], "copied")
        self.assertFalse(out["changed_canvas"])
        self.assertEqual(self.router.all_writes(), [])                # a copy never touches Canvas
        src_ids = {d["id"] for d in self.build.drafts()}
        plan = buildout.load(self.sbuild(102))
        self.assertEqual(plan["course_id"], "102")
        self.assertEqual(plan["sent"], {})
        self.assertEqual(plan["info"]["section"], "02")               # its own, from Canvas
        self.assertEqual(plan["info"]["instructor"], "Avery Chen")
        self.assertEqual(plan["info"]["title"], "Intro to Programming")
        self.assertEqual([w.get("topic") for w in buildout.teaching_weeks(plan)][:2], ["Topic 1", "Topic 2"])
        mine = self.sbuild(102).drafts()
        # Less the pieces that name the section's own instructor: the syllabus,
        # Start Here, and the syllabus quiz (it asks about that syllabus).
        own = [d for d in self.build.drafts() if (d.get("buildout") or {}).get("role") in bc.OWN_ROLES]
        self.assertIn("syllabus-quiz", {d["buildout"]["role"] for d in own})
        self.assertEqual(len(mine), len(src_ids) - len(own))
        for d in mine:
            self.assertNotIn(d["id"], src_ids)
            self.assertIsNone(d["placed"])
            self.assertEqual(plan["items"][d["buildout"]["key"]]["draft_id"], d["id"])
        # The material came too.
        mid = plan["material"][0]["id"]
        self.assertTrue((buildout.folder(self.sbuild(102)) / "material" / f"{mid}.txt").is_file())
        # Opening the section's build: the course is there, nothing in Canvas, two pieces to write.
        st = buildout.status(self.app, 102)
        by_key = {i["key"]: i for i in st["items"]}
        self.assertEqual(by_key["syllabus"]["state"], "planned")
        self.assertEqual(by_key["start-here"]["state"], "planned")
        self.assertEqual(by_key["w01-overview"]["state"], "written")
        self.assertEqual(st["counts"]["in_canvas"], 0)
        self.assertEqual(st["to_write"], len(own))
        self.assertEqual(row["left"], ["Syllabus", "Start Here", "Syllabus Quiz"])
        self.assertIn("left to write for this section (section 02, Avery Chen)", row["sentence"])
        srow = {r["course_id"]: r for r in bc.state(self.app, 101)["sections"]}["102"]
        self.assertEqual(srow["state"], "copy")
        self.assertFalse(srow["behind"])
        self.assertIn("up to date with this build", srow["text"])

    def test_a_section_with_a_build_of_its_own_is_refused_and_replaced_only_when_asked(self):
        buildout.new_plan(self.app, 103, {**self.FORM, "instructor": "Lee Park"})
        buildout.write(self.app, 103, None, drafter=self.drafter, workers=1)
        theirs = {d["id"] for d in self.sbuild(103).drafts()}
        row = self.by(self.run_copy(["103"]))["103"]
        self.assertEqual(row["outcome"], "refused")
        self.assertIn("already has a build of its own with 3 written pieces", row["sentence"])
        self.assertEqual({d["id"] for d in self.sbuild(103).drafts()}, theirs)
        srow = {r["course_id"]: r for r in bc.state(self.app, 101)["sections"]}["103"]
        self.assertEqual((srow["state"], srow["can_replace"]), ("own", True))
        row = self.by(self.run_copy(["103"], replace=["103"]))["103"]
        self.assertEqual(row["outcome"], "replaced")
        self.assertIn("Replaced the build that was in", row["sentence"])
        self.assertIn("3 written pieces: ", row["sentence"])
        self.assertFalse(theirs & {d["id"] for d in self.sbuild(103).drafts()})
        self.assertEqual(buildout.load(self.sbuild(103))["info"]["instructor"], "Lee Park")
        self.assertEqual(self.router.all_writes(), [])

    def test_a_refresh_brings_what_changed_here_and_keeps_a_hand_edit_there(self):
        self.run_copy(["102"])
        src1 = self.draft_for(101, "w01-overview")
        src2 = self.draft_for(101, "w02-overview")
        generate.update_draft(self.build, src1["id"], {"html": src1["html"].replace("Week 1", "Week One")})
        generate.update_draft(self.build, src2["id"], {"html": src2["html"].replace("Week 2", "Week Two")})
        there2 = self.draft_for(102, "w02-overview")
        generate.update_draft(self.sbuild(102), there2["id"], {"html": there2["html"] + "<p>Lee's own note.</p>"})
        srow = {r["course_id"]: r for r in bc.state(self.app, 101)["sections"]}["102"]
        self.assertTrue(srow["behind"])
        self.assertEqual(srow["edited_here"], 1)
        row = self.by(self.run_copy(["102"]))["102"]
        self.assertEqual(row["outcome"], "refreshed")
        self.assertEqual(row["updated"], [src1["title"]])
        self.assertEqual(row["kept"], [src2["title"]])
        self.assertEqual(self.draft_for(102, "w01-overview")["html"], self.build.draft(src1["id"])["html"])
        self.assertIn("Lee's own note.", self.draft_for(102, "w02-overview")["html"])
        self.assertIn("changed by hand there was kept", row["sentence"])
        # Nothing else changed: copying again changes nothing.
        row = self.by(self.run_copy(["102"]))["102"]
        self.assertEqual(row["outcome"], "up_to_date")
        self.assertEqual(self.router.all_writes(), [])

    def test_a_refresh_keeps_what_the_section_put_in_canvas(self):
        self.run_copy(["102"])
        buildout.send(self.app, 102, lambda *a: None, None)
        sent = buildout.load(self.sbuild(102))["sent"]
        self.assertTrue(sent)
        src1 = self.draft_for(101, "w01-overview")
        generate.update_draft(self.build, src1["id"], {"html": src1["html"].replace("Week 1", "Week One")})
        self.run_copy(["102"])
        plan = buildout.load(self.sbuild(102))
        self.assertEqual(set(plan["sent"]), set(sent))
        st = {i["key"]: i["state"] for i in buildout.status(self.app, 102)["items"]}
        self.assertEqual(st["w01-overview"], "changed")              # offered again on its last step
        self.assertEqual(st["w02-overview"], "in_canvas")


class PuttingItInSeveral(Sections):
    def test_one_question_names_every_course_then_each_is_sent_and_recorded(self):
        self.run_copy(["102", "103"])
        asked, out = self.send_confirmed(["102", "103"])
        self.assertEqual(len(self.app.gates), 2)                     # asked once, then the yes
        self.assertIn("202630 CPT 1113 02 Intro to Programming", asked["sentence"])
        self.assertIn("202630 CPT 1113 03 Intro to Programming", asked["sentence"])
        self.assertIn("each created unpublished", asked["sentence"])
        self.assertEqual([fp["course_id"] for fp in asked["payload"]["courses"]], ["102", "103"])
        self.assertTrue(all("items" in fp for fp in asked["payload"]["courses"]))
        rows = self.by(out)
        self.assertEqual({k: r["outcome"] for k, r in rows.items()}, {"102": "sent", "103": "sent"})
        for sid in ("102", "103"):
            c = self.router.at(sid)
            self.assertTrue(c.of("create_module"))
            self.assertTrue(all(w[2] is False for w in c.of("create_module")))
            entries = ledger.read(self.app.course_dir(sid))
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["kind"], "buildout")
            self.assertEqual(entries[0]["undo"]["route"], f"/build/{sid}/course/unsend")
        self.assertEqual(self.canvas.writes, [])                     # this course is not touched

    def test_one_section_failing_does_not_stop_the_others(self):
        self.run_copy(["102", "103"])

        def broken(cid, *a, **k):
            raise RuntimeError("Canvas answered 500")
        self.router.at("102").create_page = broken
        self.router.at("102").create_module = broken
        _, out = self.send_confirmed(["102", "103"])
        rows = self.by(out)
        self.assertIn(rows["102"]["outcome"], ("failed", "partial"))
        self.assertIn("500", rows["102"]["why"])
        self.assertEqual(rows["103"]["outcome"], "sent")
        self.assertIn("did not go in fully", out["sentence"])
        self.assertIn("202630 CPT 1113 02", out["sentence"])
        self.assertEqual(len(ledger.read(self.app.course_dir(103))), 1)

    def test_a_plan_that_changes_after_the_question_invalidates_the_answer(self):
        self.run_copy(["102", "103"])
        with self.assertRaises(NeedsConfirm):
            self.run_send(["102", "103"])
        first = self.app.gates[-1]
        d = self.draft_for(103, "w03-overview")
        generate.update_draft(self.sbuild(103), d["id"], {"html": d["html"].replace("Week 3", "Week Three")})
        with self.assertRaises(NeedsConfirm):
            self.run_send(["102", "103"], token=digest(first["payload"]))
        self.assertNotEqual(self.app.gates[-1]["payload"], first["payload"])
        self.assertEqual(self.router.all_writes(), [])

    def test_the_inner_gate_passes_only_for_what_was_agreed(self):
        self.run_copy(["102", "103"])

        def change_103():                                            # between the yes and the send
            d = self.draft_for(103, "w03-overview")
            generate.update_draft(self.sbuild(103), d["id"], {"html": d["html"].replace("Week 3", "Week Three")})
        self.after_yes = change_103
        _, out = self.send_confirmed(["102", "103"])
        rows = self.by(out)
        self.assertEqual(rows["102"]["outcome"], "sent")
        self.assertEqual(rows["103"]["outcome"], "failed")
        self.assertIn("changed after you were asked", rows["103"]["why"])
        self.assertEqual(self.router.at("103").writes, [])
        self.assertEqual(ledger.read(self.app.course_dir(103)), [])

    def test_a_section_with_no_copy_or_nothing_to_change_is_left_out_and_named(self):
        self.run_copy(["102"])
        self.send_confirmed(["102"])
        self.router.at("102").writes.clear()
        out = self.run_send(["102", "103"])                          # nothing to agree to
        rows = self.by(out)
        self.assertTrue(out["nothing"])
        self.assertIn("nothing would change", rows["102"]["why"])
        self.assertIn("holds no copy of this build", rows["103"]["why"])
        self.assertEqual(self.router.all_writes(), [])

    def test_the_check_reads_and_changes_nothing(self):
        self.run_copy(["102"])
        out = self.run_send(["102", "103"], apply=False)
        rows = self.by(out)
        self.assertIn("In 202630 CPT 1113 02", rows["102"]["sentence"])
        self.assertEqual(rows["103"]["left_out"], "it holds no copy of this build yet: copy it there first")
        self.assertEqual(self.app.gates, [])
        self.assertEqual(self.router.all_writes(), [])

    def test_a_course_that_is_not_a_section_is_refused(self):
        with self.assertRaises(routing.HTTPError):
            bc.copy_run(self.req({"course_ids": ["104"]}))
        with self.assertRaises(routing.HTTPError):
            bc.copy_send(self.req({"course_ids": ["999"], "apply": True}))


class ThePage(unittest.TestCase):
    def setUp(self):
        self.js = (REPO / "courseforge/web/js/buildout_copy.js").read_text(encoding="utf-8")
        self.css = (REPO / "courseforge/web/css/buildout_copy.css").read_text(encoding="utf-8")

    def test_it_plugs_into_the_last_step_and_reaches_canvas_only_through_the_confirmation(self):
        self.assertIn("Studio.buildout.canvasExtras.push(", self.js)
        self.assertIn("The instructor's other sections", self.js)
        self.assertEqual(self.js.count("apply: true"), 1)
        self.assertIn("runJobConfirmed('Putting the build in the other sections'", self.js)
        for word in ("window.confirm(", "alert(", "prompt("):
            self.assertNotIn(word, self.js)

    def test_every_route_it_calls_exists(self):
        src = (REPO / "courseforge/content/buildout_copy.py").read_text(encoding="utf-8")
        for tail in ("/add", "/remove", "/run", "/send"):
            self.assertIn(f"'/copy{tail}'", self.js)
            self.assertIn(f'PREFIX + "{tail}"', src)

    def test_no_colour_of_its_own(self):
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b", self.css), [])
        self.assertNotIn("rgb(", self.css)


if __name__ == "__main__":
    unittest.main()
