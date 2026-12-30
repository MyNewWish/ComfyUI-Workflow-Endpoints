"""Take five templates from install to a result, in a real ComfyUI and browser.

Not part of the normal tests. Run it with ComfyUI's Python, from any folder:

    python real_checks/check_templates.py PATH_TO_COMFYUI [--chrome PATH] [--save FOLDER] [--only NAME ...]

It starts its own ComfyUI on port 8199, without other custom nodes and with
temporary user, input, output and temp folders. No package is installed.
Missing models ARE downloaded, up to about 100 GB in all, into the model folders
of the ComfyUI you name, and stay there.

Each template is downloaded and exposed through the page with the mapping it
suggests, then run through the REST API. The first one draws a tall blue vase,
which the others use as their reference. Each result is opened and compared
with the request. --save keeps the results.
"""

import asyncio
import io
import json
import struct
from pathlib import Path

import aiohttp
import av
import numpy
from harness import SITE, open_tab, run, show
from PIL import Image

NODE = f"{SITE}/workflow-endpoints"
FIRST = "image_z_image_turbo"
SAMPLING = {"seed", "steps", "cfg"}


# What a result must be. Each returns a description, or raises Wrong.


class Wrong(Exception):
    """A result that doesn't match the request."""


def is_blue_vase(content, reference):
    image = Image.open(io.BytesIO(content)).convert("RGB")
    expect(image.size == (768, 768), f"is {image.size}, not 768 x 768")
    expect(main_colour(image) == "blue", f"is {main_colour(image)}, not blue")
    height, width = extent(image)
    expect(height > width, "is not taller than it is wide")
    return f"{image.width} x {image.height}, blue"


def is_same_vase_in_red(content, reference):
    image = Image.open(io.BytesIO(content)).convert("RGB")
    expect(image.width == image.height, f"is {image.size}, but the reference is square")
    expect(main_colour(image) == "red", f"is {main_colour(image)}, not red")
    return f"{image.width} x {image.height}, red, shape {same_shape(image, reference):.0%} the same"


def is_video_of_vase(content, reference):
    with av.open(io.BytesIO(content)) as file:
        seconds = file.duration / av.time_base
        frames = [frame.to_image() for frame in file.decode(video=0)]
    expect(abs(seconds - 2) < 0.5, f"lasts {seconds:.2f} seconds, not 2")
    expect(main_colour(frames[0]) == "blue", "does not start with the blue vase")
    shape = same_shape(frames[0], reference)
    change = numpy.abs(pixels(frames[0]) - pixels(frames[-1])).mean()
    expect(change > 0.5, "does not move")
    size = f"{frames[0].width} x {frames[0].height}"
    return f"{size}, {len(frames)} frames, {seconds:.2f} s, first frame {shape:.0%} the same"


def is_music(content, reference):
    with av.open(io.BytesIO(content)) as file:
        rate = file.streams.audio[0].rate
        sound = numpy.concatenate([to_floats(frame) for frame in file.decode(audio=0)], axis=1)
    seconds = sound.shape[1] / rate
    expect(abs(seconds - 20) < 1, f"lasts {seconds:.2f} seconds, not 20")
    loudness = float(numpy.sqrt((sound**2).mean()))
    expect(loudness > 0.01, "is silent")
    return f"{seconds:.2f} s, loudness {loudness:.2f}"


def is_vase_model(content, reference):
    points = read_points(content)
    low, high = points.min(axis=0), points.max(axis=0)
    # The model also builds the shadow in the picture, as a thin floor under the vase.
    vase = points[points[:, 1] > low[1] + 0.03 * (high[1] - low[1])]
    width, height, _ = numpy.ptp(vase, axis=0)
    drawn_height, drawn_width = extent(reference)
    found, expected = height / width, drawn_height / drawn_width
    expect(abs(found / expected - 1) < 0.15, f"is {found:.2f} times as tall as wide, the picture {expected:.2f}")
    return f"{len(points)} points, {found:.2f} times as tall as wide (picture: {expected:.2f})"


