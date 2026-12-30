"""Made-up node definitions and graphs, in ComfyUI's formats.

The node types don't exist, so a rule that relies on a real type name fails.
"""

INT = ["INT", {}]
FLOAT = ["FLOAT", {}]
TEXT = ["STRING", {"multiline": True}]


def definition(output_node=False, **inputs):
    return {"input": {"required": inputs}, "output_node": output_node}


DEFINITIONS = {
    "MadeUpWords": definition(text=TEXT, clip=["CLIP", {}]),
    "MadeUpCanvas": definition(width=INT, height=INT),
    "MadeUpSampler": definition(
        seed=INT, steps=INT, cfg=FLOAT, positive=["CONDITIONING", {}], negative=["CONDITIONING", {}],
        latent_image=["LATENT", {}],
    ),
    "MadeUpNoNegative": definition(conditioning=["CONDITIONING", {}]),
    "MadeUpDecode": definition(samples=["LATENT", {}]),
    "MadeUpInt": definition(value=INT),
    "MadeUpText": definition(value=TEXT),
    "MadeUpHalf": definition(a=INT),
    "MadeUpFilter": definition(image=["IMAGE", {}], strength=FLOAT),
    "SaveMadeUpImage": definition(True, images=["IMAGE", {}], filename_prefix=["STRING", {}]),
    "SaveMadeUpVideo": definition(True, video=["VIDEO", {}]),
    "MadeUpPeek": definition(True, images=["IMAGE", {}]),
    "MadeUpFrames": definition(width=INT, height=INT, length=["INT", {"min": 1, "step": 4, "max": 1000}]),
    "MadeUpClip": definition(images=["IMAGE", {}], fps=["FLOAT", {"min": 1.0, "max": 120.0}]),
    "MadeUpFloat": definition(value=FLOAT),
    "MadeUpSong": definition(words=TEXT, lyrics=TEXT, seconds=FLOAT),
    "MadeUpTuning": definition(
        shift=["FLOAT", {"min": 0.0, "max": 10.0}], mode=[["fast", "good"], {}], tiled=["BOOLEAN", {}],
        look=["COMBO", {"options": ["warm", "cold"]}],
    ),
    "MadeUpModel": definition(file=[["other.safetensors", "SDXL/a.safetensors"], {}]),
    "MadeUpPhoto": definition(image=[["a.png"], {"image_upload": True}]),
}


def node(class_type, title="", **inputs):
    return {"class_type": class_type, "inputs": inputs, "_meta": {"title": title or class_type}}


def text_to_image():
    return {
        "1": node("MadeUpWords", text="a red fox", clip=["9", 0]),
        "2": node("MadeUpWords", text="blurry", clip=["9", 0]),
        "3": node("MadeUpCanvas", width=640, height=480),
        "4": node(
            "MadeUpSampler", seed=7, steps=20, cfg=4.5, positive=["1", 0], negative=["2", 0], latent_image=["3", 0]
        ),
        "5": node("MadeUpDecode", samples=["4", 0]),
        "6": node("SaveMadeUpImage", images=["5", 0], filename_prefix="x"),
        "9": node("MadeUpLoader"),
    }


def text_to_video():
    """81 frames at 16 a second."""
    graph = text_to_image()
    graph["3"] = node("MadeUpFrames", width=640, height=480, length=81)
    graph["7"] = node("MadeUpClip", images=["5", 0], fps=16.0)
    graph["6"] = node("SaveMadeUpVideo", video=["7", 0])
    return graph
