"""Apply product evidence to matching, independent of generated prose."""

from collections import defaultdict
from io import BytesIO
import re

import boards
import catalog_knowledge as knowledge


GATHER = re.compile("搭配|配套|继续配|为基准|为基础|按.{0,18}配|围绕|保留|留下|锁定|沿用|用这个|用这款|用这只|就选|还用")
CHOSEN = re.compile("已选|选定|喜欢|看中|之前选|上次选|刚才|原来|这[款个只件套]|现有|当前|所选|保留|留下|沿用|锁定")
REPLACE = re.compile("改用|换[个成款掉]|不要这|不保留|解锁|重新选")
CERAMIC_SKU = r"[A-Za-z]\d{3}(?:-\d)?-[A-Za-z]-\d{3,6}(?:-\d{1,3})?"
SKU = re.compile(rf"(?<![A-Za-z0-9])({CERAMIC_SKU}|[A-Za-z]{{1,9}}\s*[- ]?\s*\d{{2,8}}(?:-\d{{1,6}}(?:\.\d+)?)?)(?![A-Za-z0-9])")
NUMERIC_SKU = re.compile(r"(?:货号|型号|款号|SKU)\s*[:：]?\s*(\d{3,9}(?:-\d+)?)", re.I)
SEPARATOR = re.compile(r"[，,。；;\n]+")
POSITIVE = re.compile(r"^\s*(?:(?:请|帮我|给我)\s*)*(?:我|客户|整套)?\s*"
                      r"(?:需要|想要|想用|要|必须用|只要|只选|都用|要用|用|搭配|选|配)?\s*"
                      r"(?:一套|三套|一组|三组|一款|几套)?\s*"
                      r"(骨瓷|强化瓷|陶瓷|粗陶|炻器|密胺|美耐皿|不锈钢|无铅玻璃|玻璃|竹木|聚碳酸酯)")
MATERIAL_NAMES = {
    "陶瓷": {"陶瓷", "骨瓷", "强化瓷", "粗陶/炻器"}, "密胺": {"密胺(仿瓷)"}, "美耐皿": {"密胺(仿瓷)"},
    "粗陶": {"粗陶/炻器"}, "炻器": {"粗陶/炻器"}, "不锈钢": {"304/316不锈钢", "不锈钢（钢号待核）"},
    "玻璃": {"玻璃", "无铅玻璃"}, "聚碳酸酯": {"PC聚碳酸酯"},
}
MATERIAL_LABEL = r"骨瓷|强化瓷|陶瓷|粗陶|炻器|密胺|美耐皿|三聚氰胺|铁制品|不锈钢|无铅玻璃|玻璃|竹木|聚碳酸酯"
MATERIAL_CONTEXT = re.compile(
    rf"(?:材质|材料)(?:为|是|要求|选用|使用|用|[:：])?\s*(?P<after>{MATERIAL_LABEL})"
    rf"|(?P<before>{MATERIAL_LABEL})(?:制的?|材质|材料|餐具|器皿)"
    rf"|(?:只要|只选|必须用|选用|采用|使用|改用|换成|换用|用)\s*(?P<chosen>{MATERIAL_LABEL})"
)
MATERIAL_GROUP = {"密胺": "密胺", "美耐皿": "密胺", "三聚氰胺": "密胺", "陶瓷": "陶瓷", "铁制品": "铁制品"}
ENGLISH_MATERIAL = {"melamine":"密胺", "ceramic":"陶瓷", "ceramics":"陶瓷", "porcelain":"陶瓷",
                    "bone china":"骨瓷", "stoneware":"炻器", "stainless steel":"不锈钢", "glass":"玻璃"}
ENGLISH_MATERIAL_PATTERN = re.compile(r"\b(" + "|".join(ENGLISH_MATERIAL) + r")\b", re.I)
INCOMPATIBLE_KINDS = {
    "plate": {"托盘", "餐盒", "餐具盖", "分格盘", "鱼盘"}, "share": {"托盘", "餐盒", "餐具盖", "分格盘"},
    "bowl": {"面碗", "汤碗"}, "rice": {"面碗", "汤碗"}, "soup": {"饭碗", "甜品碗"},
    "cup": {"冷饮杯", "酒杯", "汤杯"}, "water": {"咖啡杯", "茶杯", "汤杯"},
    "side": {"杯托"}, "sticks": {"筷架"},
}


def usable(role, item):
    tags = item.get("tags", {})
    kind = next(iter(tags.get("kind", ())), "")
    if role == "cup" and kind == "冷饮杯" and "有把手" in tags.get("form", ()):
        return boards.matches(role, item)
    return boards.matches(role, item) and kind not in INCOMPATIBLE_KINDS.get(role, ())


