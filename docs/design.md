# Workflow Endpoints: design

Status: agreed in outline on 2026-12-29. Stage 0, the conversion prototype, passed the same day. Issue #2 (browse templates) was the first production code.

## 1. Goal

Give ComfyUI users a simple way to install and manage official templates, and to call them, or their own workflows, through a REST API and MCP.

### Not in v1

- Paid API-node templates, and official templates that need custom nodes
- Installing custom nodes
- OpenAI-style endpoints (`/workflow-endpoints/v1/images/generations`); the prefix leaves room for them
- MCP over stdio
- Fetching reference files from remote URLs
- Downloads from anywhere other than Hugging Face

## 2. Constraints

- **Runs inside ComfyUI.** It uses ComfyUI's process, port, queue and model folders. If ComfyUI is down, the API and MCP are down.
- **No new Python dependencies.** Only the standard library and packages ComfyUI already requires, such as `aiohttp` and `pydantic`.
- **ComfyUI 0.47 or later.**
- **Independent of `comfy-gateway`.** Proven logic may be ported, but there is no runtime link.

### Names

| Where | Value |
|---|---|
| Repo | `ComfyUI-Workflow-Endpoints` |
| Registry ID | `workflow-endpoints` |
| Display name | Workflow Endpoints |
| URL prefix | `/workflow-endpoints` (fixed in code, not derived from the folder name) |

## 3. Terms

- **Template**: a workflow that can be exposed. It has one of three sources:
  - **Library**: an official workflow from the installed `comfyui-workflow-templates` package. Keeps its own name.
  - **Predefined**: ships with this node, ported from known projects, with a checked mapping. Named `predefined_...`. Uses only built-in nodes.
  - **Custom**: an API-format workflow uploaded by the user, also called a custom workflow. Named `custom_...`.
- **Endpoint**: a template that has been exposed. It holds a frozen API-format graph and a mapping.
- **Mapping**: which node inputs each public parameter writes to, and which nodes produce the results.
- **Task**: what an endpoint does, such as `text-to-image`.
- **Job**: one run of an endpoint.

## 4. Facts the design rests on

Checked on 2026-12-29 against ComfyUI 0.47.0 with templates package 0.11.126, except where noted.

- The live template index lists 903 templates. About 239 are marked as open source, local and need no custom nodes.
- 224 such templates are in the installed package. 219 of them declare models, and every declared model is a `.safetensors` file on Hugging Face. Only 3 templates include a hash.
- Another 51 local templates in the package, mostly older ones, don't say whether they are open source. All of them use only built-in nodes and `.safetensors` files on Hugging Face, so they are listed too: 275 in all. Checked on 2026-12-30: all 275 convert. The counts below are for the 224.
- Templates are stored as editor graphs, and 180 of the 224 use subgraphs. ComfyUI's `/prompt` needs API format. No converter was found in the ComfyUI server; the frontend does this conversion.
- The live index gives input and output node IDs for many templates, but 96 of the 239 list no outputs.
- 33 of the 224 have several media output nodes, and 59 have no standard text-encoder node. Detection therefore needs user confirmation.
- ComfyUI's job history is in memory and is lost on restart.
- ComfyUI also serves each custom-node route under `/api`, so our routes will exist there too.

| Output | Templates | Typical inputs |
|---|---|---|
| Image | 139 | 58 need no media; most others take 1-2 images |
| Video | 54 | none, 1-6 images, video, or audio and image |
| Audio | 12 | 11 need no media, 1 takes audio |
| 3D | 10 | image, video or 3D |
| Text | 5 | image, audio, video or none |
| Mixed or unclear | 4 | video or image |

## 5. Main flows

### Official template

1. **Browse.** List eligible templates with category, download size, GPU level and install state.
2. **Install.** Download missing models, or let the user place the files themselves. The next step opens once every required model is found.
3. **Expose.** The browser converts the template to API format, and the user confirms the pre-filled mapping.
4. **Test.** Recommended, not required.
5. **Use** through REST or MCP.

### Custom workflow

1. **Upload** an API-format JSON file. An editor-format file is rejected with instructions for exporting the API format.
2. **Check** nodes and models.
3. **Confirm** the mapping, then test and use it as above.

