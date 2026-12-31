import unittest

from tests.graphs import DEFINITIONS, node, text_to_image, text_to_video
from workflow_endpoints.mapping import apply, find_problems, value_problem
from workflow_endpoints.suggestion import candidates, suggest


def targets(suggestion):
    return {p["name"]: [(t["node"], t["input"]) for t in p["targets"]] for p in suggestion["parameters"]}


class SuggestTest(unittest.TestCase):
    def test_a_plain_text_to_image_graph(self):
        self.assertEqual(
            suggest(text_to_image(), DEFINITIONS),
            {
                "task": "text-to-image",
                "parameters": [
                    {"name": "prompt", "kind": "prompt", "type": "string", "default": "a red fox", "targets": [{"node": "1", "input": "text"}]},
                    {"name": "negative_prompt", "kind": "negative_prompt", "type": "string", "default": "blurry", "targets": [{"node": "2", "input": "text"}]},
                    {"name": "width", "kind": "width", "type": "integer", "default": 640, "targets": [{"node": "3", "input": "width"}]},
                    {"name": "height", "kind": "height", "type": "integer", "default": 480, "targets": [{"node": "3", "input": "height"}]},
                    {"name": "seed", "kind": "seed", "type": "integer", "default": 7, "targets": [{"node": "4", "input": "seed"}]},
                    {"name": "steps", "kind": "steps", "type": "integer", "default": 20, "targets": [{"node": "4", "input": "steps"}]},
                    {"name": "cfg", "kind": "cfg", "type": "number", "default": 4.5, "targets": [{"node": "4", "input": "cfg"}]},
                ],
                "outputs": ["6"],
            },
        )

    def test_one_prompt_used_for_both_sides_has_no_negative(self):
        graph = text_to_image()
        graph["4"]["inputs"]["negative"] = ["8", 0]
        graph["8"] = node("MadeUpNoNegative", conditioning=["1", 0])

        found = targets(suggest(graph, DEFINITIONS))

        self.assertEqual(found["prompt"], [("1", "text")])
        self.assertNotIn("negative_prompt", found)

    def test_nodes_inside_a_subgraph(self):
        inside = {"1": "20:1", "2": "20:2", "3": "20:3", "4": "20:4:1", "5": "20:5", "6": "6", "9": "20:9"}
        graph = {
            inside[key]: {
                **value,
                "inputs": {k: [inside[v[0]], v[1]] if isinstance(v, list) else v for k, v in value["inputs"].items()},
            }
            for key, value in text_to_image().items()
        }

        found = targets(suggest(graph, DEFINITIONS))

        self.assertEqual(found["prompt"], [("20:1", "text")])
        self.assertEqual(found["seed"], [("20:4:1", "seed")])

    def test_a_value_supplied_through_a_link(self):
        graph = text_to_image()
        graph["1"]["inputs"]["text"] = ["30", 0]
        graph["30"] = node("MadeUpText", value="a red fox")
        graph["3"]["inputs"]["width"] = ["31", 0]
        graph["31"] = node("MadeUpInt", value=640)

        found = targets(suggest(graph, DEFINITIONS))

        self.assertEqual(found["prompt"], [("30", "value")])
        self.assertEqual(found["width"], [("31", "value")])

    def test_a_calculated_size_is_traced_to_the_input_with_that_title(self):
        graph = text_to_image()
        graph["3"]["inputs"].update(width=["32", 0], height=["33", 0])
        graph["32"] = node("MadeUpHalf", a=["34", 0])
        graph["33"] = node("MadeUpHalf", a=["35", 0])
        graph["34"] = node("MadeUpInt", "Width", value=1280)
        graph["35"] = node("MadeUpInt", "Some number", value=720)

        found = targets(suggest(graph, DEFINITIONS))

        self.assertEqual(found["width"], [("34", "value")])
        self.assertNotIn("height", found)

    def test_a_second_pass_shares_the_seed_but_keeps_its_own_steps(self):
        graph = text_to_image()
        graph["40"] = node(
            "MadeUpSampler", seed=1, steps=5, cfg=4.5, positive=["1", 0], negative=["2", 0], latent_image=["4", 0]
        )
        graph["5"]["inputs"]["samples"] = ["40", 0]

        found = targets(suggest(graph, DEFINITIONS))

        self.assertEqual(found["seed"], [("4", "seed"), ("40", "seed")])
        self.assertEqual(found["steps"], [("4", "steps")])
        self.assertEqual(found["cfg"], [("4", "cfg"), ("40", "cfg")])
        self.assertEqual(found["width"], [("3", "width")])

    def test_saved_files_are_preferred_over_previews(self):
        graph = text_to_image()
        graph["50"] = node("MadeUpPeek", images=["5", 0])
        graph["51"] = node("SaveMadeUpImage", images=["5", 0], filename_prefix="y")

        self.assertEqual(suggest(graph, DEFINITIONS)["outputs"], ["6", "51"])

    def test_previews_are_used_when_nothing_is_saved(self):
        graph = {"1": node("MadeUpPhoto", image="a.png"), "2": node("MadeUpPeek", images=["1", 0])}

        self.assertEqual(suggest(graph, DEFINITIONS)["outputs"], ["2"])

    def test_the_task_depends_on_what_goes_in_and_comes_out(self):
        edit = text_to_image()
        edit["60"] = node("MadeUpPhoto", image="a.png")
        animate = {"1": node("MadeUpPhoto", image="a.png"), "2": node("SaveMadeUpVideo", video=["1", 0])}

        self.assertEqual(suggest(edit, DEFINITIONS)["task"], "image-to-image")
        self.assertEqual(suggest(animate, DEFINITIONS)["task"], "image-to-video")

    def test_the_only_text_is_the_prompt_when_there_is_no_sampler(self):
        graph = {"1": node("MadeUpWords", text="tell a story"), "2": node("MadeUpPeek", images=["1", 0])}

        self.assertEqual(targets(suggest(graph, DEFINITIONS)), {"prompt": [("1", "text")]})

        graph["3"] = node("MadeUpWords", text="or a joke")
        self.assertEqual(targets(suggest(graph, DEFINITIONS)), {})

    def test_a_graph_where_nothing_can_be_suggested(self):
        graph = {
            "1": node("MadeUpPhoto", image="a.png"),
            "2": node("MadeUpFilter", image=["1", 0], strength=0.5),
            "3": node("SaveMadeUpImage", images=["2", 0], filename_prefix="x"),
        }

        graph["1"] = node("MadeUpLoader")

        self.assertEqual(suggest(graph, DEFINITIONS), {"task": "text-to-image", "parameters": [], "outputs": ["3"]})


    def test_the_length_of_a_video_is_suggested_in_seconds(self):
        mapping = suggest(text_to_video(), DEFINITIONS)

        self.assertEqual(
            [p for p in mapping["parameters"] if p["name"] in ("duration", "fps")],
            [
                {
                    "name": "duration",
                    "kind": "duration",
                    "type": "number",
                    "default": 5.06,
                    "targets": [{"node": "3", "input": "length", "convert": {"to": "frames", "fps": 16.0, "step": 4, "offset": 1}}],
                },
                {"name": "fps", "kind": "fps", "type": "number", "default": 16.0, "targets": [{"node": "7", "input": "fps"}]},
            ],
        )

    def test_a_length_from_a_number_node_keeps_the_grid_of_the_node_it_feeds(self):
        graph = text_to_video()
        graph["3"]["inputs"]["length"] = ["40", 0]
        graph["40"] = node("MadeUpInt", "Length", value=81)

        found = {p["name"]: p for p in suggest(graph, DEFINITIONS)["parameters"]}

        self.assertEqual(
            found["duration"]["targets"],
            [{"node": "40", "input": "value", "convert": {"to": "frames", "fps": 16.0, "step": 4, "offset": 1}}],
        )

    def test_a_number_node_named_duration_already_counts_seconds(self):
        graph = text_to_video()
        graph["3"]["inputs"]["length"] = ["40", 0]
        graph["40"] = node("MadeUpHalf", a=["41", 0])
        graph["41"] = node("MadeUpInt", "Float (Duration)", value=5)

        found = {p["name"]: p for p in suggest(graph, DEFINITIONS)["parameters"]}

        self.assertEqual(found["duration"]["default"], 5)
        self.assertEqual(found["duration"]["targets"], [{"node": "41", "input": "value", "convert": {"to": "integer"}}])
        self.assertNotIn("fps", found)  # the calculation may count on it

    def test_a_single_frame_has_no_duration(self):
        graph = text_to_video()
        graph["3"]["inputs"]["length"] = 1

        self.assertNotIn("duration", targets(suggest(graph, DEFINITIONS)))

    def test_a_frame_rate_multiplier_is_not_a_frame_rate(self):
        graph = text_to_video()
        graph["7"]["inputs"]["fps"] = ["41", 0]
        graph["41"] = node("MadeUpHalf", a=["42", 0], b=["60", 0])
        graph["42"] = node("MadeUpFloat", value=2.0)
        graph["60"] = node("MadeUpPhoto", image="a.png")

        self.assertNotIn("fps", targets(suggest(graph, DEFINITIONS)))

    def test_one_number_for_both_sides_of_a_square_is_suggested_once(self):
        graph = text_to_image()
        graph["3"]["inputs"].update(width=["40", 0], height=["40", 0])
        graph["40"] = node("MadeUpInt", value=512)

        found = targets(suggest(graph, DEFINITIONS))

        self.assertEqual(found["width"], [("40", "value")])
        self.assertNotIn("height", found)

    def steps(self, graph):
        return {p["name"]: p["step"] for p in suggest(graph, DEFINITIONS)["parameters"] if "step" in p}

    def test_sizes_take_the_step_of_the_node(self):
        graph = text_to_image()
        graph["3"]["class_type"] = "MadeUpTiles"

        self.assertEqual(self.steps(graph), {"width": 16, "height": 16})
        self.assertEqual(find_problems(graph, DEFINITIONS, suggest(graph, DEFINITIONS)), [])

    def test_a_size_from_a_number_node_suits_every_node_it_feeds(self):
        graph = text_to_image()
        graph["3"] = node("MadeUpTiles", width=["31", 0], height=480)
        graph["8"] = node("MadeUpBlocks", width=["31", 0], height=480)
        graph["31"] = node("MadeUpInt", value=960)

        self.assertEqual(self.steps(graph), {"width": 48, "height": 16})

    def test_a_template_that_breaks_the_step_itself_has_none(self):
        graph = text_to_image()
        graph["3"] = node("MadeUpTiles", width=640, height=470)

        self.assertEqual(self.steps(graph), {"width": 16})

    def test_a_song_has_lyrics_and_a_length_in_seconds(self):
        graph = text_to_image()
        graph["1"] = node("MadeUpSong", words="calm", lyrics="la la", seconds=30.0)

        found = targets(suggest(graph, DEFINITIONS))

        self.assertEqual(found["lyrics"], [("1", "lyrics")])
        self.assertEqual(found["duration"], [("1", "seconds")])


