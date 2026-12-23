"""Visible cues for distinguishing close tableware matches."""

from dataclasses import dataclass
from functools import lru_cache
import re

import catalog_knowledge as knowledge
import product_visual_search as vision


PLATES = {"plate", "share", "tray", "side", "sauce"}
ROUND = {"圆形", "近圆形", "异形"}
ANGULAR = {"方形", "正方形", "长方形", "长条形", "多边形"}
WARM = {"金", "香槟金"}
DARK = {"灰", "深灰", "黑"}
WHITES = {"白", "米白"}
RELATED_COLORS = (WARM, DARK, WHITES, {"青", "蓝", "绿"})
DECORATION = re.compile(r"皮革|真皮|马毛|藤编托盘|样板间|售楼处|软装|沙发扶手|装饰摆件|饰品托盘|首饰托盘")
NON_SERVING = re.compile(r"幼儿园|宠物|麦秸秆|茶水盘|茶盘|收纳|置物|蒸盘|蒸格|沥水|备菜盘|配料盘|吐骨|垃圾盘")
DINNERWARE = re.compile(r"餐盘|菜[盘碟]|牛排|西餐|沙拉|意面|鱼盘|前菜|主餐|料理盘|酒店餐具")
DIVIDED = re.compile(r"分[隔格餐]|[二三四五六七八九2-9]格")
ANGLES_IN_TITLE = re.compile(r"长方|正方|方形|方盘|方碟|长条盘")
ROUND_IN_TITLE = re.compile(r"圆盘|圆碟|圆形|圆口")
FORM_CHOICES = ("浅口", "深口", "宽边")
REFINEMENTS = {
    "color": {**knowledge.COLORS, "深灰": r"深灰|炭灰", "香槟金": r"香槟金"},
    "shape": {**knowledge.SHAPES, **{value: knowledge.FORM[value] for value in FORM_CHOICES}},
    "pattern": {**knowledge.PATTERNS, "放射纹": r"放射纹|太阳纹|放射刻线|星芒纹"},
}
REFINEMENT_SUBTYPES = {
    "color": {"金": ("香槟金",), "灰": ("深灰",)},
    "shape": {"圆形": ("近圆形",)},
}


def refinement_labels(criteria):
    return tuple(value + "色" if field == "color" and value != "透明" else value
                 for field, value in criteria.items())


def facet_for(field, value):
    return "form" if field == "shape" and value in FORM_CHOICES else field


def refinement_values(field, value):
    return (value, *REFINEMENT_SUBTYPES.get(field, {}).get(value, ()))


def refinement_matches(criteria, tags, title, visual):
    """Require evidence on each chosen attribute rather than padding the matches."""
    for field, value in criteria.items():
        facet = facet_for(field, value)
        labels = tags.get(facet, ())
        seen = getattr(visual, facet, "")
        compatible = refinement_values(field, value)
        if field == "color" and seen and not compatible_color(value, seen):
            return False
        if seen in compatible or any(name in labels for name in compatible):
            continue
        if labels or (seen and field == "color") or not any(
                re.search(REFINEMENTS[field].get(name, name), title) for name in compatible):
            return False
    return True


@dataclass(frozen=True)
class Appearance:
    color: str = ""
    shape: str = ""
    pattern: str = ""

    @property
    def labels(self):
        return tuple(filter(None, (self.color + "色" if self.color else "", self.shape, self.pattern)))


def focus_order(objects):
    """Give the strongest visual subject the first result and the largest search budget."""
    def prominence(obj):
        x0, y0, x1, y1 = obj["box"]
        area = ((x1 - x0) * (y1 - y0)) ** .5 / 1000
        distance = abs(x0 + x1 - 1000) / 2000 + abs(y0 + y1 - 1000) / 2000
        return area * (1 - .50 * distance)

    if not objects:
        return []
    ranked = sorted(objects, key=lambda obj: -prominence(obj))
    return [{**obj, "primary": index == 0} for index, obj in enumerate(ranked)]


