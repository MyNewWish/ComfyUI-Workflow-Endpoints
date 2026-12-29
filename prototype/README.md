# PROTOTYPE: browser conversion (throwaway)

**Question:** can ComfyUI's own frontend convert official templates to API format from a hidden frame on our page?

**Answer: yes**, by loading the template into the hidden editor and calling `app.graphToPrompt()`.

Run on 2026-12-29 with ComfyUI 0.47.0, frontend 1.61.13, templates 0.11.126, headless Chrome.

| Check | Result |
|---|---|
| Eligible templates converted | 224 of 224 |
| Validation: no errors | 11 |
| Validation: only missing models or input files | 212 |
| Validation: other error | 1 (`video_ltx2_i2v_lora`) |
| Same graphs with `rgthree-comfy` enabled | 224 of 224 |
| Real generations | 3 of 3: `image_z_image_turbo` (subgraph), `audio_ace_step_1_5_checkpoint` (no subgraph), `image_flux2_klein_image_edit_4b_base` (image input) |
| Median conversion time | about 0.15 s, after the frame loads |

## Lessons

- **Don't convert a detached graph.** `new LGraph().configure(json)` followed by `graphToPrompt(graph)` silently drops subgraph contents: `image_z_image_turbo` gave 2 nodes instead of 10.
- **Block storage writes in the frame.** Otherwise every loaded template is saved as a draft in the user's ComfyUI tabs. Replacing the frame's own `Storage.prototype.setItem` and `removeItem` stops this; no storage keys changed and no server writes were seen.
- **Don't trust `valid: true` alone.** `validate_prompt` returns it when only some outputs are valid. Require `node_errors` to be empty too.
- `video_ltx2_i2v_lora` fails because the installed template file itself has no link from Create Video to its subgraph output.
- Keep our log messages ASCII. An emoji in another node's log stopped ComfyUI from starting when output was redirected on a Chinese-locale Windows.

## Not tested

- Other custom nodes that change the frontend (only `rgthree-comfy` was tried)
- Browsers other than Chrome
- The frame while the user's own ComfyUI tab is open
- `--multi-user` mode

## Run it

Link this repo into `custom_nodes`, set `WE_PROTO_OUT` to a results file path, start ComfyUI, and open `/workflow-endpoints/prototype?n=5` (leave out `n` for all templates). Add `&m=detached,editor` to compare methods, or `&noguard` to allow storage writes.