## 6. Models

### Downloads

- Sources are the URLs embedded in the template, limited to Hugging Face and `.safetensors`.
- A template that needs any other file type can't be installed by us. The reason is shown. If the user supplies the files, they can continue.
- Files download to a temporary name and are moved into place only after checks pass: size, safetensors header, and SHA-256 when Hugging Face provides one.
- Free disk space is checked first. Interrupted downloads resume, unless the user cancels or the remote file has changed. One download runs at a time by default.
- A file shared by several templates is downloaded once.
- A model with the same name in a subfolder counts as installed. The page shows where it was found, and Expose uses that path.
- The target folder must resolve inside a model folder ComfyUI knows about.
- `HF_TOKEN` is read from the environment. A token pasted on the page overrides it, and is kept only in ComfyUI's memory until it is removed or ComfyUI restarts. No token is stored, logged or sent back to the page, and tokens go only to Hugging Face, not to hosts it redirects to. The page shows where the token comes from, whether Hugging Face accepts it, and its account.
- Cards of gated models link to the licence page while the account has no access.

### GPU fit

The check compares the largest single model file with the machine, because ComfyUI loads models in turn and can offload to system RAM. File size already reflects precision (bf16, fp8, int8).

| Level | Starting rule | Effect |
|---|---|---|
| Fits | up to 85% of VRAM | allowed |
| Slow | up to VRAM + 60% of system RAM | allowed with a warning |
| Blocked | above that, or a known rule says no | download and Expose blocked; the user can override |

On a 16 GB card with 64 GB of RAM, that is about 13.6 GB and 54 GB.

- These numbers are estimates to tune with real runs. They ignore resolution and video length, which also use VRAM.
- Known rules live in one JSON file, for exceptions such as a GPU that lacks support for a format. They come before the estimate. The file starts empty.
- Sizes come from the installed file, or from Hugging Face, which is asked again only while a size is unknown. If a size is unknown, the template is allowed with a warning.
- Without a GPU, templates are slow, or blocked above 60% of RAM. On Apple computers the GPU shares all RAM.
- The download size shown is the sum of the real file sizes when all are known. The size in the template index can be wrong.
- A successful test run of the same template version replaces the estimate with "works here" and the measured time.

## 7. Exposing

### Conversion

Our page loads ComfyUI in a hidden frame, loads the template into that frame's editor, and calls ComfyUI's own `app.graphToPrompt()`. The converted graph is saved on the server, so the browser isn't needed afterwards.

A prototype confirmed this on 2026-12-29: all 224 eligible templates converted, and three generated real output. Details are in `prototype/README.md` on the `prototype/browser-conversion` branch. Rules it established:

- Convert through the frame's editor, never a detached graph, which silently drops subgraph contents.
- Block storage writes inside the frame, so templates don't appear as drafts in the user's ComfyUI tabs.
- Treat a graph as valid only if ComfyUI reports it valid **and** `node_errors` is empty. The one exception is a missing sample input file, which callers replace with their own.
- Expect an occasional broken template. `video_ltx2_i2v_lora` has a missing link in the installed package; show the error and block Expose.

If a future frontend breaks this, the fallback is a server-side converter. An existing community node, `comfyui-workflow-to-api-converter-endpoint`, is a candidate to review.

### Mapping

The mapping is pre-filled from the template index, node types, titles and links. For each parameter the user sees candidate nodes with title, ID and current value. They can:

- choose the node and the output nodes
- rename or hide parameters
- set defaults, limits and steps
- add notes for AI tools

Validation confirms that every mapped node and input exists and that value types match.

### Optional references

When a caller leaves out an optional reference, its loader node is removed, along with links into optional inputs. A node that loses a required input is removed too, and so on. If that would remove a result, a node that another parameter sets, or the only use of another file, the reference must be required. The template's sample file is never used silently: a loader that callers can't reach is removed in the same way, or the mapping is refused.

A list such as `images` has one loader for each file, in order. Its minimum says how many are needed, so only the last ones can be left out. The mapping suggests at least one image, video, audio file or 3D model, even where the graph would run without. The user can lower that.

### Updates

An exposed graph is frozen. When the installed template changes, the UI shows "Update available". On re-expose, mappings carry over where nodes still match, and the rest are flagged for review.

