"""Locate distinct tableware in a photo with a local Grounding DINO model."""

from collections import OrderedDict
from concurrent.futures import Future
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from threading import BoundedSemaphore, Lock

import product_visual_search as gallery

DATA = Path(__file__).resolve().parent / "data"
MODEL = "grounding-dino-tiny-uint8.onnx"
PROMPTS = "tableware-detection-prompts.json"
ACCESSORY_MODEL = "yolox_s.onnx"
EDGE = 800
MAX_OBJECTS = 12
DETECT = BoundedSemaphore(3)
MODEL_LOCK = Lock()
GROUNDING_LOCK = Lock()
CACHE_LOCK = Lock()
CACHE = OrderedDict()
IN_PROGRESS = {}
# Suppress duplicate boxes for the same physical object. Different sized stacked pieces
# and adjacent objects of the same type can remain independently selectable.
MIN_SCORE = .29

LABELS = {
    "plate": "餐盘", "share": "分享盘", "tray": "托盘", "side": "小碟", "sauce": "蘸料碟",
    "bowl": "碗", "rice": "饭碗", "soup": "汤碗", "noodle": "面碗", "cup": "杯子", "water": "水杯",
    "sticks": "筷子", "spoon": "勺子", "fork": "叉子", "knife": "餐刀", "rest": "筷架",
}


def available():
    return grounding_available() or (DATA / ACCESSORY_MODEL).is_file()


def grounding_available():
    return (DATA / MODEL).is_file() and (DATA / PROMPTS).is_file()


def model():
    with MODEL_LOCK:
        return _load_model()


@lru_cache(maxsize=1)
def _load_model():
    import numpy as np
    import onnxruntime

    prompts = json.loads((DATA / PROMPTS).read_text(encoding="utf-8"))
    ids = np.array([prompts["ids"]], dtype=np.int64)
    session = onnxruntime.SessionOptions()
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    session.intra_op_num_threads = min(cores, 4)
    session.inter_op_num_threads = 1
    session.enable_cpu_mem_arena = False
    session.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session.add_session_config_entry("session.inter_op.allow_spinning", "0")
    network = onnxruntime.InferenceSession(str(DATA / MODEL), sess_options=session, providers=["CPUExecutionProvider"])
    tokens = {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)}
    return network, tokens, prompts["groups"]


def accessory_model():
    with MODEL_LOCK:
        return _load_accessory_model()


@lru_cache(maxsize=1)
def _load_accessory_model():
    import numpy as np
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    network = onnxruntime.InferenceSession(str(DATA/ACCESSORY_MODEL),sess_options=options,providers=["CPUExecutionProvider"])
    grids,strides = [],[]
    for stride in (8,16,32):
        edge = 640//stride
        yy,xx = np.indices((edge,edge),dtype=np.float32)
        grids.append(np.stack((xx.ravel(),yy.ravel()),axis=1))
        strides.append(np.full(edge*edge,stride,dtype=np.float32))
    return network,np.concatenate(grids),np.concatenate(strides)[:,None]


def accessories(image):
    import numpy as np
    from PIL import Image

    roles = {40:"water", 41:"cup", 42:"fork", 43:"knife", 44:"spoon", 45:"bowl"}
    network, grid, strides = accessory_model()
    scale = 640/max(image.size)
    scaled = image.resize(tuple(round(value*scale) for value in image.size),Image.Resampling.BILINEAR)
    width,height = scaled.size
    pixels = np.full((640,640,3),114,dtype=np.float32)
    pixels[:height,:width] = np.asarray(scaled)[:,:,::-1]
    values = network.run(None,{"images":pixels.transpose(2,0,1)[None].copy()})[0][0]
    classes = values[:,5:].argmax(axis=1)
    confidence = values[:,4]*values[np.arange(len(values)),classes+5]
    found = []
    for index in np.flatnonzero(confidence>.27):
        role = roles.get(int(classes[index]))
        if not role:
            continue
        cx,cy = (values[index,:2]+grid[index])*strides[index]
        w,h = np.exp(np.clip(values[index,2:4],-8,8))*strides[index]
        dims = (width,height,width,height)
        box = [round(min(1,max(0,value/axis))*1000)
               for value,axis in zip((cx-w/2,cy-h/2,cx+w/2,cy+h/2),dims)]
        if gallery.valid_box(box):
            found.append({"role":role,"score":float(confidence[index]),"box":box,"shape":"","form":[],"pattern":[]})
    return found


