"""Made-up node definitions and graphs, in ComfyUI's formats.

The node types don't exist, so a rule that relies on a real type name fails.
"""

INT = ["INT", {}]
FLOAT = ["FLOAT", {}]
TEXT = ["STRING", {"multiline": True}]


def definition(output_node=False, optional=None, **inputs):
    return {"input": {"required": inputs, "optional": optional or {}}, "output_node": output_node}


def numbered(least, kind="IMAGE"):
    """An input that grows as more is connected: pictures.picture0, pictures.picture1 and so on."""
    return ["COMFY_AUTOGROW_V3", {"template": {"input": {"required": {"p": [kind, {}]}}, "prefix": "picture", "min": least, "max": 9}}]


DEFINITIONS = {
    "MadeUpWords": definition(text=TEXT, clip=["CLIP", {}]),
    "MadeUpCanvas": definition(width=INT, height=INT),
    "MadeUpTiles": definition(width=["INT", {"min": 16, "step": 16}], height=["INT", {"min": 16, "step": 16}]),
    "MadeUpBlocks": definition(width=["INT", {"min": 48, "step": 24}], height=["INT", {"min": 48, "step": 24}]),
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
    "MadeUpMovie": definition(file=["COMBO", {"options": [], "video_upload": True}]),
    "MadeUpTune": definition(audio=["COMBO", {"options": [], "audio_upload": True}]),
    "MadeUpShape": definition(model_file=["COMBO", {"options": ["none"], "file_upload": True}]),
    "MadeUpBrush": definition(mask=["STRING", {"image_upload": True, "default": ""}]),
    "MadeUpShrink": definition(image=["IMAGE", {}], width=INT),
    "MadeUpGuide": definition(
        text=TEXT, optional={"image1": ["IMAGE", {}], "image2": ["IMAGE", {}], "video": ["VIDEO", {}], "audio": ["AUDIO", {}],
                             "area": ["MASK", {}], "shape": ["MESH", {}]},
    ),
    "MadeUpBlend": definition(first=["IMAGE", {}], second=["IMAGE", {}]),
    "MadeUpCutout": definition(image=["IMAGE", {}], area=["MASK", {}]),
    "MadeUpAlbum": definition(pictures=numbered(1)),
    "MadeUpChoice": definition(
        mode=["COMFY_DYNAMICCOMBO_V3", {"options": [
            {"key": "one", "inputs": {"required": {}}},
            {"key": "two", "inputs": {"required": {"first": ["IMAGE", {}]}, "optional": {"second": ["IMAGE", {}]}}},
        ]}],
    ),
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


def with_references():
    """Two pictures guide the sampler. The second one is made smaller first."""
    graph = text_to_image()
    graph["1"] = node("MadeUpGuide", text="a red fox", image1=["20", 0], image2=["22", 0])
    graph["20"] = node("MadeUpPhoto", image="a.png")
    graph["21"] = node("MadeUpPhoto", image="b.png")
    graph["22"] = node("MadeUpShrink", image=["21", 0], width=512)
    return graph


def text_to_video():
    """81 frames at 16 a second."""
    graph = text_to_image()
    graph["3"] = node("MadeUpFrames", width=640, height=480, length=81)
    graph["7"] = node("MadeUpClip", images=["5", 0], fps=16.0)
    graph["6"] = node("SaveMadeUpVideo", video=["7", 0])
    return graph