- A node matches if its ID and type are the same. A parameter whose node is gone gets the suggested node, or is left out.
- A default or step the user never changed follows the template. One they did change stays. An endpoint from before there were steps gets them on its next update, unless its own default would break them.
- The version is a hash of the template's content, so a new package alone is not an update.
- If the template no longer exists, the endpoint keeps working and says so.
- Removing an endpoint keeps its models and jobs. It stops being the default of its task.

## 8. Custom workflows and predefined templates

### Custom workflows

- The default name is `custom_<file name>`, limited to lowercase letters, digits, `_` and `-`.
- If the name is taken, `_v2`, `_v3` and so on is added. Each is a separate endpoint. Uploading an identical file is reported instead of duplicated.
- "Replace workflow" changes an endpoint in place.
- The user can rename the part after `custom_`. The prefix always stays, so names can't clash with official templates. The old name stops working, after a warning.
- Each endpoint has a permanent internal ID, so history survives renames.
- Missing nodes or models are listed and block Expose. Users can paste a Hugging Face `.safetensors` link to download a missing model.
- Custom nodes that are already installed are allowed.
- Non-safetensors models the user already has are allowed with a warning, because such files can run code when loaded.

### Predefined templates

- Stored in this repo as data, one JSON file each in `workflow_endpoints/predefined_templates`: title, description, category, source project, licence, credits, model list, mapping (with the task) and graph. Adding a file needs no code change. `workflow_endpoints/predefined.py` describes the format.
- The server supplies the graph and the checked mapping, so they need no browser conversion, and a graph sent by a caller is refused. Otherwise they behave like library templates.
- Only built-in nodes and Hugging Face `.safetensors` models are allowed. A file that names any other model, a model missing from its list, a subfolder instead of a model folder, or a local path is left out, and the tests fail. `real_checks/check_conversion.py` checks the nodes and model folders with a real ComfyUI. A node that ComfyUI doesn't have itself, or that a custom node provides, counts as missing. The card names it, and the template can't be exposed.
- The version covers the graph and the mapping, so a new description is not an update. On update, the shipped mapping takes the place of suggestions, and parameters, defaults, limits or steps that differ from the user's are listed for review.
- Library templates whose names start with `predefined_` or `custom_` are left out.
- Credits and licence texts are in `THIRD_PARTY_NOTICES.md`. A test checks that every template is there.
- They are ported from the neighbouring projects in issue #15. A workflow that a library template already covers is skipped.
- This project is MIT licensed. `comfy-gateway` has the same owner, so its code and workflows can be reused. Anything from the other projects keeps its own licence and credits, in a third-party notices file.

## 9. Shared interface

**Tasks:** `text-to-image`, `image-to-image`, `text-to-video`, `image-to-video`, `video-to-video`, `text-to-audio`, `audio-to-audio`, `to-3d`, `to-text`. Music, speech and sound effects are tags. The user can correct the detected task.

| Group | Parameters |
|---|---|
| Text | `prompt`, `negative_prompt`, `lyrics` |
| Size and time | `width`, `height`, `duration` (seconds), `fps` |
| Sampling | `seed`, `steps`, `cfg` |
| References | `images[]`, `videos[]`, `audios[]`, `mask`, `model_3d` |
| Anything else | `extra` object, defined per endpoint |

- An endpoint accepts only the parameters it supports. Unknown parameters return an error rather than being ignored.
- `duration` is converted to the frame count the model accepts.
- A whole number can have a step, and then takes only multiples of it. Steps count from 0, not from the lowest value, so "a multiple of 16" says it all and OpenAPI has a word for it. A value off the step is refused before the job starts, and the error names the nearest allowed ones.
- A suggested width or height takes the step of every node input it reaches, directly or through a number node. It gets none if the template's own value breaks it, or if another node between them hides it. That is so for `predefined_ltx2_5_transition` and other LTX templates, which resize pictures to the size and round it down themselves. Their own height of 720 is not a multiple of 32 either. The user can change or clear it.
- A renamed parameter keeps its shared meaning, so a renamed `seed` is still random when left out.
- A hidden parameter always uses its default. Callers can't set it and don't see it.
- If `seed` is left out, a random one is used and recorded.

