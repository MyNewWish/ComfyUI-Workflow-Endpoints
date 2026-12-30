import unittest

from tests.graphs import DEFINITIONS, node, text_to_image, text_to_video, with_references
from workflow_endpoints.carry_over import carry_over
from workflow_endpoints.mapping import apply, find_problems
from workflow_endpoints.suggestion import suggest


class CarryOverTest(unittest.TestCase):
    """What happens to a mapping when the template it was made for changes."""

    def setUp(self):
        self.old = text_to_image()
        self.new = text_to_image()
        self.mapping = suggest(self.old, DEFINITIONS)

    def parameter(self, name, mapping=None):
        return next((p for p in (mapping or self.mapping)["parameters"] if p["name"] == name), None)

    def carried(self):
        mapping, review = carry_over(self.old, self.mapping, self.new, DEFINITIONS)
        return mapping, [(r["param"], r["message"]) for r in review]

    def test_everything_is_kept_when_the_nodes_still_match(self):
        self.parameter("width").update(name="wide", default=512, minimum=64, maximum=1024, hidden=True)
        self.mapping["task"] = "image-to-image"
        self.new["70"] = node("MadeUpPeek", images=["5", 0])

        self.assertEqual(self.carried(), (self.mapping, []))

    def test_a_default_that_was_never_changed_follows_the_template(self):
        self.parameter("cfg")["default"] = 3.0
        self.new["4"]["inputs"].update(steps=4, cfg=1.0)

        mapping, review = self.carried()

        self.assertEqual((self.parameter("steps", mapping)["default"], self.parameter("cfg", mapping)["default"]), (4, 3.0))
        self.assertEqual(review, [("steps", "The template's own value changed from 20 to 4, and so did the default.")])

    def test_a_parameter_whose_node_moved_gets_the_suggested_one(self):
        self.parameter("width").update(name="wide", maximum=1024)
        self.new["30"] = self.new.pop("3")
        self.new["4"]["inputs"]["latent_image"] = ["30", 0]

        mapping, review = self.carried()

        self.assertEqual(self.parameter("wide", mapping)["targets"], [{"node": "30", "input": "width"}])
        self.assertEqual(self.parameter("wide", mapping)["maximum"], 1024)
        self.assertEqual(review[0], ("wide", "Its node is gone. It now writes to MadeUpCanvas (node 30), width."))

    def test_a_node_of_another_type_does_not_match(self):
        self.new["2"] = node("MadeUpNoNegative", conditioning=["1", 0])

        mapping, review = self.carried()

        self.assertIsNone(self.parameter("negative_prompt", mapping))
        self.assertEqual(review, [("negative_prompt", "Its node is gone, so callers can no longer set it.")])

    def test_a_node_with_another_title_is_kept_but_flagged(self):
        self.new["1"]["_meta"]["title"] = "Style"

        mapping, review = self.carried()

        self.assertEqual(mapping, self.mapping)
        self.assertEqual(review, [("prompt", "Node 1 is now called Style. Check that it still fits.")])

    def test_one_of_several_nodes_is_gone(self):
        self.old["8"] = self.old["4"]
        self.parameter("seed")["targets"].append({"node": "8", "input": "seed"})

        mapping, review = self.carried()

        self.assertEqual(self.parameter("seed", mapping)["targets"], [{"node": "4", "input": "seed"}])
        self.assertEqual(review, [("seed", "It no longer writes to seed of node 8, which is gone.")])

    def test_a_step_that_was_never_changed_follows_the_template(self):
        self.old["3"]["class_type"] = self.new["3"]["class_type"] = "MadeUpTiles"
        self.mapping = suggest(self.old, DEFINITIONS)
        for name in ("width", "height"):  # as they were saved before there were steps
            del self.parameter(name)["step"]
        self.parameter("height")["default"] = 500

        mapping, review = self.carried()

        self.assertEqual((self.parameter("width", mapping)["step"], self.parameter("height", mapping).get("step")), (16, None))
        self.assertEqual(review, [("width", "Only multiples of 16 are accepted now, as the template needs.")])

    def test_a_step_the_user_removed_stays_removed(self):
        self.old["3"]["class_type"] = self.new["3"]["class_type"] = "MadeUpTiles"
        self.mapping = suggest(self.old, DEFINITIONS)
        self.parameter("width")["step"] = None

        self.assertEqual(self.carried(), (self.mapping, []))
        _, review = carry_over(self.old, self.mapping, self.new, DEFINITIONS, checked=suggest(self.new, DEFINITIONS))
        self.assertEqual(review, [{"param": "width", "message": "The template takes multiples of 16. Yours takes any whole number."}])

    def test_a_step_goes_when_the_template_no_longer_needs_it(self):
        self.old["3"]["class_type"] = "MadeUpTiles"
        self.mapping = suggest(self.old, DEFINITIONS)

        mapping, review = self.carried()

        self.assertIsNone(self.parameter("width", mapping)["step"])
        self.assertIn(("width", "Any whole number is accepted now, as the template needs no step."), review)

    def test_results(self):
        self.new["60"] = self.new.pop("6")

        mapping, review = self.carried()

        self.assertEqual(mapping["outputs"], ["60"])
        self.assertEqual(review, [("outputs", "The nodes that produced results are gone. Check the new choice.")])

    def test_something_new_is_added_but_not_what_the_user_removed(self):
        self.mapping["parameters"] = [p for p in self.mapping["parameters"] if p["name"] != "cfg"]
        self.new = with_references()

        mapping, review = self.carried()

        self.assertIsNone(self.parameter("cfg", mapping))
        self.assertEqual([t["node"] for t in self.parameter("images", mapping)["targets"]], ["20", "21"])
        self.assertIn(("images", "This is new in the template."), review)
        self.assertEqual(find_problems(self.new, DEFINITIONS, mapping), [])

    def test_an_input_that_is_now_connected(self):
        self.new["90"] = node("MadeUpNumber", value=512)
        self.new["3"]["inputs"]["width"] = ["90", 0]
        self.parameter("width").update(kind=None)

        self.assertIn(("width", "Its input is now set by another node, so callers can no longer set it."), self.carried()[1])

    def test_another_file_that_the_template_can_take(self):
        self.old, self.new = with_references(), with_references()
        for graph in (self.old, self.new):
            del graph["1"]["inputs"]["image2"], graph["21"], graph["22"]
        self.mapping = suggest(self.old, DEFINITIONS)
        self.new["21"] = node("MadeUpPhoto", image="b.png")
        self.new["1"]["inputs"]["image2"] = ["21", 0]

        mapping, review = self.carried()

        self.assertEqual(len(self.parameter("images", mapping)["targets"]), 1)
        message = "The template can also use it for MadeUpPhoto (node 21), image. Add that if callers should set it."
        self.assertEqual(review, [("images", message)])

    def video(self, fps_is_mapped):
        self.old, self.new = text_to_video(), text_to_video()
        self.new["7"]["inputs"]["fps"] = 24.0
        self.mapping = suggest(self.old, DEFINITIONS)
        if not fps_is_mapped:
            self.mapping["parameters"] = [p for p in self.mapping["parameters"] if p["name"] != "fps"]

    def test_a_new_frame_rate_keeps_the_length_in_seconds(self):
        for fps_is_mapped in (True, False):
            self.video(fps_is_mapped)
            self.new["3"]["inputs"]["length"] = 121

            mapping, review = self.carried()

            self.assertIn(("duration", "The template now makes 24 frames a second instead of 16."), review)
            self.assertEqual(self.parameter("duration", mapping)["default"], 5.04)
            self.assertEqual(apply(self.new, mapping, {})["3"]["inputs"]["length"], 121)
            self.assertEqual(apply(self.new, mapping, {"duration": 5})["3"]["inputs"]["length"], 121)

    def test_a_frame_rate_the_user_chose_is_kept_but_flagged(self):
        self.video(fps_is_mapped=False)
        self.parameter("duration")["targets"][0]["convert"]["fps"] = 12

        mapping, review = self.carried()

        self.assertEqual(self.parameter("duration", mapping)["targets"][0]["convert"]["fps"], 12)
        self.assertIn(("duration", "The template now makes 24 frames a second instead of 16. Yours is still 12."), review)

    def test_problems_that_remain_are_flagged(self):
        look = {"name": "mode", "kind": None, "type": "choice", "default": "slow", "targets": [{"node": "50", "input": "mode"}]}
        self.old["50"] = node("MadeUpTuning", shift=1.0, mode="good", tiled=True, look="warm")
        self.new["50"] = node("MadeUpTuning", shift=1.0, mode="good", tiled=True, look="warm")
        self.mapping["parameters"].append(look)

        self.assertEqual(self.carried()[1], [("mode", "The default must be one of: fast, good.")])

    def test_neither_input_is_changed(self):
        before = repr((self.old, self.mapping, self.new))
        self.new["4"]["inputs"]["steps"] = 4
        self.carried()
        self.new["4"]["inputs"]["steps"] = 20

        self.assertEqual(repr((self.old, self.mapping, self.new)), before)