# In the order they run. "parameters" is what the page should suggest.
TEMPLATES = {
    FIRST: {
        "task": "text-to-image",
        "parameters": {"prompt", "width", "height", *SAMPLING},
        "send": {
            "prompt": "Product photo of one tall slim glossy blue ceramic vase, centred, whole vase visible, plain white background",
            "width": 768,
            "height": 768,
        },
        "check": is_blue_vase,
    },
    "image_flux2_klein_image_edit_4b_base": {
        "task": "image-to-image",
        "parameters": {"prompt", "negative_prompt", "images", *SAMPLING},
        "send": {"prompt": "Change the colour of the vase to bright red. Keep its shape, its position and the white background."},
        "check": is_same_vase_in_red,
    },
    "video_minimax_h3_i2v": {
        "task": "image-to-video",
        "parameters": {"prompt", "duration", "seed", "images"},
        "send": {"prompt": "The vase from <Picture 1> stands still while the camera slowly moves closer.", "duration": 2},
        "check": is_video_of_vase,
    },
    "audio_ace_step_1_5_checkpoint": {
        "task": "text-to-audio",
        "parameters": {"prompt", "lyrics", "duration", *SAMPLING},
        "send": {"prompt": "calm solo piano, slow, warm", "lyrics": "[Instrumental]", "duration": 20},
        "check": is_music,
    },
    "3d_hunyuan3d-v2.1": {
        "task": "to-3d",
        "parameters": {"images", *SAMPLING},
        "send": {},
        "check": is_vase_model,
    },
}


async def check(session, work, installed, options):
    chosen = [name for name in TEMPLATES if not options.only or name in options.only or name == FIRST]
    gone = [name for name in chosen if name not in installed]
    results, wrong, reference = [], [], None
    for name in chosen:
        if name in gone:
            continue
        expected = TEMPLATES[name]
        print(f"\n{name}")
        try:
            page = await open_tab(session, work, f"{NODE}/")
            await page.wait_for("document.querySelector('.card')")
            before = await install(session, page, name)
            await expose(session, page, name, expected)
            values = {"seed": 1, **expected["send"]}
            if "images" in expected["parameters"]:
                expect(reference is not None, "has no reference, because the first template failed")
                values["images"] = [{"file_id": await upload(session, to_png(reference))}]
            job, content, filename = await generate(session, name, values)
            if options.save:
                options.save.mkdir(parents=True, exist_ok=True)
                (options.save / f"{name}{Path(filename).suffix}").write_bytes(content)
            described = expected["check"](content, reference)
            if name == FIRST:
                reference = Image.open(io.BytesIO(content)).convert("RGB")
            after = (await find_template(session, name))["fit"]
            expect(after["level"] == "works", f"has level {after['level']} after running")
            size = before["largest"]["bytes"] / 1e9
            results.append(f"{name}: {before['level']} ({size:.1f} GB), {job['run_seconds']:.0f} s. {described}")
            print(f"  {described}")
        except (Wrong, RuntimeError, TimeoutError, aiohttp.ClientError) as error:
            problem = str(error) if isinstance(error, Wrong) else repr(error)
            wrong.append(f"{name}: {problem}")
            print(f"  WRONG: {problem}")
    if results:
        machine = before["machine"]
        print(f"\n{machine['gpu']}, {machine['vram_bytes'] / 1e9:.1f} GB, {machine['ram_bytes'] / 1e9:.1f} GB of RAM")
    show("Level before, largest model, run time and result", results)
    show("No longer in the templates package. Replace it with a similar one", gone)
    show("Wrong", wrong)
    return 1 if wrong or gone else 0


async def install(session, page, name):
    """Downloads what is missing, through the page. Returns the GPU fit before the first run."""
    template = await find_template(session, name)
    if template["state"] != "ready":
        print("  downloading models")
        await click(page, name, "Download models")
        while (template := await find_template(session, name))["state"] != "ready":
            downloads = (await call(session, "GET", "admin/downloads"))["downloads"]
            failed = [f"{d['name']}: {d['error']}" for d in downloads if d["state"] == "failed"]
            expect(not failed, f"could not be downloaded. {' '.join(failed)}")
            await asyncio.sleep(2)
    return template["fit"]


async def expose(session, page, name, expected):
    """Accepts the mapping the page suggests, and compares it with the expected one."""
    await click(page, name, "Expose")
    await page.wait_for("!document.getElementById('confirm').disabled || document.querySelector('#expose-status.error')")
    await page.run("document.getElementById('confirm').click()")
    await page.wait_for("!document.getElementById('expose').open || document.querySelector('#expose-status.error')")
    problem = await page.run("document.querySelector('#expose-status.error')?.textContent")
    expect(not problem, f"could not be exposed. {problem}")
    described = await call(session, "GET", f"v1/templates/{name}")
    found = {p["name"] for p in described["parameters"] + described["extra"]}
    expect(described["task"] == expected["task"], f"was suggested as {described['task']}")
    expect(found == expected["parameters"], f"got other parameters than expected: {sorted(found ^ expected['parameters'])}")


