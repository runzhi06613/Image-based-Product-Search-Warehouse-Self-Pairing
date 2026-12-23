"""Locate the individual products and place readable callouts on clear space."""

from dataclasses import dataclass
from io import BytesIO
import math


@dataclass(frozen=True)
class LocationGuide:
    image: bytes
    regions: tuple


class PlacementError(ValueError):
    pass


def darkest(photo):
    from PIL import ImageChops

    red, green, blue = photo.convert("RGB").split()
    return ImageChops.darker(ImageChops.darker(red, green), blue)


def components(image, threshold, outline=False):
    width, height = image.size
    original = image.point([value < threshold for value in range(256)]).tobytes()
    pixels = bytearray(original)
    minimum_area = max(12, width * height // 4900)
    boxes = []
    for start, active in enumerate(pixels):
        if not active:
            continue
        left = right = start % width
        top = bottom = start // width
        area, stack = 0, [start]
        edge = []
        pixels[start] = 0
        while stack:
            index = stack.pop()
            y, x = divmod(index, width)
            left, right = min(left, x), max(right, x)
            top, bottom = min(top, y), max(bottom, y)
            area += 1
            if outline and (x == 0 or x + 1 == width or y == 0 or y + 1 == height
                            or not all(original[neighbor] for neighbor in (index - 1, index + 1, index - width, index + width))):
                edge.append((x, y))
            for neighbor, valid in ((index - 1, x > 0), (index + 1, x + 1 < width),
                                    (index - width, y > 0), (index + width, y + 1 < height)):
                if valid and pixels[neighbor]:
                    pixels[neighbor] = 0
                    stack.append(neighbor)
        if area >= minimum_area and max(right - left, bottom - top) >= 10:
            box = (left, top, right + 1, bottom + 1)
            boxes.append((area, edge) if outline else box)
    return boxes


def nested_regions(boxes):
    # A light rim can split from the vessel at a stricter threshold.
    merged = []
    for box in sorted(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True):
        area = (box[2] - box[0]) * (box[3] - box[1])
        if any(intersection_area(box, outer) >= .88 * area for outer in merged):
            continue
        merged.append(box)
    return sorted(merged, key=lambda b: (b[1], b[0]))


def guide(image, expected):
    from PIL import Image, ImageDraw, ImageFont

    with Image.open(BytesIO(image), formats=("PNG",)) as source:
        photo = source.convert("RGB")
    thumb = darkest(photo)
    thumb.thumbnail((512, 512), Image.Resampling.LANCZOS)
    width, height = thumb.size
    regions = ()
    for threshold in (235, 241, 247, 229, 250, 222):
        boxes = nested_regions(components(thumb, threshold))
        if len(boxes) == expected:
            regions = tuple((round(x0 * 1000 / width), round(y0 * 1000 / height),
                             round(x1 * 1000 / width), round(y1 * 1000 / height))
                            for x0, y0, x1, y1 in boxes)
            break
    canvas = photo.copy()
    draw = ImageDraw.Draw(canvas)
    size = max(14, round(canvas.width / 64))
    face = ImageFont.load_default(size=size)
    if regions:
        for number, bounds in enumerate(regions, 1):
            box = pixel_box(bounds, canvas.size)
            draw.rectangle(box, outline="#19769c", width=3)
            x, y = (max(3, box[0] + 3), max(3, box[1] - size - 5))
            badge = str(number)
            draw.rectangle((x, y, x + round(face.getlength(badge)) + 12, y + size + 3), fill="#19769c")
            draw.text((x + 6, y), badge, fill="white", font=face)
    else:
        for marker in range(100, 1000, 100):
            x, y = round(canvas.width * marker / 1000), round(canvas.height * marker / 1000)
            draw.line((x, 0, x, canvas.height), fill="#a9cbd9", width=1)
            draw.line((0, y, canvas.width, y), fill="#a9cbd9", width=1)
            draw.text((x + 2, 1), str(marker), font=face, fill="#1b6380", stroke_width=2, stroke_fill="white")
            draw.text((2, y + 1), str(marker), font=face, fill="#1b6380", stroke_width=2, stroke_fill="white")
    buffer = BytesIO()
    canvas.save(buffer, format="PNG")
    return LocationGuide(buffer.getvalue(), regions)


def valid_box(box):
    return (len(box) == 4 and all(type(coord) is int and 0 <= coord <= 1000 for coord in box)
            and box[2] - box[0] >= 8 and box[3] - box[1] >= 8)


def intersection_area(left, right):
    return max(0, min(left[2], right[2]) - max(left[0], right[0])) * max(0, min(left[3], right[3]) - max(left[1], right[1]))


def pixel_box(box, size):
    return tuple(round(value * size[index % 2] / 1000) for index, value in enumerate(box))


def clamp_point(point, box):
    x, y = point
    return (max(box[0], min(box[2], x)), max(box[1], min(box[3], y)))


def object_contour(preview, photo, box):
    x_ratio, y_ratio = preview.width / photo.width, preview.height / photo.height
    left, top, right, bottom = (round(value * (y_ratio if index % 2 else x_ratio)) for index, value in enumerate(box))
    cropped = preview.crop((left, top, right, bottom))
    if min(cropped.size) < 2:
        return ()
    edges = components(cropped, 239, outline=True)
    if not edges:
        edges = components(cropped, 247, outline=True)
    if not edges:
        return ()
    _, edge = max(edges, key=lambda item: item[0])
    return [(round((left + x) / x_ratio), round((top + y) / y_ratio)) for x, y in edge[::2]]


def candidates(name, box, other_boxes, contour, photo, mask, face, scale):
    from PIL import ImageDraw

    bounds = ImageDraw.Draw(photo).textbbox((0, 0), name, font=face)
    pad_x, pad_y = round(scale * 8), round(scale * 4)
    width = bounds[2] - bounds[0] + 2 * pad_x
    height = bounds[3] - bounds[1] + 2 * pad_y
    margin = max(3, round(scale * 10))
    left, top, right, bottom = box
    visited, options = set(), []
    for gap in (12, 19, 29, 44, 63, 86, 118):
        distance = max(4, round(scale * gap))
        for part in (.5, .24, .76, .04, .96):
            x = round(left + part * (right - left) - width / 2)
            y = round(top + part * (bottom - top) - height / 2)
            positions = [(x, bottom + distance), (x, top - height - distance),
                         (right + distance, y), (left - width - distance, y)]
            if part == .5:
                positions.extend((x, y) for x in (right + distance, left - width - distance)
                                 for y in (bottom + distance, top - height - distance))
            for px, py in positions:
                px = min(photo.width - margin - width, max(margin, px))
                py = min(photo.height - margin - height, max(margin, py))
                rect = px, py, px + width, py + height
                if (rect in visited or px < margin or py < margin or intersection_area(rect, box)
                        or any(intersection_area(rect, other) > .42 * width * height for other in other_boxes)):
                    continue
                visited.add(rect)
                if mask.crop(rect).getbbox():
                    continue
                midpoint = (px + width // 2, py + height // 2)
                end = min(contour, key=lambda point: (point[0] - midpoint[0]) ** 2 + (point[1] - midpoint[1]) ** 2)
                start = clamp_point(end, rect)
                length = max(abs(start[0] - end[0]), abs(start[1] - end[1]))
                if not 3 <= length <= round(scale * 128):
                    continue
                # Do not run the leader over another object's silhouette.
                if any(mask.getpixel((round(start[0] + (end[0] - start[0]) * i / length),
                                      round(start[1] + (end[1] - start[1]) * i / length)))
                       for i in range(2, length - 4, 3)):
                    continue
                score = math.dist(start, end) + abs(part - .5) * 25 * scale
                origin = px + pad_x - bounds[0], py + pad_y - bounds[1]
                options.append((score, rect, start, end, origin))
    return sorted(options)


def name_positions(photo, measurements, positions, face):
    from PIL import Image

    scale = photo.width / 1536
    preview = darkest(photo)
    mask = preview.point([255 if value < 233 else 0 for value in range(256)])
    preview.thumbnail((512, 512), Image.Resampling.LANCZOS)
    boxes = {role: pixel_box(box, photo.size) for role, box in positions.items() if valid_box(box)}
    choices = {}
    for role, name, _ in measurements:
        if role not in boxes:
            raise PlacementError(f"Missing a verified position for {name}")
        others = [box for other, box in boxes.items() if other != role]
        contour = object_contour(preview, photo, boxes[role])
        if not contour:
            raise PlacementError(f"Could not find the outline of {name}")
        choices[role] = candidates(name, boxes[role], others, contour, photo, mask, face, scale)
        if not choices[role]:
            raise PlacementError(f"No clear space around {name}")
    order = sorted(choices, key=lambda role: len(choices[role]))
    picked = {}
    budget = 700

    def place(index):
        nonlocal budget
        if index == len(order):
            return True
        role = order[index]
        for option in choices[role]:
            budget -= 1
            if budget < 0:
                return False
            if any(intersection_area(option[1], existing[1]) for existing in picked.values()):
                continue
            picked[role] = option
            if place(index + 1):
                return True
            del picked[role]
        return False

    if not place(0):
        raise PlacementError("There is not enough separated space for the product names.")
    return picked