class CandidatesTest(unittest.TestCase):
    def test_lists_what_can_be_set_and_what_produces_results(self):
        graph = {
            "1": node("MadeUpTuning", "Tuning", shift=3.0, mode="fast", tiled=False, look="warm"),
            "2": node("MadeUpWords", text="hi", clip=["9", 0]),
            "3": node("MadeUpFrames", width=8, height=8, length=81),
            "4": node("MadeUpPhoto", image="a.png"),
            "5": node("MadeUpPeek", "Look", images=["4", 0]),
        }

        found = candidates(graph, DEFINITIONS)

        self.assertEqual(found["outputs"], [{"node": "5", "title": "Look"}])
        self.assertEqual(
            found["inputs"][:5],
            [
                {"node": "1", "title": "Tuning", "input": "shift", "type": "number", "value": 3.0},
                {"node": "1", "title": "Tuning", "input": "mode", "type": "choice", "value": "fast", "choices": ["fast", "good"]},
                {"node": "1", "title": "Tuning", "input": "tiled", "type": "boolean", "value": False},
                {"node": "1", "title": "Tuning", "input": "look", "type": "choice", "value": "warm", "choices": ["warm", "cold"]},
                {"node": "2", "title": "MadeUpWords", "input": "text", "type": "string", "value": "hi"},
            ],
        )
        self.assertEqual([(i["node"], i["input"]) for i in found["inputs"][5:]], [("3", "width"), ("3", "height"), ("3", "length"), ("4", "image")])
        self.assertEqual(found["inputs"][7]["frames"], {"to": "frames", "fps": 24, "step": 4, "offset": 1})