async def click(page, name, text):
    button = (
        f"[...[...document.querySelectorAll('.card')].find((c) => c.querySelector('h2').title === {json.dumps(name)})"
        f"?.querySelectorAll('button') ?? []].find((b) => b.textContent === {json.dumps(text)})"
    )
    await page.wait_for(button)
    await page.run(f"{button}.click()")


async def generate(session, name, values):
    """The finished job, and the content and name of its only result."""
    job = await call(session, "POST", f"v1/templates/{name}/jobs?wait=300", json=values)
    while job["status"] in ("queued", "running"):
        job = await call(session, "GET", f"v1/jobs/{job['id']}?wait=300")
    expect(job["status"] == "succeeded", f"ended as {job['status']}: {(job['error'] or {}).get('message')}")
    expect(len(job["outputs"]) == 1, f"gave {len(job['outputs'])} results")
    [output] = job["outputs"]
    async with session.get(SITE + output["url"]) as response:
        response.raise_for_status()
        return job, await response.read(), output["filename"]


async def upload(session, content):
    form = aiohttp.FormData()
    form.add_field("file", content, filename="reference.png")
    return (await call(session, "POST", "v1/files", data=form))["id"]


async def find_template(session, name):
    return next(t for t in (await call(session, "GET", "admin/templates"))["templates"] if t["name"] == name)


async def call(session, method, path, **options):
    async with session.request(method, f"{NODE}/{path}", **options) as response:
        answer = await response.json()
        expect(response.ok, f"{method} {path} answered {response.status}: {answer.get('message')}")
        return answer


def expect(condition, problem):
    if not condition:
        raise Wrong(problem)


def pixels(image):
    return numpy.asarray(image.convert("RGB").resize((256, 256)), dtype=float)


def silhouette(image):
    """Where the coloured object is, in front of a background without colour."""
    coloured = is_coloured(image)
    # Reflections have no colour either, so everything between the outer edges of a row counts.
    from_left = numpy.logical_or.accumulate(coloured, axis=1)
    from_right = numpy.logical_or.accumulate(coloured[:, ::-1], axis=1)[:, ::-1]
    return from_left & from_right


def is_coloured(image):
    values = pixels(image)
    return values.max(axis=2) - values.min(axis=2) > 30


def main_colour(image):
    found = is_coloured(image)
    expect(found.mean() > 0.01, "shows nothing coloured")
    return ("red", "green", "blue")[int(pixels(image)[found].mean(axis=0).argmax())]


def extent(image):
    """The height and width of the object, in the same unit for a square picture."""
    rows, columns = numpy.nonzero(silhouette(image))
    return tuple(float(numpy.percentile(v, 99.5) - numpy.percentile(v, 0.5)) for v in (rows, columns))


def same_shape(image, reference):
    """How much of the two objects overlaps."""
    one, other = silhouette(image), silhouette(reference)
    share = (one & other).sum() / (one | other).sum()
    expect(share > 0.6, f"does not follow the reference: only {share:.0%} of the shape is the same")
    return share


def read_points(glb):
    """The corners of the first mesh in a GLB file, as x, y (up) and z."""
    magic, _, length, json_length = struct.unpack("<4sIII", glb[:16])
    expect(magic == b"glTF" and length == len(glb), "is not a complete GLB file")
    scene = json.loads(glb[20 : 20 + json_length])
    accessor = scene["accessors"][scene["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    view = scene["bufferViews"][accessor["bufferView"]]
    start = 28 + json_length + view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    return numpy.frombuffer(glb, "<f4", accessor["count"] * 3, start).reshape(-1, 3)


def to_png(image):
    file = io.BytesIO()
    image.save(file, "PNG")
    return file.getvalue()


def to_floats(frame):
    samples = frame.to_ndarray()
    if samples.dtype.kind == "i":
        samples = samples / numpy.iinfo(samples.dtype).max
    if not frame.format.is_planar:
        samples = samples.reshape(-1, len(frame.layout.channels)).T
    return samples


def add_options(parser):
    parser.add_argument("--save", type=Path, metavar="FOLDER", help="keep the results here")
    parser.add_argument("--only", nargs="+", choices=TEMPLATES, metavar="NAME", help="skip the others, except the first")


if __name__ == "__main__":
    run(check, __doc__, add_options)