def explicit_material(latest, requirements):
    for line in [*SEPARATOR.split(latest), *reversed(SEPARATOR.split(requirements))]:
        if match := POSITIVE.search(line):
            label = match[1]
            return label, MATERIAL_NAMES.get(label, {label})
        matches = []
        for match in MATERIAL_CONTEXT.finditer(line):
            label = next(value for value in match.groupdict().values() if value)
            prefix = line[:match.start()]
            if re.search(r"(?:不|不要|不想|不用|不选|排除|避免|非|拒绝|不考虑)\s*$", prefix):
                continue
            if re.search(r"(?:参考|仿照|类似)\s*$", prefix) and not match.group("chosen"):
                continue
            priority = bool(match.group("chosen") or match.group("after"))
            matches.append((priority, match.start(), label))
        if matches:
            label = max(matches)[-1]
            return label, MATERIAL_NAMES.get(label, {label})
        for match in ENGLISH_MATERIAL_PATTERN.finditer(line):
            prefix, tail = line[:match.start()], line[match.end():]
            if re.search(r"\b(?:no|not|without|avoid|like|imitate|imitation)\s*$", prefix, re.I) or re.match(r"[- ](?:like|look|style)", tail, re.I):
                continue
            if re.search(r"\b(?:use|only|need|want|material|made of|all)\s*[: ]*\s*$", prefix, re.I) or re.match(r"\s+(?:tableware|dinnerware|plates?|bowls?|dishes?|cups?)\b", tail, re.I):
                label = ENGLISH_MATERIAL[match[0].lower()]
                return label, MATERIAL_NAMES.get(label, {label})
    return "", set()


def matches_material(item, label, detailed):
    if group := MATERIAL_GROUP.get(label):
        return item["material_group"] == group
    return not detailed or bool(detailed.intersection(item["tags"].get("material", ())))


def excluded_materials(requirements):
    denied = set()
    for clause in SEPARATOR.split(requirements):
        negative = re.search(r"不(?:要|用|选|考虑|想要)|排除|拒绝|避免", clause)
        if negative:
            for match in re.finditer(MATERIAL_LABEL, clause[negative.end():]):
                denied.add(match[0])
        else:
            label, _ = explicit_material(clause, clause)
            if label:
                denied.discard(label)
                group = MATERIAL_GROUP.get(label)
                if group:
                    denied = {value for value in denied if MATERIAL_GROUP.get(value) != group}
    return denied


def material_allowed(item, excluded):
    return not any(matches_material(item, label, MATERIAL_NAMES.get(label, {label})) for label in excluded)


def sku_family(known, requested):
    sku = knowledge.normalize_text(known or "")
    return (sku == requested or
            (sku.startswith(requested + "-") and bool(re.fullmatch(r"\d+(?:\.\d+)?", sku[len(requested) + 1:]))))


def typed_anchors(entries, text, roles):
    """Bind a named catalog family or series only to its expressly mentioned role."""
    if not text:
        return {}
    available = {item["series"] for item in entries}
    series_names = sorted(((knowledge.normalize_text(series.removesuffix("系列")), series) for series in available),
                          key=lambda option: (-len(option[0]), option[1]))
    anchors = {}
    for clause in SEPARATOR.split(text):
        role = roles(clause)
        if len(role) != 1 or re.search("不要|排除|不考虑", clause):
            continue
        role = next(iter(role))
        match = SKU.search(clause) or NUMERIC_SKU.search(clause)
        requested = knowledge.normalize_text(match[1]) if match else ""
        named = ""
        if GATHER.search(clause) or re.search("系列|为盘|为碗|为杯|作[盘碗碟杯]", clause):
            folded = knowledge.normalize_text(clause)
            named = next((series for key, series in series_names
                          if len(key) >= 3 and key in folded and any(
                              item["series"] == series and usable(role, item) for item in entries)), "")
        if requested or named:
            anchors[role] = (requested, named)
    return anchors


def anchor_match(item, anchor):
    sku, series = anchor
    return (not sku or sku_family(item.get("sku"), sku)) and (not series or item["series"] == series)


def retained_picks(latest, previous, entries, roles, named, pinned, removed):
    if not (GATHER.search(latest) and CHOSEN.search(latest)):
        return {}
    wanted = set()
    for phrase in SEPARATOR.split(latest):
        if CHOSEN.search(phrase) and not REPLACE.search(phrase):
            wanted.update(roles(phrase))
    if not wanted and not REPLACE.search(latest):
        unambiguous = set(previous) & {"plate", "share", "bowl", "cup", "side"}
        if len(previous) == 1 or len(unambiguous) == 1:
            wanted.update(unambiguous or previous)
        elif re.search(r"这套|这些|全部|[整全]套|都保留|保留所有", latest):
            wanted.update(previous)
    result = {}
    for role in wanted - set(pinned) - set(removed):
        item = entries.get(previous.get(role, ""))
        if item and boards.matches(role, item) and (role not in named or anchor_match(item, named[role])):
            result[role] = item["id"]
    return result