class FindProblemsTest(unittest.TestCase):
    def setUp(self):
        self.graph = text_to_image()
        self.mapping = suggest(self.graph, DEFINITIONS)

    def problems(self):
        return [(p["param"], p["message"]) for p in find_problems(self.graph, DEFINITIONS, self.mapping)]

    def parameter(self, name):
        return next(p for p in self.mapping["parameters"] if p["name"] == name)

    def test_a_suggested_mapping_has_none(self):
        self.assertEqual(self.problems(), [])

    def test_a_missing_node(self):
        self.parameter("seed")["targets"] = [{"node": "404", "input": "seed"}]
        self.assertEqual(self.problems(), [("seed", "Node 404 is not in the graph.")])

    def test_a_missing_input(self):
        self.parameter("seed")["targets"] = [{"node": "4", "input": "sede"}]
        self.assertEqual(self.problems(), [("seed", "Node 4 has no input sede.")])

    def test_an_input_that_is_connected_to_another_node(self):
        self.parameter("prompt")["targets"] = [{"node": "1", "input": "clip"}]
        self.assertEqual(self.problems(), [("prompt", "Input clip of node 1 is connected to another node.")])

    def test_a_wrong_value_type(self):
        self.parameter("prompt")["targets"] = [{"node": "4", "input": "steps"}]
        self.assertEqual(self.problems(), [("prompt", "Input steps of node 4 takes integer, not string.")])

    def test_a_list_of_choices_is_not_text(self):
        graph = text_to_image() | {"70": node("MadeUpModel", "Prompt", value="other.safetensors", file="other.safetensors")}
        definitions = DEFINITIONS | {"MadeUpModel": {"input": {"required": {"value": [["other.safetensors"], {}]}}}}
        mapping = suggest(graph, definitions)
        self.assertEqual(targets(mapping)["prompt"], [("1", "text")])

        mapping["parameters"][0]["targets"] = [{"node": "70", "input": "value"}]

        self.assertEqual(
            find_problems(graph, definitions, mapping),
            [{"param": "prompt", "message": "Input value of node 70 takes choice, not string."}],
        )

    def test_a_default_of_the_wrong_type(self):
        self.parameter("steps")["default"] = "many"
        self.assertEqual(self.problems(), [("steps", "The default must be integer.")])

    def test_unknown_repeated_and_unconnected_parameters(self):
        self.parameter("cfg")["kind"] = "wibble"
        self.parameter("steps")["targets"] = []
        self.mapping["parameters"].append(dict(self.parameter("seed")))
        self.assertEqual(
            self.problems(),
            [
                ("steps", "Choose at least one node input."),
                ("cfg", "This is not a known kind of parameter."),
                ("seed", "Another parameter has this name."),
            ],
        )

    def extra(self, name="shift", node_id="50", input_name="shift", default=3.0, **fields):
        self.graph["50"] = node("MadeUpTuning", shift=3.0, mode="fast", tiled=False, look="warm")
        target = {"node": node_id, "input": input_name}
        self.mapping["parameters"].append({"name": name, "kind": None, "default": default, "targets": [target], **fields})

    def test_template_specific_settings_of_every_type(self):
        self.extra("shift")
        self.extra("mode", input_name="mode", default="good")
        self.extra("look", input_name="look", default="cold")
        self.extra("tiled", input_name="tiled", default=True)
        self.assertEqual(self.problems(), [])

    def test_template_specific_settings_that_do_not_fit(self):
        self.extra("steps", default=1.0)
        self.extra("mode", input_name="mode", default="slow")
        self.extra("tiled", input_name="tiled", default="yes")
        self.assertEqual(
            self.problems(),
            [
                ("steps", "Another parameter has this name."),
                ("mode", "The default must be one of: fast, good."),
                ("tiled", "The default must be boolean."),
            ],
        )

    def test_names(self):
        self.parameter("prompt")["name"] = "description"
        self.assertEqual(self.problems(), [])
        for name in ("Bad name", "", "1st", "extra", "x" * 65):
            self.parameter("description")["name"] = name
            self.assertEqual(self.problems(), [(name, "Use lowercase letters, digits and _ for the name, starting with a letter.")] if name != "extra" else [(name, "This name is reserved.")])
            self.mapping["parameters"][0]["name"] = "description"

    def test_a_shared_name_keeps_its_meaning(self):
        for name in ("lyrics", "images"):
            self.mapping["parameters"][0]["name"] = name
            self.assertEqual(self.problems(), [(name, "This name is reserved for another shared parameter.")])

    def test_limits(self):
        width = self.parameter("width")
        width.update(minimum=64, maximum=1024)
        self.assertEqual(self.problems(), [])
        width.update(minimum=700)
        self.assertEqual(self.problems(), [("width", "The default must be at least 700.")])
        width.update(minimum=2000)
        self.assertEqual(self.problems(), [("width", "The lowest value is above the highest.")])
        width.update(minimum=None, maximum=None)
        self.parameter("prompt").update(minimum=1)
        self.assertEqual(self.problems(), [("prompt", "Only numbers have limits.")])

    def test_steps(self):
        cases = [
            ("width", {"step": 16}, []),
            ("width", {"step": 24}, ["The default must be a multiple of 24, such as 624 or 648."]),
            ("width", {"step": 0}, ["The step must be at least 1."]),
            ("cfg", {"step": 2}, ["Only whole numbers other than the seed have a step."]),
            ("seed", {"step": 7}, ["Only whole numbers other than the seed have a step."]),
            ("prompt", {"step": 2}, ["Only whole numbers other than the seed have a step."]),
        ]
        for name, change, messages in cases:
            mapping = suggest(text_to_image(), DEFINITIONS)
            next(p for p in mapping["parameters"] if p["name"] == name).update(change)
            found = find_problems(text_to_image(), DEFINITIONS, mapping)
            self.assertEqual([p["message"] for p in found], messages, (name, change))

    def test_one_input_set_by_two_parameters(self):
        self.parameter("height")["targets"] = [{"node": "3", "input": "width"}]
        self.assertEqual(self.problems(), [("height", "Input width of node 3 is already set by width.")])

    def test_a_number_written_as_an_integer_must_say_how(self):
        self.graph = text_to_video()
        self.mapping = suggest(self.graph, DEFINITIONS)
        self.parameter("duration")["targets"][0].pop("convert")
        self.assertEqual(self.problems(), [("duration", "Input length of node 3 takes integer, not number.")])
        for convert in ({"to": "frames", "fps": 0, "step": 4, "offset": 1}, {"to": "frames", "fps": 16, "step": 0, "offset": 1}):
            self.parameter("duration")["targets"][0]["convert"] = convert
            self.assertEqual(self.problems(), [("duration", "Frames need a frame rate and a step above 0.")])

    def test_outputs_and_task(self):
        self.mapping.update(task="dance", outputs=[])
        self.assertEqual(
            self.problems(), [("task", "This is not a known task."), ("outputs", "Choose at least one output node.")]
        )
        self.mapping.update(task="text-to-image", outputs=["4", "404"])
        self.assertEqual(
            self.problems(),
            [("outputs", "Node 4 does not produce results."), ("outputs", "Node 404 is not in the graph.")],
        )