## 10. REST API

All paths start with `/workflow-endpoints`.

| Method and path | Purpose |
|---|---|
| `GET /v1/openapi.json` | OpenAPI spec, generated from the current endpoints |
| `GET /v1/templates` | List exposed endpoints, both official and custom |
| `GET /v1/templates/{id}` | Parameters, limits, defaults and results |
| `GET /v1/templates/{id}/guide.md` | AI guide |
| `POST /v1/templates/{id}/jobs` | Run an endpoint |
| `POST /v1/tasks/{task}/jobs` | Run the default endpoint for a task |
| `POST /v1/files` | Upload a reference file |
| `GET /v1/jobs`, `GET /v1/jobs/{id}` | History; status and results |
| `POST /v1/jobs/{id}/cancel` | Cancel |
| `POST /v1/jobs/{id}/regenerate` | Run again, with optional changes |
| `GET /v1/jobs/{id}/outputs/{n}` | Download a result |

In these paths `{id}` for a template is its public name.

- Submitting returns a job ID immediately. `?wait=60` waits up to that many seconds, then returns the current state.
- Job status is `queued`, `running`, `succeeded`, `failed` or `cancelled`.
- A reference is an uploaded file ID, base64 data, or an output of an earlier job.
- Errors share one shape: `code`, `message` and, where relevant, `param`.

Example request, for an endpoint that supports these parameters:

```json
{
  "prompt": "a red bicycle in the rain",
  "width": 1024,
  "height": 1024,
  "images": [{ "file_id": "f_123" }],
  "extra": {}
}
```

The management page uses separate routes under `/workflow-endpoints/admin/`, which are not part of the public API.

## 11. MCP

- Streamable HTTP at `/workflow-endpoints/mcp`, written on `aiohttp` because ComfyUI ships no MCP library.
- Five tools: `list_templates`, `describe_template`, `run_template`, `get_job`, `cancel_job`. The agent's context stays small however many endpoints exist.
- `describe_template` returns the same content as the AI guide.
- Results contain a file URL, plus an inline preview for images.

## 12. AI guides

Guides are generated from the mapping, so they stay current.

- `/workflow-endpoints/llms.txt`: auth, job flow, file uploads and the list of endpoints.
- `guide.md` for each endpoint: required and optional parameters, limits, defaults, the user's notes, and curl, Python and JavaScript examples.
- **Copy for AI** copies a guide with the correct base URL and a placeholder in place of the API key.

## 13. UI, storage and security

### UI

One page at `/workflow-endpoints/`, opened from a ComfyUI menu button. Plain JavaScript with no build step.

| Tab | Purpose |
|---|---|
| Templates | Browse, GPU level, download, expose; upload a custom workflow |
| Exposed | Edit mapping, rename, set task default, Copy for AI, remove |
| Test | A form generated from the mapping, with results |
| History | Past jobs, inputs, results, regenerate |

### Storage

- Data lives in ComfyUI's user directory, not in the custom node folder, so reinstalling keeps it.
- SQLite, through Python's `sqlite3`, holds endpoints, history and settings.
- History covers jobs made through our API, MCP and Test tab: parameters, seed, status, timing and output paths.

### Deleting

- Endpoints, history entries and model files are deleted separately.
- Deleting a model shows its size and the exposed endpoints that need it, and asks for confirmation.
- Deleting a history entry keeps the output file unless the user chooses otherwise.

### Security

- Network access follows ComfyUI's `--listen` setting.
- An optional API key protects our API, MCP and admin routes, including their `/api` copies. It does **not** protect ComfyUI's own routes, such as `/prompt`, and the UI says so.
- Only a salted hash of the key is stored. Callers send the key in an `Authorization: Bearer` or `X-API-Key` header. The page exchanges it for a cookie, because images and videos can't send headers. Changing the key ends every other session.
- Every route needs the key unless it is listed as open: the page, its scripts and styles, and the sign-in route.
- An uploaded file's type and extension come from its content, never from the name or type the caller gives. ComfyUI's own `--max-upload-size` is the limit.
- Uploaded files are checked for type and size, and stored under generated names.

## 14. Build order

