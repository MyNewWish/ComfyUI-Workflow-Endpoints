import unittest

from tests.graphs import DEFINITIONS, node, text_to_image, with_references
from workflow_endpoints.definitions import without
from workflow_endpoints.mapping import find_problems, place, unsent_files
from workflow_endpoints.suggestion import candidates, suggest


def reference(kind, *nodes, minimum=0, name=None, input="image"):
    targets = [{"node": n, "input": input} for n in nodes]
    return {"name": name or kind, "kind": kind, "default": None, "minimum": minimum, "maximum": None, "hidden": False, "targets": targets}


def mapping(*parameters, outputs=("6",)):
    return {"task": "image-to-image", "parameters": list(parameters), "outputs": list(outputs)}


class PlaceTest(unittest.TestCase):
    """What runs, for the files that callers send."""

    def placed(self, *files, graph=None):
        graph = graph or with_references()
        return place(graph, DEFINITIONS, mapping(reference("images", "20", "21")), {"images": list(files)})

    def test_all_sent(self):
        graph = with_references()

        found = self.placed("x", "y", graph=graph)

        self.assertEqual((found["20"]["inputs"]["image"], found["21"]["inputs"]["image"]), ("x", "y"))
        self.assertEqual(found.keys(), graph.keys())
        self.assertEqual(graph, with_references())

    def test_one_left_out(self):
        found = self.placed("x")

        self.assertEqual(found["1"]["inputs"], {"text": "a red fox", "image1": ["20", 0]})
        self.assertEqual(set(with_references()) - set(found), {"21", "22"})

    def test_all_left_out(self):
        found = self.placed()

        self.assertEqual(found["1"]["inputs"], {"text": "a red fox"})
        self.assertEqual(set(with_references()) - set(found), {"20", "21", "22"})

    def test_a_sample_that_callers_cannot_replace_is_not_used(self):
        found = place(with_references(), DEFINITIONS, mapping(reference("images", "20")), {"images": ["x"]})

        self.assertNotIn("21", found)

    def test_an_input_without_a_file_stays_empty(self):
        graph = with_references()
        graph["1"]["inputs"]["area"] = ["30", 0]
        graph["30"] = node("MadeUpBrush", mask="")
        sent = mapping(reference("images", "20", "21"), reference("mask", "30", input="mask"))

        found = place(graph, DEFINITIONS, sent, {"images": ["x", "y"], "mask": []})

        self.assertEqual(found["30"]["inputs"], {"mask": ""})
        self.assertEqual(found["1"]["inputs"]["area"], ["30", 0])


    def test_a_loader_that_cannot_do_without_a_file_is_removed_even_if_it_names_none(self):
        graph = with_references()
        graph["21"]["inputs"]["image"] = ""

        self.assertNotIn("21", self.placed("x", graph=graph))


class WithoutTest(unittest.TestCase):
    def test_numbered_inputs_can_be_dropped_after_the_required_ones(self):
        graph = {
            "1": node("MadeUpPhoto", image="a.png"),
            "2": node("MadeUpPhoto", image="b.png"),
            "3": node("MadeUpAlbum", **{"pictures.picture0": ["1", 0], "pictures.picture1": ["2", 0]}),
        }

        self.assertEqual(without(graph, DEFINITIONS, ["2"])["3"]["inputs"], {"pictures.picture0": ["1", 0]})
        self.assertEqual(set(without(graph, DEFINITIONS, ["1"])), {"2"})

    def test_inputs_that_depend_on_a_choice(self):
        graph = {
            "1": node("MadeUpPhoto", image="a.png"),
            "2": node("MadeUpPhoto", image="b.png"),
            "3": node("MadeUpChoice", mode="two", **{"mode.first": ["1", 0], "mode.second": ["2", 0]}),
        }

        self.assertEqual(without(graph, DEFINITIONS, ["2"])["3"]["inputs"], {"mode": "two", "mode.first": ["1", 0]})
        self.assertEqual(set(without(graph, DEFINITIONS, ["1"])), {"2"})

    def test_an_unknown_input_counts_as_required(self):
        graph = {"1": node("MadeUpPhoto", image="a.png"), "2": node("MadeUpMystery", x=["1", 0])}

        self.assertEqual(without(graph, DEFINITIONS, ["1"]), {})