def overlap(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = ix * iy
    first = (a[2] - a[0]) * (a[3] - a[1])
    second = (b[2] - b[0]) * (b[3] - b[1])
    return intersection / max(1, first + second - intersection)


def inside_fraction(box, outer):
    w = max(0,min(box[2],outer[2])-max(box[0],outer[0]))
    h = max(0,min(box[3],outer[3])-max(box[1],outer[1]))
    return w*h / max(1,(box[2]-box[0])*(box[3]-box[1]))


def distinct(objects, limit=MAX_OBJECTS):
    accepted = []
    for item in sorted(objects, key=lambda item: item["score"], reverse=True):
        if item["role"] in {"plate","bowl","side","sauce"} and item["score"] < .44 and any(
                old["role"] in {"plate","bowl","share"} and inside_fraction(item["box"],old["box"]) > .95
                for old in accepted):
            continue
        fits = all(overlap(item["box"], old["box"]) < (.59 if item["role"] == old["role"] else .73)
                   for old in accepted)
        if fits:
            accepted.append(item)
        if limit is not None and len(accepted) >= limit:
            break
    # Number detections spatially so numbers on the photo and in the results are stable.
    return sorted(accepted, key=lambda obj: (round((obj["box"][1]+obj["box"][3])/230),
                                              obj["box"][0], obj["box"][1]))


@lru_cache(maxsize=3)
def small_item_prompts(profile):
    import numpy as np

    _, tokens, groups = model()
    original = tokens["input_ids"][0]
    by_role = {phrase["role"]: phrase for phrase in groups if "role" in phrase}
    rectangle = next(phrase for phrase in groups if phrase.get("detail") == ["shape", "长方形"])
    dish = by_role["sauce"]
    phrases = {
        "cutlery": [by_role["sticks"], by_role["spoon"], by_role["fork"], by_role["knife"]],
        "spoons": [by_role["spoon"], by_role["sticks"]],
        "trays": [by_role["tray"], {**rectangle, "role": "tray"}, {**dish, "role": "tray", "start": dish["end"]-1}],
    }[profile]
    ids, selected = [original[0]], []
    for phrase in phrases:
        start, end = phrase["start"], phrase["end"]
        selected.append({"role": phrase["role"], "start": len(ids), "end": len(ids) + end - start})
        ids.extend(original[start:end + 1])
    ids.append(original[-1])
    ids = np.array([ids], dtype=np.int64)
    return {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)}, selected


def infer(image, minimum=MIN_SCORE, *, profile=""):
    import numpy as np
    from PIL import Image

    network, tokens, groups = model()
    if profile:
        tokens, groups = small_item_prompts(profile)
    resized = image.copy()
    resized.thumbnail((EDGE, EDGE), Image.Resampling.BILINEAR)
    width, height = resized.size
    if max(width,height) < EDGE:
        factor = EDGE / max(width,height)
        resized = resized.resize((round(width*factor),round(height*factor)), Image.Resampling.BILINEAR)
        width,height = resized.size
    rgb = np.asarray(resized, dtype=np.float32) / 255
    rgb = (rgb - np.array([.485,.456,.406], dtype=np.float32)) / np.array([.229,.224,.225], dtype=np.float32)
    pixels = np.zeros((1,3,EDGE,EDGE), np.float32)
    pixels[0,:,:height,:width] = rgb.transpose(2,0,1)
    mask = np.zeros((1,EDGE,EDGE),np.int64)
    mask[0,:height,:width] = 1
    # Other image stages can overlap, while this model's large allocations are bounded to one run.
    with GROUNDING_LOCK:
        logits, boxes = network.run(["logits", "pred_boxes"], {**tokens, "pixel_values": pixels, "pixel_mask": mask})
    probs = 1 / (1 + np.exp(-np.clip(logits[0], -30, 30)))
    # Each known phrase can have several wordpieces. Select the strongest phrase per box.
    scores = np.stack([probs[:, group["start"]:group["end"]].max(axis=1) for group in groups], axis=1)
    object_groups = [i for i,group in enumerate(groups) if not group.get("detail")]
    best = scores[:,object_groups].argmax(axis=1)
    result = []
    for index, group_index in enumerate(best):
        group_id = object_groups[group_index]
        score = float(scores[index,group_id])
        if score < minimum:
            continue
        group = groups[group_id]
        xc,yc,w,h = (float(value) for value in boxes[0,index])
        box = [round(1000*min(1,max(0,value))) for value in (xc-w/2,yc-h/2,xc+w/2,yc+h/2)]
        if not gallery.valid_box(box):
            continue
        details = []
        for phrase in (g for g in groups if g.get("detail") and group["role"] in g["roles"]):
            confidence = float(probs[index,phrase["start"]:phrase["end"]].min())
            if confidence >= .32 and confidence >= score*.66:
                details.append((confidence,phrase))
        shape = group.get("shape", "")
        pattern, form = [], [value for field, value in group.get("base", []) if field == "form"]
        for _, phrase in sorted(details, key=lambda entry: -entry[0]):
            field, value = phrase["detail"]
            if field == "shape" and not shape:
                shape = value
            if field == "pattern":
                pattern.append(value)
            if field == "form":
                form.append(value)
        result.append(dict(role=group["role"], score=round(score,4), box=box,
                           shape=shape, pattern=list(dict.fromkeys(pattern))[:2], form=list(dict.fromkeys(form))[:2]))
    return result


