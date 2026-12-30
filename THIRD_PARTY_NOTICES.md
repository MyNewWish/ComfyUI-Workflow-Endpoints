# Third-party notices

This project is [MIT licensed](LICENSE). The predefined templates in `workflow_endpoints/predefined_templates` build on the work below. Model files aren't part of this project: they are downloaded from Hugging Face when a user asks for them, under their own licences.

## Predefined templates

### predefined_flux2_klein_4b_t2i

- From comfy-gateway, MIT, which has the same owner as this project
- Based on the ComfyUI template image_flux2_klein_text_to_image by Comfy Org, MIT
- FLUX.2 Klein 4B model by Black Forest Labs, Apache-2.0

### predefined_flux2_klein_9b_edit

- From comfy-gateway, MIT, which has the same owner as this project
- Based on the ComfyUI template image_flux2_klein_image_edit_9b_distilled by Comfy Org, MIT
- Adapted by iv-studio, Infinite Variance, MIT
- FLUX.2 Klein 9B model by Black Forest Labs, FLUX Non-Commercial License

### predefined_flux2_klein_9b_t2i

- From comfy-gateway, MIT, which has the same owner as this project
- Based on the ComfyUI template image_flux2_text_to_image_9b by Comfy Org, MIT
- Adapted by iv-studio, Infinite Variance, MIT
- FLUX.2 Klein 9B model by Black Forest Labs, FLUX Non-Commercial License

### predefined_flux3_klein_edit

- From comfy-gateway, MIT, which has the same owner as this project
- Based on the ComfyUI template image_flux3_klein_distilled_image_edit by Comfy Org, MIT
- Adapted by iv-studio, Infinite Variance, MIT
- FLUX.3 Klein model by Black Forest Labs, FLUX Kommunity License

### predefined_ltx2_5_transition

- From iv-studio by Infinite Variance, MIT
- Based on the ComfyUI template video_ltx2_5_flf2v by Comfy Org, MIT
- LTX-2.5 models by Lightricks, LTX-2.x Community License
- Transition LoRA by joyfox, Apache-2.0

### predefined_minimax_h3_ref2v

- From comfy-gateway, MIT, which has the same owner as this project
- Based on the ComfyUI template video_minimax_h3_r2v by Comfy Org, MIT
- Adapted by iv-studio, Infinite Variance, MIT
- MiniMax H3 models by MiniMax, MiniMax H3 Community License
- Text encoder converted by Merserk
- DMAD speed-up LoRA packaged by Kijai

### predefined_video_remove_background

- From iv-studio by Infinite Variance, MIT
- Based on the ComfyUI template utility_birefnet_remove_background by Comfy Org, MIT
- BiRefNet model by Peng Zheng and others, MIT

### predefined_wan2_1_14b_i2v

- From comfy-gateway, MIT, which has the same owner as this project
- Based on the ComfyUI template image_to_video_wan by Comfy Org, MIT
- Adapted by iv-studio, Infinite Variance, MIT
- Wan 2.1 models by Wan-AI, Apache-2.0
- Step-distill LoRA by lightx2v, packaged by Kijai, Apache-2.0

### predefined_wan2_1_effect_cakeify

- From iv-studio by Infinite Variance, MIT
- Based on the ComfyUI template image_to_video_wan by Comfy Org, MIT
- Wan 2.1 models by Wan-AI, Apache-2.0
- Step-distill LoRA by lightx2v, packaged by Kijai, Apache-2.0
- Cakeify LoRA by Remade-AI, Apache-2.0

### predefined_wan2_1_vace_1_3b_ref2v

- From NVAI-open by Mantas Rötschke, MIT
- Based on the ComfyUI template video_wan_vace_14B_ref2v by Comfy Org, MIT
- Wan 2.1 models by Wan-AI, Apache-2.0

### predefined_wan2_2_5b_i2v

- From comfy-gateway, MIT, which has the same owner as this project
- Based on the ComfyUI template video_wan2_2_5B_ti2v by Comfy Org, MIT
- Wan 2.2 TI2V 5B model by Wan-AI, Apache-2.0

## Licence texts

### ComfyUI workflow templates (Comfy Org)

```
MIT License

Copyright (c) 2023-present Comfy Org

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### iv-studio (Infinite Variance)

```
MIT License

Copyright (c) 2026 Infinite Variance

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### NVAI-open (Mantas Rötschke)

```
MIT License

Copyright (c) 2026 Mantas Rötschke

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

Third-party components (ComfyUI, uv, npm packages, Swift packages, models) keep
their own licenses; see THIRD_PARTY_NOTICES.
```