class ReferenceProblemsTest(unittest.TestCase):
    def problems(self, *parameters, graph=None, outputs=("6",)):
        found = find_problems(graph or with_references(), DEFINITIONS, mapping(*parameters, outputs=outputs))
        return [(p["param"], p["message"]) for p in found]

    def test_optional_references(self):
        self.assertEqual(self.problems(reference("images", "20", "21")), [])

    def test_removal_that_would_break_a_required_input_and_so_the_result(self):
        graph = text_to_image()
        graph["5"] = node("MadeUpFilter", image=["20", 0], strength=1.0)
        graph["20"] = node("MadeUpPhoto", image="a.png")
        expected = [("images", "Without file 1 there would be no result. Require at least 1.")]

        self.assertEqual(self.problems(reference("images", "20"), graph=graph), expected)
        self.assertEqual(self.problems(reference("images", "20", minimum=1), graph=graph), [])

    def test_only_the_files_that_can_be_left_out_matter(self):
        graph = with_references()
        graph["5"] = node("MadeUpAlbum", **{"pictures.picture0": ["20", 0], "pictures.picture1": ["21", 0]})

        self.assertEqual(self.problems(reference("images", "20", "21", minimum=1), graph=graph), [])
        self.assertEqual(
            self.problems(reference("images", "21", "20", minimum=1), graph=graph),
            [("images", "Without file 2 there would be no result. Require at least 2.")],
        )

    def test_removal_of_a_node_that_another_parameter_sets(self):
        width = {"name": "width", "kind": "width", "default": 512, "targets": [{"node": "22", "input": "width"}]}

        self.assertEqual(
            self.problems(width, reference("images", "20", "21")),
            [("images", "Without file 2, width would set nothing. Require at least 2.")],
        )

    def blended(self):
        """Both pictures go through one node, which guides the sampler only if there are pictures."""
        graph = with_references()
        graph["1"]["inputs"] = {"text": "a red fox", "image1": ["22", 0]}
        graph["22"] = node("MadeUpBlend", first=["20", 0], second=["21", 0])
        return graph

    def test_leaving_out_a_file_must_not_drop_another_one(self):
        expected = [("images", "Without file 2, another file of images would not be used. Require at least 2.")]

        self.assertEqual(self.problems(reference("images", "20", "21"), graph=self.blended()), expected)
        self.assertEqual(self.problems(reference("images", "20", "21", minimum=2), graph=self.blended()), [])

    def test_leaving_out_a_mask_must_not_drop_the_picture(self):
        graph = self.blended()
        graph["22"] = node("MadeUpCutout", image=["20", 0], area=["21", 0])

        self.assertEqual(
            self.problems(reference("images", "20"), reference("mask", "21"), graph=graph),
            [
                ("images", "Without file 1, another file of mask would not be used. Require at least 1."),
                ("mask", "Without file 1, another file of images would not be used. Require at least 1."),
            ],
        )

    def test_a_sample_beside_a_file_that_callers_send(self):
        self.assertEqual(
            self.problems(reference("images", "20"), graph=self.blended()),
            [("images", "MadeUpPhoto (node 21) needs a file from callers. Add it here.")],
        )

    def test_a_needed_sample_that_callers_cannot_replace(self):
        graph = with_references()
        graph["5"] = node("MadeUpFilter", image=["20", 0], strength=1.0)

        self.assertEqual(
            self.problems(reference("images", "21"), graph=graph),
            [("images", "MadeUpPhoto (node 20) needs a file from callers. Add it here.")],
        )
        self.assertEqual(unsent_files(graph, DEFINITIONS, mapping(reference("images", "20"))), [])

    def test_references_that_do_not_fit(self):
        text = {"name": "file", "kind": None, "default": "a.png", "targets": [{"node": "20", "input": "image"}]}
        for parameter, message in (
            (reference("videos", "20"), "Input image of node 20 takes no video files."),
            (reference("images", "4"), "Node 4 has no input image."),
            (reference("images", "20", "20"), "Input image of node 20 is already set by images."),
            (reference("images", "20", "21", minimum=3), "The least number of files must be from 0 to 2."),
            (reference("images", "20", "21", minimum=0.5), "The least number of files must be from 0 to 2."),
            (reference("mask", "20", "21"), "Choose one node input."),
            ({**reference("images", "20"), "hidden": True}, "Files can't be hidden. Remove the parameter instead."),
            ({**reference("images", "20"), "default": "a.png"}, "Files have no default."),
            ({**reference("images", "20"), "maximum": 1}, "Choose node inputs to set the largest number of files."),
            (text, "Input image of node 20 takes a file."),
        ):
            self.assertEqual(self.problems(parameter), [(parameter["name"], message)])


