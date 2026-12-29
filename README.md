# ComfyUI-Workflow-Endpoints

Install ComfyUI's official templates, then call them from any app or AI agent.

> **Status: design only.** There is no code yet. See the [design](docs/design.md).

A ComfyUI custom node that will:

- check whether an official template fits your GPU, and download its `.safetensors` models
- expose templates, and your own API-format workflows, as a REST API and an HTTP MCP server
- generate instructions that Codex, Claude and similar tools can follow to write the API calls
- provide one page to manage, test and review generations

It runs inside ComfyUI and adds no Python dependencies.