def catalog_role(item, tags):
    kind = next(iter(tags.get("kind", [])), "")
    known = {"面碗":"noodle", "汤碗":"soup", "饭碗":"rice", "托盘":"tray", "分享盘":"share", "鱼盘":"share",
             "长盘":"share", "茶杯":"cup", "咖啡杯":"cup", "冷饮杯":"water", "酒杯":"water", "筷子":"sticks",
             "汤勺":"spoon", "餐叉":"fork", "餐刀":"knife", "筷架":"rest"}
    return known.get(kind) or {"plates":"plate", "bowls":"bowl", "dishes":"side", "sauce":"sauce", "cups":"cup"}.get(item["category"], "")


def refine_single_product(connection, raw, observed, gallery, appearances):
    """Use high-similarity warehouse photos to resolve ambiguous isolated product detections."""
    if not gallery or not gallery.ready:
        return None
    import numpy as np
    from PIL import Image
    import product_visual_search as visual_search

    observed = observed or {}
    objects = observed.get("objects", [])
    boxes = [obj["box"] for obj in objects if visual_search.valid_box(obj.get("box"))]
    if len(boxes) > 1:
        largest = max(boxes, key=lambda box: (box[2]-box[0])*(box[3]-box[1]))
        for box in boxes:
            intersection = max(0,min(box[2],largest[2])-max(box[0],largest[0])) * max(0,min(box[3],largest[3])-max(box[1],largest[1]))
            if intersection < .9 * (box[2]-box[0])*(box[3]-box[1]):
                return None
    with Image.open(BytesIO(raw)) as original:
        if original.width*original.height > 48_000_000:
            return None
        photo = visual_search.rgb_image(original)
    small = photo.copy()
    small.thumbnail((180,180))
    pixels = np.asarray(small)
    if min(pixels.shape[:2]) < 5:
        return None
    border = np.concatenate((pixels[0], pixels[-1], pixels[:,0], pixels[:,-1]))
    isolated = float((border.min(axis=1) >= 232).mean()) >= .80
    if not isolated and (observed.get("scene") != "餐具特写" or len(boxes) != 1):
        return None
    box = [0,0,1000,1000] if isolated or not boxes else boxes[0]
    matches = gallery.search_image(photo, [{"role":"plate", "box":box}], None, limit=8)
    hits = matches[0]["matches"] if matches else []
    if not hits or hits[0]["similarity"] < .94:
        return None
    photos = [hit["photo"] for hit in hits if hit["similarity"] >= hits[0]["similarity"]-.025 and hit["similarity"] >= .92]
    marks = ",".join("?" for _ in photos)
    rows = [dict(row) for row in connection.execute(f"""SELECT p.id,p.title,p.category,p.subtype,p.shape,p.photo,p.series,p.warehouse
        FROM products p WHERE p.visible=1 AND p.photo IN ({marks}) AND EXISTS
        (SELECT 1 FROM recommendable_catalog_variants v JOIN variants spec ON spec.id=v.id WHERE spec.product_id=p.id)""", tuple(photos))
        if row["photo"] not in boards.SOURCE_ONLY]
    if not rows or not any(row["photo"] == hits[0]["photo"] for row in rows):
        return None
    tags = knowledge.index(connection, [row["id"] for row in rows])
    roles = {catalog_role(row, tags.get(row["id"], {})) for row in rows}
    if len(roles) != 1 or "" in roles:
        return None
    role = roles.pop()
    colors = {(tags.get(row["id"], {}).get("color") or [knowledge.shade_color(appearances.get(row["photo"], {}).get("shade"))])[0] for row in rows}
    colors.discard("")
    first = next(row for row in rows if row["photo"] == hits[0]["photo"])
    original_piece = (objects or observed.get("pieces", []) or [{}])[0]
    color = next(iter(colors)) if len(colors)==1 else original_piece.get("color", "")
    common = tags.get(first["id"], {})
    shape = first["shape"] if first["shape"] in knowledge.SHAPES else original_piece.get("shape", "")
    correction = {"originalRole":original_piece.get("role", ""), "originalColor":original_piece.get("color", ""),
                  "catalogRole":role, "catalogColor":color, "photo":first["photo"], "title":first["title"],
                  "similarity":hits[0]["similarity"]}
    label = {"bowl":"餐碗", "plate":"餐盘", "cup":"杯具"}.get(role, boards.ROLES[role][0])
    evidence_text = f"单品图与库内「{first['title']}」实拍高度相似，器型核对为{label}"
    if color:
        evidence_text += f"，图册色调标签为{color}色"
    obj = {"role":role, "label":label, "box":box, "shape":shape, "color":color,
           "pattern":common.get("pattern", []) or original_piece.get("pattern", []),
           "form":common.get("form", []) or original_piece.get("form", []), "evidence":evidence_text,
           "catalogReview":correction}
    piece = {field:obj[field] for field in ("role", "shape", "color", "pattern", "form", "catalogReview")}
    return {"scene":"餐具特写", "summary":evidence_text+"。", "palette":[color] if color else [],
            "pieces":[piece], "objects":[obj], "catalogReview":correction}


