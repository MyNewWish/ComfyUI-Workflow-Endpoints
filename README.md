# ComfyUI-Workflow-Endpoints

Install ComfyUI's official templates, then call them from any app or AI agent.

> **Status: early development.** You can browse templates, and expose the ones whose models you already have. Downloading models and calling endpoints come next; see the [design](docs/design.md).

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

## Run the tests

From this folder, using the Python environment ComfyUI runs in:

```
python -m unittest
```

The tests don't need ComfyUI running, a GPU, models or any extra package.

A slower check converts every installed template in a real ComfyUI and Chrome. It runs on a separate port with temporary folders, and generates nothing:

```
python real_checks/check_conversion.py PATH_TO_COMFYUI
```
