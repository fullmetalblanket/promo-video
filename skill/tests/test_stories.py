"""Story templates (packs.py): a pack copied from packs/plain into a temp folder, with two stories, its loader refusals,
the selection order and the story rows (standard library only)."""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
sys.path.insert(0, os.path.join(SKILL, "scripts", "audio"))
import packs  # noqa: E402
import spoken_copy  # noqa: E402
import text_check  # noqa: E402
import timing_checks  # noqa: E402

NAME_RULE = {"rule": "SW-10", "check": "name-close", "type": "closing-sequence",
             "params": {"part": "name", "lead": "", "max_words": 7, "said": {"from": "here is", "to": "a light tap"}}}
FEATURE = {"id": "extra-views", "when": {"any": [{"feature": "extra_views"}]}, "default": "data",
           "beats": [{"id": "extra-views", "after": "open", "line": "Every view of it opens with a tap."}]}
LONG = {"id": "long-form", "status": "ready", "when": {"any": [{"feature": "long_form"}]}, "item": {"default_noun": "print"},
        "beats": [{"id": "open", "after": None, "line": "Here is {item.name|<print title>}. A light tap opens it."},
                  {"id": "about", "after": "open", "free": True, "line": "<what the print shows>"},
                  {"id": "name", "after": "about", "line": "{item.name|<print title>}."}],
        "rules": [NAME_RULE],
        "modules": [{"id": "extra-views", "after": "about"}],
        "closing": dict(staging="item-and-screen"),
        "defaults": {"length_s": {"min": 40, "max": 50}},
        "reference_films": [],
        "outline": ["The print", "A light tap", "Its name"]}
SHORT = {"id": "short-form", "status": "ready", "item": {"default_noun": "card"},
         "beats": [{"id": "open", "after": None, "line": "Meet the {item.name|<card name>}. A light tap opens it."},
                   {"id": "name", "after": "open", "line": "The {item.name|<card name>}."}],
         "rules": [dict(NAME_RULE, params=dict(NAME_RULE["params"], lead="The", said={"from": "meet the", "to": "a light tap"}))],
         "closing": {"staging": "item-alone"},
         "reference_films": [],
         "outline": ["The card", "A light tap", "Its name"]}


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh) if not isinstance(data, str) else fh.write(data)


