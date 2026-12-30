import unittest

from tests.graphs import DEFINITIONS, node, text_to_image
from workflow_endpoints.mapping import apply, find_problems, suggest


def targets(suggestion):
    return {p["name"]: [(t["node"], t["input"]) for t in p["targets"]] for p in suggestion["parameters"]}


class SuggestTest(unittest.TestCase):
    def test_a_plain_text_to_image_graph(self):
        self.assertEqual(
            suggest(text_to_image(), DEFINITIONS),
            {
                "task": "text-to-image",
                "parameters": [
                    {"name": "prompt", "type": "string", "default": "a red fox", "targets": [{"node": "1", "input": "text"}]},
                    {"name": "negative_prompt", "type": "string", "default": "blurry", "targets": [{"node": "2", "input": "text"}]},
                    {"name": "width", "type": "integer", "default": 640, "targets": [{"node": "3", "input": "width"}]},
                    {"name": "height", "type": "integer", "default": 480, "targets": [{"node": "3", "input": "height"}]},
                    {"name": "seed", "type": "integer", "default": 7, "targets": [{"node": "4", "input": "seed"}]},
                    {"name": "steps", "type": "integer", "default": 20, "targets": [{"node": "4", "input": "steps"}]},
                    {"name": "cfg", "type": "number", "default": 4.5, "targets": [{"node": "4", "input": "cfg"}]},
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

        self.assertEqual(suggest(graph, DEFINITIONS), {"task": "image-to-image", "parameters": [], "outputs": ["3"]})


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
            [{"param": "prompt", "message": "Input value of node 70 takes another kind of value, not string."}],
        )

    def test_a_default_of_the_wrong_type(self):
        self.parameter("steps")["default"] = "many"
        self.assertEqual(self.problems(), [("steps", "The default must be integer.")])

    def test_unknown_repeated_and_unconnected_parameters(self):
        self.parameter("cfg")["name"] = "wibble"
        self.parameter("steps")["targets"] = []
        self.mapping["parameters"].append(dict(self.parameter("seed")))
        self.assertEqual(
            self.problems(),
            [
                ("steps", "Choose at least one node input."),
                ("wibble", "This is not a known parameter."),
                ("seed", "This parameter is listed twice."),
            ],
        )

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