class SuggestReferencesTest(unittest.TestCase):
    def references(self, graph):
        found = suggest(graph, DEFINITIONS)
        self.assertEqual(find_problems(graph, DEFINITIONS, found), [])
        return {p["name"]: ([t["node"] for t in p["targets"]], p["minimum"]) for p in found["parameters"] if p["type"] == "file"}

    def test_pictures_are_in_the_order_the_template_uses_them(self):
        graph = with_references()
        graph["1"]["inputs"] = {"text": "x", "image1": ["22", 0], "image2": ["20", 0]}

        self.assertEqual(self.references(graph), {"images": (["21", "20"], 1)})

    def test_as_many_are_required_as_the_graph_needs(self):
        graph = with_references()
        graph["3"] = node("MadeUpShrink", image=["20", 0], width=64)
        self.assertEqual(self.references(graph), {"images": (["20", "21"], 1)})

        graph["3"] = node("MadeUpShrink", image=["21", 0], width=64)
        self.assertEqual(self.references(graph), {"images": (["20", "21"], 2)})

    def test_files_that_are_only_used_together_are_all_required(self):
        graph = with_references()
        graph["1"]["inputs"] = {"text": "a red fox", "image1": ["22", 0]}
        graph["22"] = node("MadeUpCutout", image=["20", 0], area=["21", 0])

        self.assertEqual(self.references(graph), {"images": (["20"], 1), "mask": (["21"], 1)})

    def test_every_kind(self):
        graph = text_to_image()
        graph["1"] = node("MadeUpGuide", text="x", video=["20", 0], audio=["21", 0], area=["22", 0], shape=["23", 0])
        graph["20"] = node("MadeUpMovie", file="a.mp4")
        graph["21"] = node("MadeUpTune", audio="a.mp3")
        graph["22"] = node("MadeUpPhoto", image="a.png")
        graph["23"] = node("MadeUpShape", model_file="a.glb")

        self.assertEqual(
            self.references(graph),
            {"videos": (["20"], 1), "audios": (["21"], 1), "mask": (["22"], 0), "model_3d": (["23"], 1)},
        )

    def test_files_that_no_result_needs_are_ignored(self):
        graph = text_to_image()
        graph["20"] = node("MadeUpPhoto", image="a.png")

        self.assertEqual(self.references(graph), {})

    def test_file_inputs_are_offered(self):
        found = [c for c in candidates(with_references(), DEFINITIONS)["inputs"] if c["node"] == "20"]

        self.assertEqual(
            found, [{"node": "20", "title": "MadeUpPhoto", "input": "image", "type": "file", "accepts": "image", "value": "a.png"}]
        )