def slices(image, objects):
    if not objects and image.width / image.height > 1.75:
        return []
    main = max(objects, key=lambda obj: (obj["box"][2]-obj["box"][0])*(obj["box"][3]-obj["box"][1]), default=None)
    if main and (main["box"][2]-main["box"][0])*(main["box"][3]-main["box"][1]) >= 130_000:
        left, top, right, bottom = main["box"]
        # Search around a prominent dish for glasses and utensils near the margins.
        vertical = (0, 0, max(290,left+80), 1000) if left >= 1000-right else (min(710,right-80),0,1000,1000)
        horizontal = (0,0,1000,max(260,top+80)) if top >= 1000-bottom else (0,min(740,bottom-80),1000,1000)
        regions = []
        if max(left,1000-right) >= 70:
            regions.append(vertical)
        if max(top,1000-bottom) >= 65:
            regions.append(horizontal)
        return regions
    if not objects:
        return [(0,0,630,1000),(370,0,1000,1000)] if image.width >= image.height else [
            (0,0,1000,630),(0,370,1000,1000)]
    return []


def translate(box, window):
    x0,y0,x1,y1 = window
    return [round(x0+box[0]*(x1-x0)/1000),round(y0+box[1]*(y1-y0)/1000),
            round(x0+box[2]*(x1-x0)/1000),round(y0+box[3]*(y1-y0)/1000)]


def area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def edge_cut(box, window):
    return any((box[i] <= 19 if i < 2 else box[i] >= 981) and window[i] != (0 if i < 2 else 1000)
               for i in range(4))


def aspect(box, image):
    width = (box[2] - box[0]) * image.width
    height = (box[3] - box[1]) * image.height
    return max(width, height) / min(width, height)