def image_ranks(gallery, queries, candidates, pdf_image):
    if not gallery or not gallery.ready or not queries:
        return {}, [], []
    pools = {role: {item["photo"] for item in items} for role, items in candidates.items()}
    signals = defaultdict(dict)
    by_photo = {role: {item["photo"]: item for item in reversed(items)} for role, items in candidates.items()}
    explanations, profiles = [], []
    for number, (path, page, objects) in enumerate(queries, 1):
        target = [obj for obj in objects if obj["role"] in pools]
        if not target:
            continue
        try:
            raw = pdf_image(path.read_bytes(), page) if page and pdf_image else path.read_bytes()
            constrained = {}
            for piece in target:
                if piece.get("focused"):
                    continue
                role = piece["role"]
                decisive = {"有把手", "分格"} & set(piece.get("form", []))
                verified = {item["photo"] for item in candidates[role]
                            if decisive and decisive <= set(item["tags"].get("form", ()))}
                if len(verified) >= 3:
                    constrained[role] = verified if role not in constrained else constrained[role] | verified
            results = gallery.search(raw, target, pools | constrained, limit=24)
        except (OSError, ValueError):
            continue
        local = defaultdict(dict)
        observations = defaultdict(dict)
        for result in results:
            role = result["role"]
            matches = result["matches"]
            if not matches:
                continue
            accepted = []
            for rank, hit in enumerate(matches):
                if hit["similarity"] < max(.46, matches[0]["similarity"] - .19):
                    continue
                item = by_photo[role][hit["photo"]]
                tags = item["tags"]
                attrs = {
                    field: set(result.get(field, [])) & set(tags.get(field, [])) for field in ("pattern", "form")
                }
                # Similarity drives the shortlist. Exact visible attributes disambiguate lookalikes.
                bonus = (len(attrs["pattern"]) * 8 + len(attrs["form"]) * 5
                         + 7 * (result["color"] in tags.get("color", []))
                         + 5 * (result["shape"] in tags.get("shape", [])))
                difference = hit["similarity"] - matches[0]["similarity"]
                if result.get("focused"):
                    points = 65 - .55 * rank + 115 * difference + .25 * bonus
                else:
                    points = 46 - .85 * rank + 20 * difference + bonus
                signals[role][hit["photo"]] = max(points, signals[role].get(hit["photo"], 0))
                if points > local[role].get(hit["photo"], 0):
                    local[role][hit["photo"]] = points
                    observations[role][hit["photo"]] = {
                        "color": result.get("color", ""), "shape": result.get("shape", ""),
                        "pattern": result.get("pattern", []), "form": result.get("form", []),
                        "reference": result.get("reference_no", number), "similarity": hit["similarity"],
                        "focused": bool(result.get("focused")), "evidence": result.get("evidence", ""),
                        "sourceRole": result.get("sourceRole", ""),
                        "catalogReview": result.get("catalogReview"),
                    }
                accepted.append((points, item, hit))
            if not accepted:
                continue
            ranked = sorted(accepted, key=lambda pair: -pair[0])
            explanations.append({
                "role": role, "evidence": result.get("evidence", ""),
                "reference_number": result.get("reference_no",number), "box": result.get("box", []),
                "focused": bool(result.get("focused")),
                "pattern": result.get("pattern", []), "form": result.get("form", []),
                "candidates": [{"product": item["product_id"], "photo": hit["photo"], "name": item["title"],
                                "warehouse": item["warehouse"], "series": item["series"]}
                               for _, item, hit in ranked[:3]],
            })
        if local:
            profiles.append({"number": target[0].get("reference_no",number), "matches":dict(local),
                             "observations":dict(observations),
                             "palette": list(dict.fromkeys(obj.get("color") for obj in target if obj.get("color")))})
    return dict(signals), explanations[:36], profiles