class ApplyTest(unittest.TestCase):
    def test_changes_only_the_mapped_inputs_and_not_the_original(self):
        graph = text_to_image()
        mapping = suggest(graph, DEFINITIONS)

        result = apply(graph, mapping, {"prompt": "a blue whale", "seed": 99})

        expected = text_to_image()
        expected["1"]["inputs"]["text"] = "a blue whale"
        expected["4"]["inputs"]["seed"] = 99
        self.assertEqual(result, expected)
        self.assertEqual(graph, text_to_image())

    def test_defaults_fill_in_what_is_left_out(self):
        graph = text_to_image()
        mapping = suggest(graph, DEFINITIONS)
        next(p for p in mapping["parameters"] if p["name"] == "steps")["default"] = 8

        self.assertEqual(apply(graph, mapping, {})["4"]["inputs"]["steps"], 8)

    def test_one_parameter_writes_to_several_nodes(self):
        graph = text_to_image()
        mapping = suggest(graph, DEFINITIONS)
        mapping["parameters"] = [
            {"name": "size", "kind": "width", "default": 640, "targets": [{"node": "3", "input": "width"}, {"node": "3", "input": "height"}]}
        ]

        self.assertEqual(apply(graph, mapping, {"size": 512})["3"]["inputs"], {"width": 512, "height": 512})

    def test_seconds_become_a_frame_count_the_node_accepts(self):
        graph = text_to_video()
        mapping = suggest(graph, DEFINITIONS)
        cases = [  # seconds, frames a second, 4n+1 frames
            ({}, 81),
            ({"duration": 5}, 81),
            ({"duration": 3}, 49),
            ({"duration": 0.01}, 1),
            ({"duration": 5, "fps": 24.0}, 121),
        ]
        for values, frames in cases:
            self.assertEqual(apply(graph, mapping, values)["3"]["inputs"]["length"], frames, values)

    def test_seconds_use_the_fixed_frame_rate_when_callers_cannot_set_it(self):
        graph = text_to_video()
        mapping = suggest(graph, DEFINITIONS)
        mapping["parameters"] = [p for p in mapping["parameters"] if p["name"] != "fps"]

        self.assertEqual(apply(graph, mapping, {"duration": 3})["3"]["inputs"]["length"], 49)

    def test_a_number_is_rounded_for_an_input_that_takes_integers(self):
        graph = {"1": node("MadeUpInt", value=5)}
        parameter = {"name": "duration", "kind": "duration", "default": 5}
        parameter["targets"] = [{"node": "1", "input": "value", "convert": {"to": "integer"}}]

        self.assertEqual(apply(graph, {"parameters": [parameter]}, {"duration": 7.5})["1"]["inputs"]["value"], 8)


