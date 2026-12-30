"""What check_templates.py sends to each template that ships with this node, and how it judges the result.

The mapping to expect is the one in the template's file. "files" names what is
sent: the blue vase of the first template, the same picture in red, or a clip.
"""

from judging import (
    describe_blue_vase,
    describe_cake,
    describe_change,
    describe_cutout,
    describe_red_vase,
    describe_shown,
    describe_video,
)

BLUE_VASE = "Product photo of one tall slim glossy blue ceramic vase, centred, whole vase visible, plain white background"
CLOSER = "The blue vase stands still while the camera slowly moves closer."
RECOLOUR = "Change the colour of the vase in image 1 to the red of the vase in image 2. Keep its shape, its position and the white background."
CAKE = (
    "The video opens on a blue vase. A knife, held by a hand, is coming into frame and hovering over it. The knife then begins cutting into it "
    "to c4k3 cakeify it. As the knife slices it open, the inside is revealed to be cake with chocolate layers. The knife cuts through and the "
    "contents are revealed."
)
TWO_VASES = """subject_definitions: <Subject 1> is the blue vase in <Picture 1>. <Subject 2> is the red vase in <Picture 2>.
summary: Both vases stand side by side on a wooden table.
retention_analysis: <Picture 1>: object - keep its colour and shape. <Picture 2>: object - keep its colour and shape.
detailed_description: [Shot 1] Realistic footage of a wooden table in a bright white room. <Subject 1> stands on the left and <Subject 2> on the right. The camera slowly moves closer. There is no writing anywhere.
overall_soundscape: quiet room.
non_diegetic_music: N/A"""

PREDEFINED = {
    "predefined_wan2_2_5b_i2v": {
        "send": {"prompt": CLOSER, "duration": 2, "width": 704, "height": 704},
        "files": {"images": ["blue"]},
        "describe": describe_video,
    },
    "predefined_wan2_1_14b_i2v": {
        "send": {"prompt": CLOSER, "duration": 2, "width": 624, "height": 624},
        "files": {"images": ["blue"]},
        "describe": describe_video,
    },
    "predefined_flux2_klein_4b_t2i": {
        "send": {"prompt": BLUE_VASE, "width": 768, "height": 768},
        "describe": describe_blue_vase,
    },
    "predefined_flux2_klein_9b_t2i": {
        "send": {"prompt": BLUE_VASE, "width": 768, "height": 768},
        "describe": describe_blue_vase,
    },
    "predefined_flux2_klein_9b_edit": {
        "send": {"prompt": RECOLOUR},
        "files": {"images": ["blue", "red"]},
        "describe": describe_red_vase,
    },
    "predefined_flux3_klein_edit": {
        "send": {"prompt": RECOLOUR},
        "files": {"images": ["blue", "red"]},
        "describe": describe_red_vase,
    },
    "predefined_minimax_h3_ref2v": {
        "send": {"prompt": TWO_VASES, "duration": 2},
        "files": {"images": ["blue", "red"]},
        "describe": describe_shown("blue", "red"),
    },
    "predefined_wan2_1_effect_cakeify": {
        "send": {"prompt": CAKE, "width": 624, "height": 624},
        "files": {"images": ["blue"]},
        "describe": describe_cake,
    },
    "predefined_ltx2_5_transition": {
        "send": {
            "prompt": "The colour of the vase melts from blue into red while the camera stands still, zhuanchang",
            "duration": 2,
            "width": 768,
            "height": 768,
        },
        "files": {"images": ["blue", "red"]},
        "describe": describe_change,
    },
    "predefined_video_remove_background": {
        "send": {"duration": 1},
        "files": {"videos": ["clip"]},
        "results": 2,
        "describe": describe_cutout,
    },
    "predefined_wan2_1_vace_1_3b_ref2v": {
        "send": {"prompt": "A tall glossy blue vase stands on a wooden table in a bright room, the camera moves slowly closer.", "duration": 2},
        "files": {"images": ["blue"]},
        "describe": describe_shown("blue"),
    },
}