def catalog_subject(image, role):
    """Isolate the largest product on a plain listing background, excluding captions."""
    import cv2
    import numpy as np

    if role not in PLATES:
        return vision.trim(image)
    small = image.copy()
    small.thumbnail((340, 340))
    rgb = np.asarray(small, dtype=np.int16)
    height, width = rgb.shape[:2]
    if min(width, height) < 32:
        return image
    band = max(2, min(width, height) // 15)
    corners = np.concatenate((rgb[:band, :band].reshape(-1, 3), rgb[:band, -band:].reshape(-1, 3),
                              rgb[-band:, :band].reshape(-1, 3), rgb[-band:, -band:].reshape(-1, 3)))
    white = np.median(corners, axis=0)
    if min(white) < 222 or max(white) - min(white) > 16:
        return image
    mask = (np.max(np.abs(rgb - white), axis=2) > 25).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = [shape for shape in contours if cv2.contourArea(shape) >= width * height * .055]
    if not contours:
        return vision.trim(image)
    largest = max(contours, key=cv2.contourArea)
    x, y, w, h = cv2.boundingRect(largest)
    if min(w, h) < 26:
        return vision.trim(image)
    sx, sy = image.width / width, image.height / height
    return image.crop((round(x*sx), round(y*sy), round((x+w)*sx), round((y+h)*sy)))


def plate_profile(image, shape="", *, catalog=False, role="plate"):
    from PIL import Image
    import numpy as np
    import cv2

    subject = catalog_subject(image, role) if catalog else image
    rgb = np.asarray(subject.resize((176, 176), Image.Resampling.LANCZOS))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    y, x = np.mgrid[-1:1:176j, -1:1:176j].astype(np.float32)
    r2 = x*x + y*y
    ring = (r2 >= .38) & (r2 <= .79)
    middle = (r2 > .09) & (r2 < .85)
    hue, saturation, light = hsv[ring].T
    warm = (hue >= 16) & (hue <= 43) & (saturation >= 29) & (light >= 72)
    rich = warm & (saturation >= 96)
    if rich.mean() >= .46:
        color = "金"
    elif warm.mean() >= .54 and np.median(saturation[warm]) >= 40:
        color = "香槟金"
    else:
        chroma = (saturation >= 48) & (light >= 63)
        palette = ((0, 7, "红"), (7, 16, "橙"), (43, 91, "绿"),
                   (91, 127, "蓝"), (127, 162, "紫"), (162, 180, "红"))
        color = next((name for start, end, name in palette if ((hue >= start) & (hue < end) & chroma).mean() >= .45), "")
        if not color and (~chroma).mean() >= .58:
            level = float(np.median(light[~chroma]))
            outside = float(np.median(hsv[r2 > 1.35, 2]))
            pale = level >= 157 and level >= outside*.90 and np.median(saturation[~chroma]) < 21
            color = "黑" if level < 62 else "深灰" if level < 123 else "白" if pale or level > 207 else "灰"

    # The strong gradient in a sunburst finish crosses the rays in most sectors.
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1)
    radius = np.sqrt(r2) + 1e-6
    normal = np.abs(gx*x + gy*y) / radius
    tangent = np.abs(-gx*y + gy*x) / radius
    angle = (np.arctan2(y, x) + np.pi) / (np.pi / 6)
    ratios = []
    for sector in range(12):
        pixels = ring & (angle >= sector) & (angle < sector + 1)
        ratios.append((np.median(tangent[pixels]) + 2) / (np.median(normal[pixels]) + 2))
    radial = np.median(ratios) >= 1.27 and sum(ratio >= 1.14 for ratio in ratios) >= 8 and np.median(tangent[ring]) >= 6
    detail = np.abs(gray - cv2.GaussianBlur(gray, (0, 0), 1.35))
    coarse = np.percentile(detail[ring], 70)
    pattern = "放射纹" if radial else "斑点纹" if color in DARK and coarse >= 5.2 else ""

    if not shape:
        ratio = subject.width / max(1, subject.height)
        if .79 <= ratio <= 1.42:
            # Check for a rim against the corner background before treating a square crop as a round plate.
            corners = r2 > 1.35
            background = np.median(rgb[corners], axis=0)
            separation = np.linalg.norm(rgb.astype(np.float32) - background, axis=2)
            if ((separation[middle] > 24).mean() >= .55 and (separation[corners] <= 28).mean() >= .56) or radial:
                shape = "近圆形"
        elif ratio > 2.2 and role == "tray":
            shape = "长方形"
    return Appearance(color, shape, pattern), subject


def isolated_rim(image):
    """Compare the visible plate surface without the center food or surrounding table."""
    from PIL import Image
    import numpy as np

    rgb = np.asarray(image.resize((192, 192), Image.Resampling.LANCZOS))
    y, x = np.ogrid[-1:1:192j, -1:1:192j]
    r2 = x*x + y*y
    mean = np.median(rgb[(r2 > .44) & (r2 < .72)], axis=0)
    pixels = np.where((r2 <= .91)[..., None],
                      np.where((r2 >= .31)[..., None], rgb, mean), 255)
    return Image.fromarray(pixels.astype(np.uint8))


@lru_cache(maxsize=420)
def catalog_plate(path, modified, role):
    from PIL import Image

    try:
        with Image.open(path) as opened:
            return plate_profile(vision.rgb_image(opened), catalog=True, role=role)[0]
    except (OSError, ValueError, Image.DecompressionBombError):
        return Appearance()


def compatible_color(first, second):
    return first == second or any(first in group and second in group for group in RELATED_COLORS)


def text_conflict(title, role, look, divided=False, *, catalog=False):
    if not catalog and DECORATION.search(title):
        return True
    if role in {"plate", "share"} and not catalog:
        if NON_SERVING.search(title) or (not divided and DIVIDED.search(title)):
            return True
        if "托盘" in title and not DINNERWARE.search(title):
            return True
        if look.pattern == "斑点纹" and re.search(r"编织纹|藤编|木纹", title):
            return True
    if role in PLATES:
        if look.shape in ROUND and ANGLES_IN_TITLE.search(title) and not ROUND_IN_TITLE.search(title):
            return True
        if look.shape in ANGULAR and ROUND_IN_TITLE.search(title) and not ANGLES_IN_TITLE.search(title):
            return True
    return False


def conflicts(reference, candidate):
    mismatches = []
    if reference.color and candidate.color and not compatible_color(reference.color, candidate.color):
        mismatches.append("色调")
    if (reference.shape in ROUND and candidate.shape in ANGULAR) or (
            reference.shape in ANGULAR and candidate.shape in ROUND):
        mismatches.append("器型")
    return mismatches
