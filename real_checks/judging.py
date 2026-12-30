"""Decides whether results match what was asked for. Each result is a vase, except the music.

Each describe_... function returns a description, or raises Wrong. describe_shown
makes such a function.
"""

import io
import json
import struct

import av
import numpy
from PIL import Image


class Wrong(Exception):
    """A result that doesn't match the request."""


def expect(condition, problem):
    if not condition:
        raise Wrong(problem)


def open_picture(content):
    return Image.open(io.BytesIO(content)).convert("RGB")


def describe_blue_vase(content, reference):
    image = open_picture(content)
    expect(image.size == (768, 768), f"is {image.size}, not 768 x 768")
    expect_colour(image, "blue")
    height, width = extent(silhouette(image))
    expect(height > width, "is not taller than it is wide")
    return f"{image.width} x {image.height}, blue"


def describe_red_vase(content, reference):
    image = open_picture(content)
    expect(image.width == image.height, f"is {image.size}, but the reference is square")
    expect_colour(image, "red")
    return f"{image.width} x {image.height}, red, shape {expect_same_shape(image, reference):.0%} the same"


def describe_video(content, reference):
    seconds, frames = read_clip(content)
    first, last = frames[0], frames[-1]
    expect(min(first.size) >= 256, f"is only {first.size}")
    expect_two_seconds(seconds)
    for frame in (first, frames[len(frames) // 2], last):
        expect_colour(frame, "blue")
        # The camera may move closer, so the vase may be larger, but not have another outline.
        share = overlap(fill_box(silhouette(frame)), fill_box(silhouette(reference)))
        expect(share > 0.9, f"loses the vase: only {share:.0%} of the outline is the same in one of the frames")
    shape = expect_same_shape(first, reference)
    expect(numpy.abs(pixels(first) - pixels(last)).mean() > 0.5, "does not move")
    size = f"{first.width} x {first.height}"
    return f"{size}, {len(frames)} frames, {seconds:.2f} s, first frame {shape:.0%} the same"


def describe_shown(*colours):
    """For a clip of a new scene that must show an object of each colour throughout."""

    def describe(content, reference):
        seconds, frames = read_clip(content)
        expect_two_seconds(seconds)
        shares = []
        for frame in (frames[0], frames[len(frames) // 2], frames[-1]):
            for colour in colours:
                shares.append(share_of(frame, colour))
                expect(shares[-1] > 0.01, f"shows nothing {colour} in one of the frames")
        expect(numpy.abs(pixels(frames[0]) - pixels(frames[-1])).mean() > 0.5, "does not move")
        return f"{len(frames)} frames, {seconds:.2f} s, always shows {' and '.join(colours)} ({min(shares):.0%} or more)"

    return describe


def describe_change(content, reference):
    """For a clip that starts with the blue vase and ends with the red one."""
    seconds, frames = read_clip(content)
    expect_two_seconds(seconds)
    expect_colour(frames[0], "blue")
    expect_colour(frames[-1], "red")
    return f"{len(frames)} frames, {seconds:.2f} s, from blue to red"


def describe_cake(content, reference):
    """Only that the vase is shown first and is then changed. Look at the clip to see whether it is cake."""
    _, frames = read_clip(content)
    shape = expect_same_shape(frames[0], reference)
    expect_colour(frames[0], "blue")
    change = numpy.abs(pixels(frames[0]) - pixels(frames[-1])).mean()
    expect(change > 10, f"hardly changes ({change:.1f})")
    return f"{len(frames)} frames, first frame {shape:.0%} the same, changes by {change:.0f} of 255"


def describe_cutout(cutout, matte, reference):
    """The vase on green, and its outline in white on black."""
    picture = pixels(read_clip(cutout)[1][0])
    outline = pixels(read_clip(matte)[1][0]).mean(axis=2) > 128
    corner = picture[5, 5]
    expect(corner.argmax() == 1 and corner[1] > 120, f"has no green background, but {corner}")
    expect(picture[outline].mean(axis=0).argmax() == 2, "does not show the blue vase")
    share = overlap(outline, silhouette(reference))
    expect(share > 0.85, f"has another outline: only {share:.0%} is the same")
    return f"green background, outline {share:.0%} the same"


def expect_two_seconds(seconds):
    expect(abs(seconds - 2) < 0.5, f"lasts {seconds:.2f} seconds, not 2")


def read_clip(content):
    """The length in seconds, and all frames."""
    with av.open(io.BytesIO(content)) as file:
        return file.duration / av.time_base, [frame.to_image() for frame in file.decode(video=0)]


def describe_music(content, reference):
    with av.open(io.BytesIO(content)) as file:
        rate = file.streams.audio[0].rate
        sound = numpy.concatenate([to_floats(frame) for frame in file.decode(audio=0)], axis=1).mean(axis=0)
    seconds = len(sound) / rate
    expect(abs(seconds - 20) < 1, f"lasts {seconds:.2f} seconds, not 20")
    loudness = [float(numpy.sqrt((part**2).mean())) for part in numpy.array_split(sound, 20)]
    heard = sum(value > 0.003 for value in loudness)
    expect(heard >= 15, f"is only heard in {heard} of 20 seconds")
    energy = numpy.abs(numpy.fft.rfft(sound)) ** 2
    low = energy[: int(4000 * seconds)].sum() / energy.sum()
    expect(low > 0.7, "sounds like noise")  # which has as much energy in high tones as in low ones
    return f"{seconds:.2f} s, loudness {numpy.mean(loudness):.2f}"


def describe_vase_model(content, reference):
    points = read_points(content)
    low, high = points.min(axis=0), points.max(axis=0)
    # The model also builds the shadow in the picture, as a thin floor under the vase.
    vase = points[points[:, 1] > low[1] + 0.03 * (high[1] - low[1])]
    width, height, depth = numpy.ptp(vase, axis=0)
    expect(depth > 0.5 * width, "is flat")
    drawn = silhouette(reference)
    drawn_height, drawn_width = extent(drawn)
    found, expected = height / width, drawn_height / drawn_width
    expect(abs(found / expected - 1) < 0.15, f"is {found:.2f} times as tall as wide, the picture {expected:.2f}")
    shape = overlap(front_view(vase), fill_box(drawn))
    expect(shape > 0.85, f"does not follow the reference: only {shape:.0%} of the outline is the same")
    return f"{len(points)} points, outline {shape:.0%} the same"


def pixels(image):
    return numpy.asarray(image.convert("RGB").resize((256, 256)), dtype=float)


def share_of(image, colour):
    """How much of the picture clearly has this colour."""
    values, channel = pixels(image), ("red", "green", "blue").index(colour)
    others = numpy.delete(values, channel, axis=2).max(axis=2)
    return float((values[:, :, channel] > others + 30).mean())


def is_coloured(image):
    values = pixels(image)
    return values.max(axis=2) - values.min(axis=2) > 30


def silhouette(image):
    """Where the coloured object is, in front of a background without colour."""
    return fill_rows(is_coloured(image))


def fill_rows(mask):
    """Everything between the outer edges of each row, because reflections have no colour either."""
    from_left = numpy.logical_or.accumulate(mask, axis=1)
    from_right = numpy.logical_or.accumulate(mask[:, ::-1], axis=1)[:, ::-1]
    return from_left & from_right


def expect_colour(image, colour):
    found = is_coloured(image)
    expect(found.mean() > 0.01, "shows nothing coloured")
    main = ("red", "green", "blue")[int(pixels(image)[found].mean(axis=0).argmax())]
    expect(main == colour, f"is {main}, not {colour}")


def extent(mask):
    """The height and width of an object, in the same unit for a square picture."""
    return tuple(float(numpy.percentile(v, 99.5) - numpy.percentile(v, 0.5)) for v in numpy.nonzero(mask))


def overlap(one, other):
    return (one & other).sum() / (one | other).sum()


def expect_same_shape(image, reference):
    share = overlap(silhouette(image), silhouette(reference))
    expect(share > 0.85, f"does not follow the reference: only {share:.0%} of the shape is the same")
    return share


def fill_box(mask):
    """The object alone, scaled to 64 x 64."""
    rows, columns = numpy.nonzero(mask)
    box = mask[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
    return numpy.asarray(Image.fromarray(box).resize((64, 64)))


def front_view(points):
    """The outline of a 3D object seen from the front, scaled to 64 x 64."""
    flat = points[:, :2]
    column, row = ((flat - flat.min(axis=0)) / numpy.ptp(flat, axis=0) * 63).round().astype(int).T
    mask = numpy.zeros((64, 64), dtype=bool)
    mask[63 - row, column] = True
    return fill_rows(mask)


def read_points(glb):
    """The corners of the first mesh in a GLB file, as x, y (up) and z."""
    magic, _, length, json_length = struct.unpack("<4sIII", glb[:16])
    expect(magic == b"glTF" and length == len(glb), "is not a complete GLB file")
    scene = json.loads(glb[20 : 20 + json_length])
    accessor = scene["accessors"][scene["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    view = scene["bufferViews"][accessor["bufferView"]]
    start = 28 + json_length + view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    return numpy.frombuffer(glb, "<f4", accessor["count"] * 3, start).reshape(-1, 3)


def to_floats(frame):
    samples = frame.to_ndarray()
    if samples.dtype.kind == "i":
        samples = samples / numpy.iinfo(samples.dtype).max
    if not frame.format.is_planar:
        samples = samples.reshape(-1, len(frame.layout.channels)).T
    return samples
