"""Extract visible finish cues and check that prominent reference colors survive."""

from collections import Counter
from functools import lru_cache
from io import BytesIO
from math import ceil


# Optional photo-specific finish notes can be supplied by the catalog owner.
VERIFIED_FINISHES = {}
COLOR_LABELS = {"red": "红色", "green": "绿色", "blue": "蓝色"}
COLOR_ENGLISH = {"red": "red", "green": "green or jade", "blue": "blue"}


def rgb_photo(image):
    from PIL import Image, ImageOps

    rgba = ImageOps.exif_transpose(image).convert("RGBA")
    white = Image.new("RGBA", rgba.size, "white")
    white.alpha_composite(rgba)
    return white.convert("RGB")


def color_area(image):
    from PIL import Image

    photo = rgb_photo(image)
    photo.thumbnail((480, 480), Image.Resampling.LANCZOS)
    counts = Counter()
    # Use chromatic pixels only; the white backdrop and shadows do not count.
    for hue, saturation, value in photo.convert("HSV").getdata():
        if value < 52 or saturation < 40:
            continue
        if hue <= 10 or hue >= 247:
            counts["red"] += 1
        elif 47 <= hue <= 119:
            counts["green"] += 1
        elif 131 <= hue <= 190:
            counts["blue"] += 1
    area = photo.width * photo.height
    return {color: count / area for color, count in counts.items()}


@lru_cache(maxsize=768)
def reference_area(path, version):
    from PIL import Image

    try:
        with Image.open(path) as source:
            return color_area(source)
    except OSError:
        return {}


def finish(item, path):
    notes, checks = VERIFIED_FINISHES.get(item["photo"], ("", ()))
    try:
        colors = reference_area(path, path.stat().st_mtime_ns)
    except OSError:
        colors = {}
    if notes:
        return notes, checks
    prominent = sorted((color for color, ratio in colors.items() if ratio >= .06),
                       key=colors.get, reverse=True)[:2]
    if not prominent:
        return "", ()
    evidence = ", ".join(COLOR_ENGLISH[color] for color in prominent)
    return (f"Preserve the photographed {evidence} on its own item, in the same places as in the photo.",
            tuple((color, item["title"] + "的" + COLOR_LABELS[color], .0008) for color in prominent))


def lost_colors(image, finishes):
    from PIL import Image

    required = [check for _, checks in finishes for check in checks]
    if not required:
        return ()
    with Image.open(BytesIO(image)) as frame:
        quality = color_area(frame)
    return tuple(dict.fromkeys(label for color, label, minimum in required if quality.get(color, 0) < minimum))


def labeled_guide(paths, target, *, start=0):
    """Build an input key for the model. This image is never a customer output."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    columns = min(4, len(paths))
    cell_width, cell_height = 480, 402
    rows = ceil(len(paths) / columns)
    guide = Image.new("RGB", (columns * cell_width, rows * cell_height), "white")
    draw = ImageDraw.Draw(guide)
    font = ImageFont.load_default(size=26)
    for index, path in enumerate(paths):
        with Image.open(path) as source:
            photo = ImageOps.contain(rgb_photo(source), (cell_width - 42, cell_height - 62), Image.Resampling.LANCZOS)
        x, y = (index % columns) * cell_width, (index // columns) * cell_height
        y_photo = y + 42 + (cell_height - 42 - photo.height) // 2
        guide.paste(photo, (x + (cell_width - photo.width) // 2, y_photo))
        draw.rectangle((x + 5, y + 5, x + cell_width - 6, y + cell_height - 6), outline="#DADDD9", width=2)
        draw.text((x + 20, y + 11), chr(65 + start + index), fill="#1B3028", font=font)
    guide.save(target, format="PNG", optimize=False)
