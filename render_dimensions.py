"""Add a compact legend outside the verified product photograph."""

from collections import Counter
from io import BytesIO
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from boards import PIECES
import render_positions


VERSION = 2
PNG_MARK = "TablewareDimensions"
VOLUME = re.compile(r"\d+(?:\.\d+)?(?:e[+-]?\d+)? mL", re.I)


def measurements(items):
    selected = []
    for item in sorted(items, key=lambda item: PIECES.index(item["role"])):
        dimensions = item.get("dimensions")
        if dimensions is None:
            # Queued jobs created by the previous version only carry formatted facts.
            sizes = [part for part in item["facts"].split(" / ") if part and not VOLUME.fullmatch(part)]
            if len(sizes) > 2 or (len(sizes) == 2 and not sizes[0].endswith(" 英寸")):
                sizes = [part for part in sizes if part.endswith(" 英寸")]
            dimensions = " / ".join(sizes)
        if dimensions:
            selected.append((item["role"], item["role_label"], dimensions))
    counts = Counter(label for _, label, _ in selected)
    seen = Counter()
    labels = []
    for role, label, dimensions in selected:
        seen[label] += 1
        name = f"{label} {seen[label]}" if counts[label] > 1 else label
        labels.append((role, name, dimensions))
    return labels


def signature(labels, positions=None):
    return sha256(json.dumps([labels, positions], sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def font(size):
    from PIL import ImageFont

    windows_fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates = [
        os.environ.get("CATALOG_CJK_FONT"),
        windows_fonts / "msyh.ttc", windows_fonts / "simhei.ttf", windows_fonts / "simsun.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            try:
                return ImageFont.truetype(str(candidate), size)
            except OSError:
                continue
    raise OSError("A Chinese font is required for the tableware dimensions legend.")


def wrap(text, width, face):
    lines = []
    line = ""
    for character in text:
        candidate = line + character
        if line and face.getlength(candidate) > width:
            lines.append(line.rstrip())
            line = character.lstrip()
        else:
            line = candidate
    return "\n".join([*lines, line])


def compose(image, labels, positions=None):
    if not labels:
        return image
    from PIL import Image, ImageDraw, PngImagePlugin

    with Image.open(BytesIO(image), formats=("PNG",)) as source:
        source.load()
        photo = source.convert("RGBA")
    scale = photo.width / 1536

    def px(value):
        return max(1, round(scale * value))

    heading, body = font(px(29)), font(px(24))
    margin, gutter = px(48), px(32)
    columns = 2 if len(labels) >= 5 else 1
    block_width = min(photo.width - 2 * margin, px(940 if columns == 2 else 680))
    left = photo.width - margin - block_width
    column_width = (block_width - gutter * (columns - 1)) // columns
    gap = px(8)
    bounds = ImageDraw.Draw(photo)
    entries = [wrap(f"{name}    {size}", column_width, body) for _, name, size in labels]
    rows = [entries[i:i + columns] for i in range(0, len(entries), columns)]
    heights = [max(bounds.multiline_textbbox((0, 0), text, font=body, spacing=gap)[3]
                   for text in row) + px(10) for row in rows]
    header = px(66)
    canvas = Image.new("RGB", (photo.width, photo.height + header + sum(heights) + px(28)), "white")
    canvas.paste(photo, (0, 0), photo.getchannel("A"))
    draw = ImageDraw.Draw(canvas)
    if positions is not None:
        callout_font = font(px(21))
        callouts = render_positions.name_positions(photo, labels, positions, callout_font)
        for _, _, start, end, _ in callouts.values():
            draw.line((*start, *end), fill="#708177", width=px(2))
            radius = px(2)
            draw.ellipse((end[0] - radius, end[1] - radius, end[0] + radius, end[1] + radius), fill="#64766a")
        for role, name, _ in labels:
            _, rect, _, _, text = callouts[role]
            draw.rounded_rectangle(rect, radius=px(5), fill="#fff", outline="#d6dfd8", width=px(1))
            draw.text(text, name, font=callout_font, fill="#263e33")
    line_y = photo.height + px(12)
    draw.line((left, line_y, photo.width - margin, line_y), fill="#dce3dc", width=px(2))
    draw.text((left, photo.height + px(22)), "餐具尺寸", font=heading, fill="#284538")
    y = photo.height + header
    for row, height in zip(rows, heights):
        for column, text in enumerate(row):
            x = left + column * (column_width + gutter)
            draw.multiline_text((x, y), text, font=body, fill="#253329", spacing=gap)
        y += height
    info = PngImagePlugin.PngInfo()
    info.add_text(PNG_MARK, signature(labels, positions))
    output = BytesIO()
    canvas.save(output, format="PNG", pnginfo=info)
    return output.getvalue()


def matches(path, labels, positions=None):
    from PIL import Image

    try:
        with Image.open(path, formats=("PNG",)) as image:
            return image.info.get(PNG_MARK) == signature(labels, positions)
    except OSError:
        return False
