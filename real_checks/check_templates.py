"""Take six templates from install to a result, in a real ComfyUI and browser.

Not part of the normal tests. Run it with ComfyUI's Python, from any folder:

    python real_checks/check_templates.py PATH_TO_COMFYUI [--chrome PATH] [--save FOLDER] [--only NAME ...]

It starts its own ComfyUI on port 8199, without other custom nodes and with
temporary user, input, output and temp folders. No package is installed.
Missing models ARE downloaded, up to about 105 GB in all, into the model folders
of the ComfyUI you name, and stay there.

Each template is downloaded and exposed through the page with the mapping it
suggests, then run through the REST API. The first one draws a tall blue vase,
which the others use as their reference. Each result is opened and compared
with the request. --save keeps the results.
"""

import asyncio
import io
import json
from pathlib import Path

import aiohttp
from harness import NODE, SITE, open_tab, run, show
from judging import (
    Wrong,
    describe_blue_vase,
    describe_music,
    describe_red_vase,
    describe_vase_model,
    describe_video,
    expect,
    open_picture,
)

FIRST = "image_z_image_turbo"

# In the order they run. "mapping" is what the page should suggest: the node inputs that each
# parameter sets, checked by hand. If a template changes, check its new mapping and update this.
TEMPLATES = {
    FIRST: {
        "task": "text-to-image",
        "mapping": {
            "prompt": ["57:27.text"],
            "width": ["57:13.width"],
            "height": ["57:13.height"],
            "seed": ["57:3.seed"],
            "steps": ["57:3.steps"],
            "cfg": ["57:3.cfg"],
        },
        "send": {
            "prompt": "Product photo of one tall slim glossy blue ceramic vase, centred, whole vase visible, plain white background",
            "width": 768,
            "height": 768,
        },
        "describe": describe_blue_vase,
    },
    "image_flux2_klein_image_edit_4b_base": {
        "task": "image-to-image",
        "mapping": {
            "prompt": ["75:74.text"],
            "negative_prompt": ["75:67.text"],
            "seed": ["75:73.noise_seed"],
            "steps": ["75:62.steps"],
            "cfg": ["75:63.cfg"],
            "images": ["76.image"],
        },
        "send": {"prompt": "Change the colour of the vase to bright red. Keep its shape, its position and the white background."},
        "describe": describe_red_vase,
    },
    "video_minimax_h3_i2v": {
        "task": "image-to-video",
        "mapping": {
            "prompt": ["105:104.prompt"],
            "duration": ["105:111.value"],
            "seed": ["105:15.noise_seed"],
            "images": ["114.image"],
        },
        "send": {"prompt": "The vase from <Picture 1> stands still while the camera slowly moves closer.", "duration": 2},
        "describe": describe_video,
    },
    "predefined_wan2_2_5b_i2v": {
        "task": "image-to-video",
        "mapping": {
            "prompt": ["6.text"],
            "negative_prompt": ["7.text"],
            "width": ["8.width"],
            "height": ["8.height"],
            "duration": ["8.length"],
            "seed": ["9.seed"],
            "steps": ["9.steps"],
            "images": ["5.image"],
        },
        "send": {"prompt": "The blue vase stands still while the camera slowly moves closer.", "duration": 2, "width": 704, "height": 704},
        "describe": describe_video,
    },
    "audio_ace_step_1_5_checkpoint": {
        "task": "text-to-audio",
        "mapping": {
            "prompt": ["94.tags"],
            "lyrics": ["94.lyrics"],
            "duration": ["94.duration", "98.seconds"],
            "seed": ["3.seed", "94.seed"],
            "steps": ["3.steps"],
            "cfg": ["3.cfg"],
        },
        "send": {"prompt": "calm solo piano, slow, warm", "lyrics": "[Instrumental]", "duration": 20},
        "describe": describe_music,
    },
    "3d_hunyuan3d-v2.1": {
        "task": "to-3d",
        "mapping": {
            "seed": ["19:7.seed"],
            "steps": ["19:7.steps"],
            "cfg": ["19:7.cfg"],
            "images": ["2.image"],
        },
        "send": {},
        "describe": describe_vase_model,
    },
}


async def check(session, work, installed, options):
    chosen = [name for name in TEMPLATES if not options.only or name in options.only or name == FIRST]
    gone = [name for name in chosen if name not in installed]
    results, wrong, reference = [], [], None
    for name in chosen:
        if name in gone:
            continue
        print(f"\n{name}")
        try:
            description, content = await check_one(session, work, name, reference, options.save)
        except Exception as error:  # the other templates are still worth checking
            problem = str(error) if isinstance(error, Wrong) else repr(error)
            wrong.append(f"{name}: {problem}")
            print(f"  WRONG: {problem}")
            continue
        if name == FIRST:
            reference = open_picture(content)
        results.append(f"{name}: {description}")
        print(f"  {description}")
    show("Correct", results)
    show("No longer in the templates package. Replace it with a similar one", gone)
    show("Wrong", wrong)
    return 1 if wrong or gone else 0


async def check_one(session, work, name, reference, folder):
    """Installs, exposes and runs a template. Returns a description and the result."""
    expected = TEMPLATES[name]
    page = await open_tab(session, work, f"{NODE}/")
    await page.wait_for("document.querySelector('.card')")
    fit = await install(session, page, name)
    await expose(session, page, name, expected)
    values = {"seed": 1, **expected["send"]}
    if "images" in expected["mapping"]:
        expect(reference is not None, "has no reference, because the first template failed")
        values["images"] = [{"file_id": await upload(session, to_png(reference))}]
    job, content, filename = await generate(session, name, values)
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}{Path(filename).suffix}").write_bytes(content)
    description = expected["describe"](content, reference)
    level = (await find_template(session, name))["fit"]["level"]
    expect(level == "works", f"has level {level} after running")
    size = f"{fit['largest']['bytes'] / 1e9:.1f} GB"
    return f"GPU level {fit['level']} ({size}), ran {job['run_seconds']:.0f} s. {description}", content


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
    mapping = (await call(session, "GET", f"admin/endpoints/{name}"))["mapping"]
    found = {p["name"]: [f"{t['node']}.{t['input']}" for t in p["targets"]] for p in mapping["parameters"]}
    expect(mapping["task"] == expected["task"], f"was suggested as {mapping['task']}")
    expect(found == expected["mapping"], f"has another mapping than expected: {found}")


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


def to_png(image):
    file = io.BytesIO()
    image.save(file, "PNG")
    return file.getvalue()


def add_options(parser):
    parser.add_argument("--save", type=Path, metavar="FOLDER", help="keep the results here")
    parser.add_argument("--only", nargs="+", choices=TEMPLATES, metavar="NAME", help="skip the others, except the first")


if __name__ == "__main__":
    run(check, __doc__, add_options)