class ValueProblemTest(unittest.TestCase):
    def test_limits_are_part_of_the_check(self):
        steps = {"name": "steps", "kind": "steps", "type": "integer", "minimum": 1, "maximum": 50}
        for value, problem in ((1, None), (50, None), (0, "must be at least 1"), (51, "must be at most 50"), (2.5, "must be integer"), (True, "must be integer")):
            self.assertEqual(value_problem(steps, value), problem)

    def test_a_value_off_the_step_names_the_nearest_ones(self):
        parameter = {"type": "integer", "kind": "width", "minimum": 100, "maximum": 500, "step": 16}
        cases = {112: None, 496: None, 300: "288 or 304", 105: "112", 499: "496"}
        for value, nearest in cases.items():
            problem = nearest and f"must be a multiple of 16, such as {nearest}"
            self.assertEqual(value_problem(parameter, value), problem, value)
        self.assertEqual(value_problem({**parameter, "minimum": 1, "maximum": 10}, 5), "must be a multiple of 16")
        self.assertEqual(value_problem({**parameter, "minimum": None}, 5), "must be a multiple of 16, such as 16")
        own = {"type": "integer", "kind": None, "step": 8}  # may well be 0 or less
        self.assertEqual(value_problem(own, 3), "must be a multiple of 8, such as 0 or 8")
        self.assertEqual(value_problem(own, -5), "must be a multiple of 8, such as -8 or 0")

    def test_numbers_too_large_to_calculate_with(self):
        for kind in ("duration", "fps", "cfg", None):
            for value in (1e308, -1e308, 10**400):
                self.assertIsNotNone(value_problem({"name": "x", "kind": kind, "type": "number"}, value))

    def test_a_duration_is_more_than_nothing(self):
        duration = {"name": "seconds", "kind": "duration", "type": "number"}
        self.assertEqual(value_problem(duration, 0), "must be above 0")
        self.assertIsNone(value_problem(duration, 0.5))