class TwoStoryPack(unittest.TestCase):
    """packs/plain copied to a temp skill folder as the default brand, with the long-form and short-form stories (the
    second the default) and one feature module the first lists."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-stories-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.packs = os.path.join(self.tmp, "skill", "packs")
        shutil.copytree(os.path.join(SKILL, "packs", "plain"), os.path.join(self.packs, "plain"))
        write(os.path.join(self.tmp, "skill", "packs.json"), {"default_brand": "plain"})
        self.pack("default_story", "short-form")
        self.story(LONG)
        self.story(SHORT)
        write(os.path.join(self.packs, "plain", "features", "extra-views", "feature.json"), FEATURE)
        for p in (mock.patch.object(packs, "packs_dir", lambda: self.packs), mock.patch.dict(packs._RUN, {"brand": None})):
            p.start()
            self.addCleanup(p.stop)

    def pack(self, key, value):
        f = os.path.join(self.packs, "plain", "pack.json")
        with open(f, encoding="utf-8") as fh:
            m = json.load(fh)
        m[key] = value
        write(f, m)

    def story(self, s):
        write(os.path.join(self.packs, "plain", "stories", s["id"], "story.json"), s)

    def data(self, **enabled):
        """feature_data as an export with these features gives."""
        return mock.patch.object(packs, "feature_data", lambda job, state, out, b=None: (
            "ok", "features.json lists them", dict(enabled)))

    def refused(self, *words):
        with self.assertRaises(packs.PackError) as cm:
            packs.load_brand({})
        for w in words:
            self.assertIn(w, str(cm.exception))


class TestTheLoader(TwoStoryPack):
    def test_both_stories_load(self):
        self.assertEqual(sorted(packs.load_brand({})["stories"]), ["long-form", "short-form"])

    def test_a_label_key_in_when_is_refused(self):
        for key in ("template", "label", "slug"):
            with self.subTest(key=key):
                self.story(dict(LONG, when={"any": [{key: "art"}]}))
                self.refused("long-form", "never by a label")

    def test_a_key_the_pack_names_as_a_label_is_refused_too(self):
        story = dict(LONG, when={"any": [{"itemKind": "art"}]})
        self.assertFalse(any("may not test" in e for e in packs.story_errors(story, "long-form")))
        self.assertTrue(any("may not test itemKind" in e for e in packs.story_errors(story, "long-form", ("itemKind",))))
        feature = {"id": "x", "default": "data", "when": {"any": [{"itemKind": "art"}]}}
        self.assertTrue(any("may not test itemKind" in e for e in packs.feature_errors(feature, "x", ("itemKind",))))

    def test_a_module_anchor_that_is_no_beat_is_refused(self):
        self.story(dict(LONG, modules=[{"id": "extra-views", "after": "missing-beat"}]))
        self.refused("follows 'missing-beat', which is no beat")

    def test_a_module_the_brand_lacks_is_refused(self):
        self.story(dict(LONG, modules=[{"id": "no-such-module"}]))
        self.refused("no-such-module")

    def test_a_default_story_that_is_no_ready_story_is_refused(self):
        self.pack("default_story", "missing")
        self.refused("default_story")

    def test_an_item_free_story_may_not_use_the_noun(self):
        self.story({"id": "no-item", "status": "ready", "item": False, "outline": ["x"], "closing": {"staging": "item-alone"}, "reference_films": [],
                    "beats": [{"id": "open", "after": None, "line": "Every {item.noun} opens."},
                              {"id": "name", "after": "open", "line": "{item.name|<place>}."}], "rules": [NAME_RULE]})
        self.refused("no-item")


class TestSelection(TwoStoryPack):
    def test_with_no_data_the_default_story_holds(self):
        s = packs.story({}, {}, self.tmp)
        self.assertEqual((s["id"], s["status"]), ("short-form", "ready"))

    def test_the_one_story_the_data_enables_is_chosen(self):
        with self.data(long_form=True):
            self.assertEqual(packs.story({}, {}, self.tmp)["id"], "long-form")
            t = packs.template({}, {}, self.tmp)
        self.assertEqual([ln.split(":")[0] for ln in t.splitlines()], ["open", "about", "name"],
                         "extra-views is listed but its data is off")
        with self.data(long_form=True, extra_views=True):
            t = packs.template({}, {}, self.tmp)
        self.assertEqual([ln.split(":")[0] for ln in t.splitlines()], ["open", "about", "extra-views", "name"],
                         "the story's modules entry places its beat after about")

    def test_the_job_key_wins_over_the_data(self):
        job = {"story": {"id": "short-form", "reason": "the client asked for the short cut"}}
        with self.data(long_form=True):
            self.assertEqual(packs.story(job, {}, self.tmp)["id"], "short-form")

    def test_a_module_the_story_omits_stays_inactive(self):
        with self.data(extra_views=True):
            got = {f["id"]: f for f in packs.active({}, {}, self.tmp)["features"]}
        self.assertEqual((got["extra-views"]["active"], got["extra-views"]["reason"]), (False, "not part of the short-form story"))

    def test_two_matches_fail_the_story_selected_row(self):
        self.story(dict(SHORT, when={"any": [{"feature": "long_form"}]}))
        with self.data(long_form=True):
            rows = {r["id"]: r for r in packs.story_rows({}, {}, self.tmp)}
            self.assertEqual(packs.story({}, {}, self.tmp)["id"], "short-form", "two match: the default story")
        self.assertFalse(rows["story-selected"]["pass"])
        job = {"story": {"id": "long-form", "reason": "the operator chose the long form"}}
        with self.data(long_form=True):
            self.assertTrue(all(r["pass"] for r in packs.story_rows(job, {}, self.tmp)))

    def test_story_ready_fails_for_a_slot_story_without_a_template(self):
        self.story({"id": "later", "status": "slot", "when": {"any": [{"feature": "later_kind"}]}, "item": False,
                    "outline": ["The venue", "Its name"]})
        with self.data(later_kind=True):
            rows = {r["id"]: r for r in packs.story_rows({}, {}, self.tmp)}
            self.assertEqual(packs.template({}, {}, self.tmp), "")
        self.assertEqual((rows["story-selected"]["pass"], rows["story-ready"]["pass"]), (True, False))

    def test_the_story_rules_and_defaults_follow_the_story(self):
        with self.data(long_form=True):
            rs = packs.rules({}, {}, self.tmp)
            d = packs.story_defaults({}, {}, self.tmp)
        self.assertEqual(packs.rule_of(rs, "closing-sequence", "name")["params"]["lead"], "")
        self.assertEqual(d["length_s"], {"min": 40, "max": 50})
        self.assertEqual(packs.rule_of(packs.rules({}, {}, self.tmp), "closing-sequence", "name")["params"]["lead"], "The")

    def test_the_job_story_key_is_checked(self):
        b = packs.load_brand({})
        self.assertEqual(packs.job_story_errors({"story": {"id": "short-form", "reason": "the client asked for it"}}, b), [])
        self.assertIn("no story", packs.job_story_errors({"story": {"id": "nope", "reason": "the client asked for it"}}, b)[0])
        self.assertIn("three real words", packs.job_story_errors({"story": {"id": "short-form", "reason": "tbd"}}, b)[0])


class TestTheStoryKeyAndTheItem(TwoStoryPack):
    LONG_JOB = {"story": {"id": "long-form", "reason": "the operator chose the long form"}}

    def test_a_story_id_that_is_not_a_string_is_refused_not_raised(self):
        b = packs.load_brand({})
        for bad in ([], {}, 3, None):
            with self.subTest(id=bad):
                job = {"story": {"id": bad, "reason": "the operator chose this story"}}
                self.assertIn("no story", packs.job_story_errors(job, b)[0])
                self.assertEqual(packs.story(job, {}, self.tmp)["id"], "short-form", "an unusable key names no story")

    def test_a_job_naming_a_slot_story_is_refused(self):
        self.story({"id": "later", "status": "slot", "item": False, "outline": ["The venue", "Its name"]})
        errs = packs.job_story_errors({"story": {"id": "later", "reason": "the operator chose the venue film"}}, packs.load_brand({}))
        self.assertEqual(len(errs), 1)
        self.assertIn("slot story", errs[0])

    def test_an_item_noun_fails_story_ready_when_the_data_selects_a_story_with_no_item(self):
        self.story({"id": "no-item", "status": "ready", "item": False, "when": {"any": [{"feature": "no_item_kind"}]},
                    "outline": ["The place", "Its name"], "closing": {"staging": "item-alone"}, "reference_films": [],
                    "beats": [{"id": "open", "after": None, "line": "Every room opens."},
                              {"id": "name", "after": "open", "line": "{item.name|<place>}."}], "rules": [NAME_RULE]})
        with self.data(no_item_kind=True):
            self.assertEqual(packs.story({}, {}, self.tmp)["id"], "no-item")
            ok = {r["id"]: r for r in packs.story_rows({"item": {"name": "The Hall"}}, {}, self.tmp)}
            bad = {r["id"]: r for r in packs.story_rows({"item": {"noun": "print"}}, {}, self.tmp)}
        self.assertTrue(ok["story-ready"]["pass"])
        self.assertFalse(bad["story-ready"]["pass"])
        self.assertIn("item.noun", bad["story-ready"]["detail"])

    def test_an_empty_lead_name_line_never_starts_with_an_article(self):
        rs = packs.rules(self.LONG_JOB, {}, self.tmp)
        name, close = packs.rule_of(rs, "closing-sequence", "name"), packs.rule_of(rs, "closing-sequence", "close")
        self.assertEqual(name["params"]["lead"], "")
        self.assertIsNone(name["params"].get("item_name"), "no item name: a headless job with no item, or a brief")
        lines = lambda last: ["Here is Trail Pass. A light tap opens it.", last, close["params"]["line"]]  # noqa: E731
        self.assertTrue(text_check.name_line(name, lines("Trail Pass."))["pass"])
        for last in ("The Trail Pass.", "A Trail Pass.", "An Trail Pass."):
            with self.subTest(last=last):
                row = text_check.name_line(name, lines(last))
                self.assertFalse(row["pass"], row)
                self.assertIn("no article", row["detail"])
        unsaid = ["A light tap opens it.", "The Trail Pass.", close["params"]["line"]]
        self.assertFalse(text_check.name_line(name, unsaid)["pass"], "with no earlier line naming it either")

    def test_an_article_that_is_part_of_the_items_name_passes(self):
        rs = packs.rules(self.LONG_JOB, {}, self.tmp)
        name, close = packs.rule_of(rs, "closing-sequence", "name"), packs.rule_of(rs, "closing-sequence", "close")
        end = close["params"]["line"]
        known = dict(name, params=dict(name["params"], item_name="The Harbor Pass"))
        self.assertTrue(text_check.name_line(known, ["A light tap opens it.", "The Harbor Pass.", end])["pass"],
                        "the job's item name starts with the article")
        said = ["Meet the Harbor Pass. A light tap opens it.", "The Harbor Pass.", end]
        row = text_check.name_line(name, said)
        self.assertFalse(row["pass"], "no item name: the earlier line never lends the name line an article")
        self.assertIn("no article", row["detail"])
        bare = dict(name, params=dict(name["params"], item_name="Harbor Pass"))
        row = text_check.name_line(bare, ["A light tap opens it.", "The Harbor Pass.", end])
        self.assertFalse(row["pass"], "the job's item name carries no article")
        self.assertIn("no article", row["detail"])
        other = dict(name, params=dict(name["params"], item_name="Summit Trail Pass"))
        row = text_check.name_line(other, ["A light tap opens it.", "The Summit Trail Pass.", end])
        self.assertFalse(row["pass"], "an article the item's name does not carry")
        self.assertIn("no article", row["detail"])
        said_bare = ["Here is Summit Trail Pass. A light tap opens it.", "The Summit Trail Pass.", end]
        self.assertFalse(text_check.name_line(name, said_bare)["pass"], "the earlier line names it with no article")


class TestTheSpokenCopy(unittest.TestCase):
    """The TTS input against the script (text_check.spoken_copy), on a rule with its own join."""
    RULE = {"rule": "XX-1", "check": "one-word", "type": "written-form",
            "params": {"joins": [{"spoken": "Example 8", "written": "Example8"}]}}
    PARAS = ["Hello there.", "Made by Example8."]

    def setUp(self):
        self.film = os.path.realpath(tempfile.mkdtemp(prefix="promo-spoken-"))
        self.addCleanup(shutil.rmtree, self.film, True)

    def row(self, **files):
        for name, text in files.items():
            write(os.path.join(self.film, "voice-work", name.replace("_", "-").replace("-txt", ".txt")), text)
        return text_check.spoken_copy(self.RULE, self.film, self.PARAS)

    def test_the_script_spoken_passes(self):
        self.assertTrue(self.row(script_spoken_txt="Hello there.\n\nMade by Example 8.\n")["pass"])

    def test_a_film_with_no_tts_input_fails_not_measured(self):
        r = self.row()
        self.assertFalse(r["pass"])
        self.assertIn("not measured", r["detail"])

    def test_an_extra_leading_paragraph_in_script_spoken_fails(self):
        r = self.row(script_spoken_txt="Say it warmly.\n\nHello there.\n\nMade by Example 8.\n")
        self.assertFalse(r["pass"])

    def test_the_gemini_prompt_keeps_its_direction_above_the_script(self):
        self.assertTrue(self.row(prompt_txt="Say it warmly.\n\nHello there.\n\nMade by Example 8.\n")["pass"])

    def test_a_kept_film_is_not_held_to_it(self):
        got = text_check.kept_script([self.row()], [])
        self.assertTrue(got[0]["pass"])
        self.assertIn("not checked", got[0]["detail"])

    def test_one_copy_of_the_paragraph_split_and_the_join_comparison(self):
        for mod in (spoken_copy, text_check):
            with self.subTest(mod=mod.__name__):
                self.assertFalse({"paragraphs", "same", "same_spoken"} & set(vars(mod)), "packs holds the one copy")
        self.assertEqual(packs.paragraphs(" a\n b \n\n\n c "), ["a b", "c"])
        self.assertTrue(packs.same_spoken("made by example 8.", "Made by Example8.", self.RULE["params"]["joins"]))


class TestTheClosingStagingOnAnOlderFilm(unittest.TestCase):
    RULE = {"rule": "XX-7", "check": "closing-pair", "type": "closing-staging", "params": {"min_width": 0.25}}
    T = {"words": [{"line": 1, "text": "Hello.", "start": 0.0, "end": 0.5}, {"line": 2, "text": "Pass.", "start": 1.0, "end": 2.0},
                   {"line": 3, "text": "Made", "start": 3.0, "end": 3.5}]}

    def test_a_failing_closing_staging_row_is_a_warning_on_an_older_film(self):
        trace = {"fps": 30, "width": 1920, "height": 1080, "stage": {"faces": [], "phone_screens": []}}
        new, _ = timing_checks.evaluate(trace, {}, self.T, False, staging_rules=[self.RULE])
        self.assertFalse(next(r for r in new if r["id"] == "closing-pair")["pass"])
        rows, warns = timing_checks.evaluate(trace, {}, self.T, True, staging_rules=[self.RULE])
        self.assertNotIn("closing-pair", [r["id"] for r in rows])
        self.assertIn("closing-pair", [w["id"] for w in warns])


def _rects(*frames):
    import array
    import base64
    return base64.b64encode(array.array("f", [v for f in frames for v in f]).tobytes()).decode("ascii")


class TestAReadyStoryNamesItsOwnReferenceFilms(unittest.TestCase):
    READY = {"id": "long-form", "status": "ready", "item": {"default_noun": "print"}, "outline": ["x"],
             "beats": [{"id": "name", "after": None, "line": "{item.name|<title>}."}], "closing": {"staging": "item-alone"}}

    def test_a_ready_story_with_no_list_is_refused_and_an_empty_one_is_its_own(self):
        errs = packs.story_errors(self.READY, "long-form")
        self.assertTrue(any("a ready story needs reference_films" in e for e in errs), errs)
        self.assertFalse(any("reference_films" in e for e in packs.story_errors(dict(self.READY, reference_films=[]), "long-form")))
        self.assertTrue(any("reference_films" in e for e in packs.story_errors(dict(self.READY, reference_films=None), "long-form")))

    def test_a_slot_story_holds_none(self):
        slot = {"id": "later", "status": "slot", "item": False, "outline": ["x"]}
        self.assertEqual(packs.story_errors(slot, "later"), [])


class TestTheClosingStagingFitsEitherCut(unittest.TestCase):
    """An upright phone screen (1170:2532) whose width is 25% of a frame 1920 px wide is 1,039 px tall: a rule on width alone
    cannot be met on a wide cut. With min_height a screen that tall for the frame is big enough."""
    T = TestTheClosingStagingOnAnOlderFilm.T
    WIDTH_ONLY = {"rule": "XX-7", "check": "closing-pair", "type": "closing-staging", "params": {"min_width": 0.25}}
    EITHER = {"rule": "XX-7", "check": "closing-pair", "type": "closing-staging", "params": {"min_width": 0.25, "min_height": 0.6}}

    def row(self, rule, size, face, screen):
        n = 90
        stage = {"faces": [{"name": "item", "data": _rects(*([face + [1]] * n))}],
                 "phone_screens": [{"rects": _rects(*([screen + [1]] * n)), "open": [1.0] * n}]}
        return timing_checks.closing_staging_row({"fps": 30, "width": size[0], "height": size[1], "stage": stage}, self.T, rule)

    def test_a_tall_phone_in_landscape_passes_by_height(self):
        # the screen 357 px wide (0.186 of 1920) and 773 px tall (0.72 of 1080), the item 700 px wide
        face, screen = [260, 110, 960, 850], [1210, 95, 1567, 868]
        r = self.row(self.EITHER, (1920, 1080), face, screen)
        self.assertTrue(r["pass"], r["value"])
        self.assertEqual((r["value"]["screen_width_frac"], r["value"]["screen_height_frac"]), (0.186, 0.716))
        self.assertIn("0.6 of its", r["target"])
        old = self.row(self.WIDTH_ONLY, (1920, 1080), face, screen)
        self.assertEqual(old["value"]["problems"], ["the screen is smaller than the share"], "width alone cannot be met here")

    def test_a_small_phone_in_landscape_still_fails(self):
        r = self.row(self.EITHER, (1920, 1080), [260, 110, 960, 850], [1300, 300, 1500, 733])
        self.assertEqual(r["value"]["problems"], ["the screen is smaller than the share"])

    def test_the_vertical_cut_passes_with_the_item_above_the_phone(self):
        r = self.row(self.EITHER, (1080, 1920), [190, 180, 890, 880], [330, 940, 750, 1849])
        self.assertTrue(r["pass"], r["value"])
        r = self.row(self.EITHER, (1080, 1920), [190, 180, 890, 880], [440, 940, 640, 1373])
        self.assertEqual(r["value"]["problems"], ["the screen is smaller than the share"], "0.185 wide and 0.23 tall is small")

    def test_the_loader_takes_the_height_share_and_refuses_a_bad_one(self):
        ok = lambda params: packs._rules_errors([dict(self.EITHER, params=params)], {}, "item-and-screen")  # noqa: E731
        self.assertEqual(ok({"min_width": 0.25}), [])
        self.assertEqual(ok({"min_width": 0.25, "min_height": 0.6}), [])
        for bad in ({"min_width": 0.25, "min_height": 1.2}, {"min_height": 0.6}, {"min_width": 0.25, "max": 1}):
            self.assertTrue(ok(bad), bad)


class TestWrittenJoins(unittest.TestCase):
    JOINS = [{"spoken": "Example 8", "written": "Example8"}]

    def test_each_join_reads_both_ways(self):
        self.assertEqual(packs.written("Made by Example  8.", self.JOINS), "Made by Example8.")
        self.assertEqual(packs.spoken("Made by Example8.", self.JOINS), "Made by Example 8.")
        self.assertEqual(packs.spoken("Made by Example80.", self.JOINS), "Made by Example80.")


if __name__ == "__main__":
    unittest.main()
