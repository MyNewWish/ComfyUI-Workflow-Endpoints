# ComfyUI-Workflow-Endpoints

Install ComfyUI's official templates, then call them from any app or AI agent.

> **Status: early development.** You can browse templates, download their models, expose them, keep them up to date, test them and call them. See the [design](docs/design.md).

A ComfyUI custom node that will:

- check whether an official template fits your GPU, and download its `.safetensors` models
- expose templates, and your own API-format workflows, as a REST API and an HTTP MCP server
- generate instructions that Codex, Claude and similar tools can follow to write the API calls
- provide one page to manage, test and review generations

It runs inside ComfyUI and adds no Python dependencies.

## Install

You need ComfyUI 0.47 or later. In ComfyUI's `custom_nodes` folder, run:

```
git clone https://github.com/MyNewWish/ComfyUI-Workflow-Endpoints.git
```

Restart ComfyUI and click **Endpoints** in its top bar. The page is also at `/workflow-endpoints/` on ComfyUI's address.

## Expose your first template

1. Under **Templates**, find one. *Z-Image-Turbo: Text to Image* is a good start on a 16 GB card.
2. Click **Download models** if some are missing, and wait until the card says **Ready**. Files go straight into ComfyUI's model folders, and are not also kept in the Hugging Face cache.
3. Click **Expose**. The page suggests what callers can set and which result they get. Check it, then confirm.
4. Click **Test** to try it on the page, or [call it](#call-an-endpoint) from your own program.

Filter the list by category, source or status, such as only the templates that are ready.

### Predefined templates

Templates whose names start with `predefined_` ship with this node, for workflows that the listed library templates don't cover. Choose **Predefined** under **Source** to see them. Their mapping is already checked, so exposing one only needs your confirmation. Each card shows its licence and credits, which are also in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Will it run on your GPU?

Each template shows a level, based on its largest model file:

| Level | Largest model |
|---|---|
| Fits | up to 85% of your GPU's memory |
| Slow | up to your GPU's memory plus 60% of RAM |
| Blocked | larger than that. **Use anyway** allows it for that template |
| Works here | this version of the template has already run on your computer |

It's an estimate: resolution and video length also use memory. Sizes of models you don't have yet come from Hugging Face. Known exceptions are listed in [`gpu_rules.json`](workflow_endpoints/gpu_rules.json).

## Models that need a Hugging Face account

Accept the model's licence on Hugging Face, and create an access token there with the same account. Set it as `HF_TOKEN` in the environment ComfyUI starts from, or paste it at the top of the page. A pasted token is used instead of `HF_TOKEN` until you remove it or restart ComfyUI. Tokens are sent only to Hugging Face and are never saved to disk. The page shows whether yours works.

## Call an endpoint

Send the parameters of an exposed template. Any you leave out use the template's own values, except `seed`, which is random.

```
curl -X POST "http://127.0.0.1:8188/workflow-endpoints/v1/templates/image_z_image_turbo/jobs?wait=60" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "a red bicycle in the rain"}'
```

The answer is a job. If its `status` is still `queued` or `running` after `wait` seconds (300 at most), ask again at `/workflow-endpoints/v1/jobs/{id}`. When it is `succeeded`, each item in `outputs` has a `url` to download. To stop a job, `POST` to `/workflow-endpoints/v1/jobs/{id}/cancel`.

`GET /workflow-endpoints/v1/templates` lists what is exposed, with each parameter's type, default and limits. A parameter with a `step`, such as a width, only takes multiples of it. Parameters listed under `extra` belong to that template only, and are sent inside an `extra` object.

The [OpenAPI](https://www.openapis.org/) spec at `/workflow-endpoints/v1/openapi.json` describes all of this for the endpoints you have now, so tools can generate a client from it.

### Run a task instead of a template

Under **Exposed**, **Make default** chooses which endpoint runs a task. Callers can then name the task, and you can change the template behind it later:

```
curl -X POST "http://127.0.0.1:8188/workflow-endpoints/v1/tasks/text-to-image/jobs?wait=60" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "a red bicycle in the rain"}'
```

`template` in the answer says which endpoint ran.

### Send files

Templates that work on images, video, audio or 3D models list what they take in `parameters`, such as `images`. Upload a file first, then send its ID:

```
curl -F "file=@chair.png" http://127.0.0.1:8188/workflow-endpoints/v1/files

curl -X POST "http://127.0.0.1:8188/workflow-endpoints/v1/templates/image_qwen_image_edit_2511/jobs?wait=60" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "make it blue", "images": [{"file_id": "f_..."}]}'
```

A file can also be `{"data": "<base64>"}`, or a result of an earlier job: `{"job_id": "...", "output": 0}`. `images`, `videos` and `audios` take a list; `mask` and `model_3d` take one file. Web addresses aren't supported.

If you leave out an optional file, the template runs without it. Its sample file is never used.

Files are kept in `workflow_endpoints` in ComfyUI's input folder, and can be up to ComfyUI's `--max-upload-size` (100 MB by default). Nothing removes them automatically.

### Change, test, update or remove an endpoint

Under **Exposed**, **Edit** changes what callers can set and which results they get. **Test** runs an endpoint from the page.

An endpoint keeps running the version you exposed. When a ComfyUI update changes the template, **Update** converts the new version, carries your settings over, and lists what to check before you confirm.

**Remove** stops an endpoint. Its models and past jobs are kept.

## Protect it with an API key

Without a key, anyone who can reach ComfyUI can use the API and the page. **Set API key** at the top of the page changes that. Callers then send the key with each request:

```
curl -H "Authorization: Bearer YOUR_KEY" http://127.0.0.1:8188/workflow-endpoints/v1/templates
```

An `X-API-Key` header works too. The key doesn't protect ComfyUI's own routes, such as `/prompt`. If you lose the key, stop ComfyUI and delete the `api_key` row from the `settings` table in `__workflow_endpoints/workflow_endpoints.db`, in ComfyUI's user folder.

## Run the tests

From this folder, using the Python environment ComfyUI runs in:

```
python -m unittest
```

The tests don't need ComfyUI running, a GPU, models or any extra package.

Two slower checks use a real ComfyUI and Chrome. They run on a separate port with temporary folders, and install no packages. The first converts every installed template, and generates nothing:

```
python real_checks/check_conversion.py PATH_TO_COMFYUI
```

The second takes five templates from download to a result: an image, an edit, a video, music and a 3D model. It needs a GPU, takes a few minutes, and downloads the models you don't have, up to about 85 GB, into that ComfyUI. With `--predefined` it checks the templates that ship with this node instead. Those need up to about 190 GB, and some need `HF_TOKEN`. Add `--save FOLDER` to keep the results:

```
python real_checks/check_templates.py PATH_TO_COMFYUI
```

## Licence

[MIT](LICENSE)