def rest_candidates(image, utensil, main):
    """Find a horizontal metallic rest protruding across an upright utensil."""
    try:
        import cv2
    except ImportError:
        return []
    import numpy as np

    x0, y0, x1, y1 = utensil["box"]
    length = y1 - y0
    visible_edge = x0 < 15 or x1 > 985
    if (x1 - x0) * image.width > length * image.height * 1.18:
        return []
    thumbnail = image.copy()
    thumbnail.thumbnail((720, 720))
    width, height = thumbnail.size
    hue, saturation, light = cv2.split(cv2.cvtColor(np.asarray(thumbnail), cv2.COLOR_RGB2HSV))
    mask = ((hue >= 8) & (hue <= 38) & (saturation > 37) & (light > 47)).astype(np.uint8)
    if main:
        left, top, right, bottom = [round(value * (width if i % 2 == 0 else height) / 1000)
                                    for i, value in enumerate(main["box"])]
        cv2.ellipse(mask, ((left + right)//2, (top + bottom)//2), ((right - left)//2, (bottom - top)//2),
                    0, 0, 360, 0, -1)
    left_pad = 55 if visible_edge and length < 180 else 155
    window = [max(0, x0-left_pad), max(0, y0+round(length*.08)),
              min(1000, x1+left_pad), min(1000, y0+min(245, max(92, round(length*.34))))]
    left, top, right, bottom = [round(value * (width if i % 2 == 0 else height) / 1000)
                                for i, value in enumerate(window)]
    min_width = max(18, round(width * (.05 if visible_edge and length < 180 else 1.10*(x1-x0)/1000)))
    band = mask[top:bottom, left:right]
    if band.shape[1] < min_width or band.shape[0] < 5:
        return []
    band = cv2.morphologyEx(band, cv2.MORPH_CLOSE, np.ones((2, max(5, width//26)), np.uint8))
    band = cv2.morphologyEx(band, cv2.MORPH_OPEN, np.ones((3, min_width), np.uint8))
    _, _, parts, _ = cv2.connectedComponentsWithStats(band)
    results = []
    for x, y, w, h, pixels in parts[1:]:
        if h < 4 or h > w*.5 or pixels < w*h*.22:
            continue
        if w == band.shape[1] and not visible_edge:
            continue
        box = [max(0, round((left+x)*1000/width)-4), max(0, round((top+y)*1000/height)-12),
               min(1000, round((left+x+w)*1000/width)+4), min(1000, round((top+y+h)*1000/height)+12)]
        if gallery.valid_box(box):
            results.append({"role": "rest", "box": box, "score": .51, "shape": "长条形",
                            "form": [], "pattern": [], "color": "金", "supplemental": True})
    return results


def small_items(image, objects):
    """Zoom into overlaps and margins to recover small objects missed at the full scale."""
    extras = []
    current = list(objects)
    big = max((item for item in objects if item["role"] in {"plate", "share", "tray"}),
              key=lambda obj: area(obj["box"]), default=None)
    if big and big["role"] == "plate" and sum(
            item["role"] in {"cup", "water", "bowl"} and inside_fraction(item["box"], big["box"]) > .93
            for item in objects) >= 2:
        current = [{**item, "role": "tray", "supplemental": True} if item is big else item for item in current]
    utensils = [item for item in objects if item["role"] in {"spoon", "knife", "fork"}]
    if grounding_available():
        if any(item["score"] < .58 for item in utensils):
            spoons = [item for item in infer(image, .59, profile="spoons") if item["role"] == "spoon"
                      and all(inside_fraction(item["box"], large["box"]) < .9
                              for large in objects if large["role"] in {"plate", "share", "tray"})]
            for found in distinct(spoons, limit=None):
                current = [old for old in current if old not in utensils or overlap(old["box"], found["box"]) < .58]
                extras.append({**found, "supplemental": True})
        elongated = [item for item in infer(image, .33, profile="cutlery")
                     if item["role"] in {"sticks", "fork", "knife", "spoon"}
                     and aspect(item["box"], image) >= (3.65 if item["role"] == "sticks" else 1.6)
                     and area(item["box"]) <= 115_000]
        for found in distinct(elongated, limit=None):
            if any(inside_fraction(found["box"], known["box"]) > .72
                   or overlap(found["box"], known["box"]) > .40 for known in [*current, *extras]):
                continue
            extras.append({**found, "supplemental": True})

        regions = slices(image, objects)
        if not regions and len(objects) > 1:
            regions = [(0, 0, 720, 1000), (280, 0, 1000, 1000)] if image.width >= image.height else [
                (0, 0, 1000, 720), (0, 280, 1000, 1000)]
        large_objects = [item for item in objects if area(item["box"]) > 120_000]
        for window in regions:
            if window[0] == 0 and window[1] == 0 and window[2] == 1000 and window[3] < 620:
                window = (0, 0, 1000, window[3] + 20)
            if (tile := gallery.crop(image, window)) is None:
                continue
            for item in infer(tile, .38, profile="trays"):
                if edge_cut(item["box"], window):
                    continue
                box = translate(item["box"], window)
                if (aspect(box, image) < 1.35 or any(inside_fraction(box, other["box"]) > .55 for other in large_objects)
                        or any(overlap(box, other["box"]) > .45 for other in [*current, *extras])):
                    continue
                extras.append({**item, "box": box, "shape": "长方形", "supplemental": True})

    for tool in [item for item in [*current, *extras] if item["role"] in {"spoon", "fork", "knife"}]:
        rests = rest_candidates(image, tool, big)
        if rests:
            extras.extend(rests)
            if tool["score"] < .38 and area(tool["box"]) < 15_000:
                current = [item for item in current if item is not tool]
    return distinct([*current, *extras], limit=None)


def detect(image, refine=True):
    open_set = infer(image) if grounding_available() else []
    accessory = accessories(image) if (DATA/ACCESSORY_MODEL).is_file() else []
    limit = None if refine == "small_items" else MAX_OBJECTS
    base = distinct([*open_set,*accessory], limit=limit)
    if not refine:
        return base
    additions = []
    for window in slices(image,base):
        if (tile := gallery.crop(image, window)) is None:
            continue
        additions_on_tile = accessories(tile) if (DATA/ACCESSORY_MODEL).is_file() else []
        if grounding_available() and not additions_on_tile and len(base)<3:
            additions_on_tile.extend(infer(tile,.32))
        for item in additions_on_tile:
            box = item["box"]
            if edge_cut(box, window):
                continue
            additions.append({**item, "box": translate(box,window)})
    objects = distinct([*base,*additions], limit=limit)
    return small_items(image, objects) if refine == "small_items" else objects


def color_of(tile, role):
    import numpy as np
    from PIL import Image

    if role in {"plate","share","side","sauce"}:
        # Sample inside the rim of a plated dish, where food colors are less dominant.
        preview = tile.resize((72,72),Image.Resampling.BILINEAR)
        yy,xx = np.ogrid[-1:1:72j,-1:1:72j]
        radius = xx*xx+yy*yy
        samples = np.asarray(preview)[(radius>.47)&(radius<.75)]
        tile = Image.fromarray(samples[:len(samples)//48*48].reshape((-1,48,3)))
    counts, _ = gallery.color_distribution(tile)
    palette = ("红", "橙", "黄", "绿", "绿", "绿", "蓝", "蓝", "蓝", "紫", "紫", "红", "黑", "灰", "灰", "白")
    index = int(np.argmax(counts))
    if counts[index] >= .44:
        return palette[index]
    return ""


def detail(image, item):
    tile = gallery.crop(image, item["box"])
    if tile is None:
        return item
    role = item["role"]
    color = item.get("color") or color_of(tile,role)
    shape = item["shape"]
    if not shape and role in ("plate","share","side","tray") and tile.width >= tile.height * 2.7:
        shape = "长条形"
    if not shape and role == "sticks":
        shape = "长条形"
    region = item["box"]
    horizontal = sum(region[::2])/2
    vertical = sum(region[1::2])/2
    position = ("左" if horizontal < 360 else "右" if horizontal > 640 else "中") + (
        "上" if vertical < 370 else "下" if vertical > 630 else "部" if 360 <= horizontal <= 640 else "侧")
    return {**item, "label": LABELS[role], "color": color, "shape": shape,
            "evidence": " · ".join(filter(None, (position, color and color+"色", shape, *item["pattern"], *item["form"])))}


def locate(raw, image=None, *, refine=True):
    if not available():
        return []
    key = (sha256(raw).digest(), refine, image.size if image is not None else None)
    with CACHE_LOCK:
        if key in CACHE:
            CACHE.move_to_end(key)
            return CACHE[key]
        job = IN_PROGRESS.get(key)
        first = job is None
        if first:
            job = IN_PROGRESS[key] = Future()
    if not first:
        return job.result()

    try:
        with DETECT:
            objects = _locate_objects(raw, image, refine)
        with CACHE_LOCK:
            CACHE[key] = objects
            if len(CACHE) > 24:
                CACHE.popitem(last=False)
        job.set_result(objects)
        return objects
    except BaseException as error:
        job.set_exception(error)
        raise
    finally:
        with CACHE_LOCK:
            del IN_PROGRESS[key]


def _locate_objects(raw, image, refine):
    if image is None:
        from PIL import Image
        with Image.open(BytesIO(raw)) as opened:
            if opened.width * opened.height > 48_000_000:
                return []
            image = gallery.rgb_image(opened)
    return [detail(image, obj) for obj in detect(image, refine)]