| Stage | Contents | Done when |
|---|---|---|
| 0. Prototype (done) | Browser conversion | Converted graphs run in ComfyUI for templates with and without subgraphs |
| 1. Core | Template list, GPU check, downloads, Expose, REST API, Test tab | Five templates work end to end: text-to-image, image edit, image-to-video, music and 3D |
| 2. AI access | MCP, AI guides, History with regenerate | Claude and Codex can each complete a job using only the guide or MCP |
| 3. Breadth | Custom workflows, predefined templates, remaining official templates | An uploaded workflow with an installed custom node works end to end |

Job records are stored from stage 1; the History tab arrives in stage 2.

### Measured end to end

`real_checks/check_templates.py` on 2026-12-29, with an RTX 4080 SUPER (16 GB) and 64 GB of RAM. Every suggested mapping was right: each parameter was compared by hand with the node inputs it sets. Times include loading the models and vary between runs. The video took up to 95 s.

| Template | Level | Largest model | Run time | Request |
|---|---|---|---|---|
| `image_z_image_turbo` | fits | 12.3 GB | 10 s | 768 x 768 |
| `image_flux2_klein_image_edit_4b_base` | fits | 8.0 GB | 33 s | 1 image |
| `video_minimax_h3_i2v` | slow | 21.0 GB | 59 s | 2 seconds, 1 image |
| `audio_ace_step_1_5_checkpoint` | fits | 10.0 GB | 8 s | 20 seconds |
| `3d_hunyuan3d-v2.1` | fits | 7.4 GB | 45 s | 1 image |

- The levels match what happened, so the thresholds stay as they are. Nothing above the slow limit was tried.
- The video template rounds to a length its model accepts: 2 seconds became 2.33.
- The 3D template also builds a shadow or background in the picture, as a floor.

The predefined templates, with `--predefined` on 2026-12-30 and the same hardware. Each result was also looked at:

| Template | Level | Largest model | Run time | Request |
|---|---|---|---|---|
| `predefined_flux2_klein_4b_t2i` | fits | 8.0 GB | 7 s | 768 x 768 |
| `predefined_flux2_klein_9b_t2i` | fits | 9.4 GB | 8 s | 768 x 768 |
| `predefined_flux2_klein_9b_edit` | fits | 9.4 GB | 15 s | 2 images |
| `predefined_flux3_klein_edit` | fits | 5.8 GB | 15 s | 2 images |
| `predefined_wan2_2_5b_i2v` | fits | 10.0 GB | 42 s | 2 seconds at 704 x 704, 1 image |
| `predefined_wan2_1_14b_i2v` | slow | 16.4 GB | 43 s | 2 seconds at 624 x 624, 1 image |
| `predefined_wan2_1_effect_cakeify` | slow | 16.4 GB | 118 s | 5 seconds at 624 x 624, 1 image |
| `predefined_wan2_1_vace_1_3b_ref2v` | fits | 6.7 GB | 99 s | 2 seconds at 832 x 480, 1 image |
| `predefined_minimax_h3_ref2v` | slow | 21.0 GB | 45 s | 2 seconds at 864 x 480, 2 images |
| `predefined_ltx2_5_transition` | slow | 21.5 GB | 41 s | 2 seconds at 768 x 768, 2 images |
| `predefined_video_remove_background` | fits | 0.4 GB | 7 s | 1 second |

- Two differ from their source on purpose. The transition leaves out the prompt enhancer, so the prompt is used as written. Cakeify uses its source's fast preset of 6 steps, and the effect was still strong.
- **Left out:** PAN 2 from NVAI-open. With an ordinary prompt everything after the first frame was a blur. A long structured description kept the subject, with visible faults, and 5 seconds took 75 minutes.

## 15. Risks

| Risk | Response |
|---|---|
| Browser conversion depends on frontend internals that may change | Prototype passed on frontend 1.61.13; keep it behind one small module; server-side fallback |
| GPU estimates are wrong for some models | User override, known rules, and measured test runs |
| Pre-filled mappings are wrong for unusual templates | User confirmation and a test run |
| Hand-written MCP drifts from the spec | Support a small subset and test with real clients |

## 16. Still to decide

- The Registry publisher ID, needed only when publishing.
