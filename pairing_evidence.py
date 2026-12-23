"""Translate explicit styling requests into verifiable catalog preferences."""

from collections import Counter
import re

import boards
import catalog_knowledge as knowledge
import size_matching
from restaurant_references import affirmative_brief


PIRATE = re.compile(r"海盗|海賊|黑帆|\bpirates?\b", re.I)
PIRATE_DIRECTIONS = (
    {"name": "黑铁船舱", "palette": ["黑", "灰", "棕"], "reason": "黑灰主件呼应船舱与旧铁器的视觉色调。"},
    {"name": "旧木甲板", "palette": ["棕", "黑", "灰"], "reason": "深棕和仿木纹呼应甲板与木桶的质感。"},
    {"name": "深海黑帆", "palette": ["蓝", "黑", "棕"], "reason": "深蓝和黑棕表现海洋主题及醒目的主件。"},
)
PIRATE_PATTERNS = {"木纹", "石纹", "锤目纹", "条纹/刻线", "斑点纹"}
SHIP_SHAPE = re.compile(r"船[型形盘]|舟[型形盘]")
SPECIAL_DISPLAY = re.compile(r"船[型形盘]|舟[型形盘]|鱼盘|叶形|叶子盘|长条盘|带柄盘|托盘|公盘|网盘|网格盘|味付|调味盘|底[盘碟]|配件")
CORE_ROLES = ("plate", "share", "tray", "noodle", "soup")
COLOR_INTENT = {
    "黑": "黑帆及旧铁器色调", "灰": "风化石料及旧铁器色调",
    "棕": "船舱木材、甲板及木桶色调", "蓝": "海洋色调",
}
TEXTURE_INTENT = {
    "木纹": "甲板与木桶的仿木纹理", "石纹": "港口风化石材的纹理",
    "锤目纹": "旧金属表面的纹理", "条纹/刻线": "船板的线条层次", "斑点纹": "风化及旧饰面的视觉质感",
}
BUFFET_USES = {
    "plate": "供客人从自助餐台取餐并盛装主菜",
    "share": "用于自助餐台公共菜品展示与取用",
    "tray": "用于集中陈列、上菜和补菜",
    "bowl": "用于分取带汁菜品与小份配菜",
    "side": "用于单独盛放前菜和小吃",
    "sauce": "用于分装独立蘸料",
}

# The same catalog vocabulary drives selection and its customer-visible explanation.
LOOK_FIELDS = ("shape", "form", "pattern", "finish", "style", "function")
LOOK_WEIGHTS = {"shape": 8, "form": 10, "pattern": 12, "finish": 7, "style": 9, "function": 12}
LOOK_RULES = {"shape": knowledge.SHAPES, "form": knowledge.FORM, "pattern": knowledge.PATTERNS,
              "finish": knowledge.FINISHES, "style": knowledge.STYLES,
              "function": {"可叠放(省空间)": r"叠放|堆叠|摞放", "可进洗碗机": r"洗碗机",
                           "耐摔/轻量化": r"耐摔|防摔|抗摔|轻量", "防滑": r"防滑",
                           "防烫/隔热": r"防烫|隔热", "带手柄": r"有[耳柄把]|带[耳柄把]",
                           "分格": r"分格|分隔", "可进微波炉": r"微波炉", "耐高温/可进烤箱": r"耐高温|烤箱"}}
NEUTRAL = {"白", "米白", "灰", "黑", "透明", "银"}
ANCHOR_ROLES = ("plate", "share", "noodle", "soup", "tray", "rice", "bowl", "cup", "side")
# A functional relationship is made only when both positions actually occur in the result.
SERVES_WITH = {
    ("plate", "share"): "公共菜品陈列与个人分餐",
    ("plate", "tray"): "端送陈列与个人取餐",
    ("share", "tray"): "公共菜品展示与集中端送",
    ("plate", "side"): "前菜、小吃与主菜分开呈现",
    ("share", "bowl"): "共享菜与个人分取",
    ("share", "rice"): "公共菜品与个人主食",
    ("share", "sauce"): "共享菜品与独立调味",
    ("plate", "sauce"): "主菜与独立蘸料",
    ("plate", "bowl"): "主菜与带汁配菜分开盛放",
    ("plate", "rice"): "主菜与主食分开盛放",
    ("plate", "soup"): "主菜与汤羹分道",
    ("noodle", "sauce"): "面食与独立调味",
    ("noodle", "side"): "面食与小份配菜",
    ("noodle", "spoon"): "面食汤汁与取用餐具",
    ("soup", "spoon"): "汤羹的盛装与取用",
    ("bowl", "spoon"): "带汁配菜的盛装与取用",
    ("cup", "side"): "饮品与独立点心",
    ("cup", "spoon"): "杯饮与搅拌取用",
    ("water", "plate"): "独立饮品与主菜上桌",
    ("water", "cup"): "冷饮与桌边茶水分别使用",
    ("spoon", "rest"): "汤勺与独立落点",
    ("plate", "fork"): "主菜盛装与叉取",
    ("plate", "knife"): "主菜盛装与切分",
    ("plate", "sticks"): "个人取餐与夹取",
    ("bowl", "sticks"): "个人分餐与夹取",
    ("rice", "sticks"): "主食盛装与夹取",
    ("noodle", "sticks"): "面食盛装与夹取",
    ("share", "sticks"): "公共菜品与夹取",
    ("sticks", "rest"): "筷子使用与独立落点",
}


def empty_look():
    return {field: [] for field in LOOK_FIELDS}


def normalized_look(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {field: list(dict.fromkeys(value for value in raw.get(field, [])
                                      if isinstance(value, str) and value in knowledge.VALUES[field]))[:5]
            if isinstance(raw.get(field), list) else [] for field in LOOK_FIELDS}


def text_look(text):
    return {field: knowledge.matched(text, LOOK_RULES[field]) for field in LOOK_FIELDS}


def merge_looks(*looks):
    return {field: list(dict.fromkeys(value for look in looks for value in look.get(field, [])))
            for field in LOOK_FIELDS}


def item_labels(item, field):
    labels = item.get("tags", {}).get(field, [])
    if field == "shape" and item.get("shape"):
        return set(labels) | {item["shape"]}
    # Commercial capabilities need explicit source records. A style or material
    # category alone cannot establish dishwasher, stacking or impact performance.
    if field == "function":
        return set(item.get("documentedFunctions", []))
    return set(labels)


def matched_look(item, look):
    return {field: [value for value in look.get(field, []) if value in item_labels(item, field)]
            for field in LOOK_FIELDS if look.get(field)}


def look_score(matches):
    return sum(LOOK_WEIGHTS[field] * min(2, len(values)) for field, values in matches.items())


def observed_look(observed):
    return merge_looks({"shape": [observed["shape"]] if observed.get("shape") else [],
                        "pattern": observed.get("pattern", []), "form": observed.get("form", [])})


def photo_color(item):
    """Use the catalog primary label but recognize a contradictory pale photograph."""
    primary = item.get("color", "")
    if primary in {"黑", "灰", "棕", "蓝", "绿", "红", "紫"} and pale_surface(item):
        return ""
    return primary


def actual_color_match(item, wanted):
    if not wanted:
        return False
    # A secondary color (e.g. a thin blue rim) is not the predominant color.
    return photo_color(item) in wanted


def functional_relation(left_role, right_role):
    return SERVES_WITH.get((left_role, right_role)) or SERVES_WITH.get((right_role, left_role), "")


def compatibility(left, right, palette):
    """Return concrete shared features and a compatibility contribution for two selected wares."""
    points, reasons = 0, []
    a, b = photo_color(left), photo_color(right)
    if a and b and a == b:
        points += 8
        reasons.append(f"共同的{a}色")
    elif a and b and a in palette and b in palette:
        points += 5
        reasons.append(f"本方案的{a}、{b}主辅色")
    elif a and b and (a in NEUTRAL or b in NEUTRAL):
        points += 2
        neutral, accent = (a, b) if a in NEUTRAL else (b, a)
        reasons.append(f"{neutral}色与{accent}色的色调层次")
    elif a and b:
        points -= 5
    for field, weight in (("pattern", 5), ("finish", 3), ("style", 3)):
        common = sorted(item_labels(left, field) & item_labels(right, field))
        if common:
            points += weight
            reasons.append(f"共同的{'、'.join(common[:2])}")
    if left.get("warehouse") and left.get("warehouse") == right.get("warehouse") and left.get("series") == right.get("series"):
        points += 4
        reasons.append("同一图册系列")
    return points, reasons


def compatibility_score(item, other_items, palette):
    if not other_items:
        return 0
    return sum(compatibility(item, other, palette)[0] for other in other_items) / len(other_items)


def anchor_item(items, preferred=(), pinned=()):
    by_role = {item["role"]: item for item in items}
    return next((by_role[role] for role in (*preferred, *pinned, *ANCHOR_ROLES) if role in by_role), items[0])


FUNCTION_PARTNERS = {
    "spoon": ("soup", "noodle", "bowl", "rest", "cup"),
    "sticks": ("rest", "rice", "noodle", "share", "plate"),
    "rest": ("sticks", "spoon"), "sauce": ("share", "noodle", "plate"),
    "water": ("cup", "plate"), "cup": ("water", "side"),
    "rice": ("plate", "share"), "tray": ("share", "plate"),
}


def dishes_for_role(visual, role):
    """Use actual menu rows for both the vessel and the appropriate service utensils."""
    direct = [dish for dish in (visual or {}).get("menu", []) if dish.get("role") == role]
    other_roles = {
        "plate": ("rice",), "spoon": ("soup","noodle"),
        "sauce": ("share","side"), "sticks": ("share","noodle","rice","plate"),
        "rest": ("share","noodle","soup"), "tray": ("share","cup","water"),
        "fork": ("plate","side"), "knife": ("plate",),
    }.get(role, ())
    grouped = [dish for associated in other_roles for dish in (visual or {}).get("menu", []) if dish.get("role") == associated]
    if role in {"spoon","sticks","rest","tray","sauce","fork","knife"}:
        # Select an example of each actual food service position so a long list of dumplings cannot hide noodles and soups.
        examples = [next((dish for dish in grouped if dish.get("role")==associated),None) for associated in other_roles]
        grouped = [dish for dish in examples if dish] + grouped
    seen = set()
    result = []
    for dish in direct + grouped:
        if dish["label"] not in seen:
            seen.add(dish["label"])
            result.append(dish)
    return result


def pair_relations(items, palette, preferred=(), pinned=()):
    """Explain the actual combination, referencing actual companions and catalog features."""
    if not items:
        return {}, "", []
    anchor = anchor_item(items, preferred, pinned)
    links, cautions = {}, []
    for item in items:
        role = item["role"]
        others = [other for other in items if other["role"] != role]
        if not others:
            links[role] = "作为本轮指定位置的独立主件，后续配套可围绕其器型、色调和规格展开。"
            continue
        def partner_order(other):
            score, _ = compatibility(item, other, palette)
            order = FUNCTION_PARTNERS.get(role, ())
            service = len(order)-order.index(other["role"]) if other["role"] in order else 0
            return (service, bool(functional_relation(role, other["role"])), other is anchor, score)
        partner = max(others, key=partner_order)
        _, common = compatibility(item, partner, palette)
        name = f"{partner['role_label']}「{partner['title']}」"
        use = functional_relation(role, partner["role"])
        parts = [f"与{name}组成{use}的配套" if use else f"与{name}同处本套餐具组合"]
        if common:
            parts.append("以" + "、".join(common[:2]) + "形成视觉呼应")
        else:
            parts.append("现有色调或纹理缺少清晰的对应，整体协调性需要确认")
            cautions.append(item["role_label"] + "与" + partner["role_label"] + "的视觉关联较弱")
        if item is anchor:
            parts.insert(0, f"以{item['title']}为整套的配套基准")
        elif partner is not anchor:
            _, shared = compatibility(item, anchor, palette)
            if shared:
                parts.append(f"同时以{shared[0]}呼应基准{anchor['role_label']}「{anchor['title']}」")
        links[role] = "。".join(parts) + "。"
    main = f"以{anchor['role_label']}「{anchor['title']}」为核心"
    tones = actual_colors(items)
    if tones:
        main += "，实际配色以" + "、".join(tone + "色" for tone in tones) + "为主"
    companions = [item["role_label"] for item in items if item is not anchor]
    if companions:
        main += "，由" + "、".join(companions) + "补齐各自的用餐位置"
    visual_links = []
    for item in items:
        if item is anchor:
            continue
        _, shared = compatibility(anchor, item, palette)
        if shared:
            visual_links.append(item["role_label"] + "以" + shared[0] + "呼应主件")
    use_links = [functional_relation(anchor["role"], item["role"]) for item in items if item is not anchor]
    if visual_links:
        main += "。" + "，".join(visual_links[:2])
    if uses := list(dict.fromkeys(use for use in use_links if use)):
        main += "。形成" + "、".join(uses[:2]) + "的用餐分工"
    return links, main + "。", list(dict.fromkeys(cautions))


def theme_for(brief, latest=""):
    if latest and PIRATE.search(latest) and not PIRATE.search(affirmative_brief(latest)):
        return None
    if PIRATE.search(affirmative_brief(brief)):
        return {"name": "海盗风格", "directions": PIRATE_DIRECTIONS,
                "detail": "黑灰、旧木棕和深海蓝，优先使用木纹、石纹或刻线的视觉质感。共享展示盘可采用船型等主题器型。"}
    return None


def theme_match(item, theme, palette):
    if not theme:
        return 0, []
    color = item.get("color")
    patterns = sorted(PIRATE_PATTERNS & set(item.get("tags", {}).get("pattern", [])))
    colors = [entry for entry in palette if entry in COLOR_INTENT]
    if color in colors:
        priority = 3 if color == colors[0] else 2
    elif color in COLOR_INTENT:
        priority = 2
    else:
        priority = 1 if patterns else 0
    if pale_surface(item):
        priority = min(priority,1)
    return priority, patterns


def pale_surface(item):
    shade = item.get("catalogShade")
    return bool(shade and len(shade)==3 and min(shade)>=176 and max(shade)-min(shade)<=30)


def visual_quality(item):
    edge = item.get("sourceEdge")
    return 1 if not edge else 2 if edge >= 430 else 1 if edge >= 240 else 0


def actual_colors(items):
    counts = Counter(item.get("color") for item in items if item.get("color"))
    return [color for color, _ in counts.most_common(3)]


def roomy_preference(item, role, limits):
    if role not in limits:
        return 0, 0
    value = known_inches(item)
    if value is None:
        return 0, 0
    lower, upper = limits[role]
    return int(value >= lower - 1), int(lower <= value <= upper)


def dimensions(item):
    return item.get("facts") or item.get("dimensions") or ""


def known_inches(item):
    if "inch_ok" in item:
        return size_matching.primary_inches(item)
    value = dimensions(item)
    if match := re.match(r"(\d+(?:\.\d+)?)\s*英寸", value):
        return float(match[1])
    if (match := re.match(r"(\d+(?:\.\d+)?)(?:\s*×\s*\d+(?:\.\d+)?){0,3}\s*cm", value,re.I)):
        return float(match[1])/2.54
    return None


def buffet_preference(item, role):
    """Prefer a practical guest place setting and public-service vessels."""
    if role == "plate":
        if SPECIAL_DISPLAY.search(item["title"]):
            return 0
        if "actual_ok" in item:
            values = size_matching.catalog_dimensions(item)
        else:
            value = dimensions(item)
            match = re.search(r"(\d+(?:\.\d+)?(?:\s*×\s*\d+(?:\.\d+)?){1,3})\s*cm", value,re.I)
            values = tuple(float(x) for x in re.findall(r"\d+(?:\.\d+)?",match[1])) if match else ()
        if len(values) >= 3 or (len(values) == 2 and item.get("shape") in {"圆形", "正方形", "方形"}):
            if values[-1] > 5.5:
                return 0
        return 2 if item.get("shape") in {"圆形", "正方形", "方形", "椭圆形"} else 1
    if role in {"bowl", "side"}:
        value = known_inches(item)
        upper = 6.5 if role == "bowl" else 6.25
        if value is None or not 4 <= value <= upper:
            return 0
        if role == "bowl" and re.search(r"斜口|菜桶|酱料桶|杯形|高脚",item["title"]):
            return 1
        if role == "side" and re.search(r"高脚|带柄|异形深",item["title"]):
            return 1
        return 2
    return 0


def service_fit(item, role, limits):
    """Keep an inferred or ordinary serving role usable unless the customer supplies another specification."""
    if role == "plate" and SPECIAL_DISPLAY.search(item["title"]):
        return 0
    if role in ("bowl", "rice", "soup", "noodle") and re.search(r"配件|内胆|碗盖|仅盖|底座", item["title"]):
        return 0
    if role not in limits:
        return 1
    value = known_inches(item)
    if value is None:
        return 1
    lower, upper = limits[role]
    if lower <= value <= upper:
        return 3
    if lower * .85 <= value <= upper * 1.2:
        return 2
    return 0


def item_reason(item, *, rule, palette, theme, requested_colors, observed, visual, buffet,
                pinned=False, image_match=False, reference_number=None, roomy=False,
                roomy_limits=None, preferred_sizes=None, historical=False, explicit_look=None,
                target_look=None, image_observation=None, material=""):
    role = item["role"]
    color = item.get("color", "")
    tags = item.get("tags", {})
    colors = set(tags.get("color", [])) | {color}
    actual_size = dimensions(item)
    facts = []
    if image_observation:
        observed = image_observation
        reference_number = image_observation.get("reference", reference_number)
    if pinned:
        facts.append("沿用本轮已经指定或锁定的规格")
    elif image_match:
        source = f"参考图 {reference_number} " if reference_number else "参考图中的"
        attrs = []
        if observed.get("color") and observed["color"] in colors:
            attrs.append(observed["color"] + "色")
        shape = observed.get("shape")
        if shape and shape in {item.get("shape"), *tags.get("shape", [])}:
            attrs.append(shape)
        for facet in ("pattern", "form"):
            attrs.extend(sorted(set(observed.get(facet, [])) & set(tags.get(facet, []))))
        source_role = observed.get("sourceRole")
        visible_role = boards.ROLES[source_role][0] if source_role in boards.ROLES else item['role_label']
        if observed.get("catalogReview") and source_role in ("bowl", "plate", "cup"):
            visible_role = {"bowl":"餐碗", "plate":"餐盘", "cup":"杯具"}[source_role]
        facts.append(f"通过{source}{visible_role}区域与库内单品图的相似检索"
                     + (f"，相符特征为{'、'.join(attrs[:4])}" if attrs else ""))
        if source_role and source_role != role:
            facts.append(f"结合本轮文字或菜单，将这类参考器皿用于{item['role_label']}位置")
        if observed.get("catalogReview"):
            facts.append("参考单品的品类和色调已经过库内高相似实拍复核")
    elif observed:
        if observed.get("reference"):
            detail = "、".join(filter(None, (observed.get("appearanceColor") or observed.get("color"),observed.get("appearancePattern"),observed.get("shape"))))
            if detail:
                facts.append(f"以参考图 {observed['reference']} 的{detail}主件为配套目标")
        shared = []
        if observed.get("color") and observed["color"] in colors:
            shared.append(observed["color"] + "色")
        if observed.get("shape") and observed["shape"] in {item.get("shape"), *tags.get("shape", [])}:
            shared.append(observed["shape"])
        shared.extend(sorted(set(observed.get("pattern", [])) & set(tags.get("pattern", []))))
        if shared:
            facts.append("图册标签与参考餐具的" + "、".join(shared) + "相呼应")
        elif observed.get("color") or observed.get("shape") or observed.get("pattern"):
            facts.append("对应参考餐具的颜色、器型或纹路存在差异，需要确认外观是否可接受")
    if observed and not pinned:
        differences = []
        if observed.get("color") and color and observed["color"] not in colors:
            differences.append(f"参考色为{observed['color']}，仓库主色为{color}")
        if observed.get("shape") and item.get("shape") and observed["shape"] not in item_labels(item, "shape"):
            differences.append(f"参考器型为{observed['shape']}，仓库器型为{item['shape']}")
        if differences:
            facts.append("、".join(differences) + "，属于近似配套")

    explicitly_matched = [entry for entry in requested_colors if entry == photo_color(item)]
    if explicitly_matched and not pinned:
        facts.append("主色符合客户偏好的" + "、".join(value + "色" for value in explicitly_matched))
    elif requested_colors and not pinned and set(requested_colors) & colors:
        facts.append(f"包含客户偏好的{'、'.join(value+'色' for value in requested_colors if value in colors)}，图册主色为{color or '待核'}")
    elif requested_colors and color and not pinned:
        facts.append(f"优先色为{'、'.join(requested_colors)}，本款主色为{color}色，有色调差异")
    elif not theme and not pinned and (matched := [entry for entry in rule.get("prefer", []) if entry in colors]):
        facts.append("符合该餐具位置的" + "、".join(value + "色" for value in matched) + "偏好")
    if theme and not pinned:
        strength, patterns = theme_match(item, theme, palette)
        if pale_surface(item):
            facts.append(f"图册标签为{color or '待核'}色，原图色调采样偏浅，暗色主题的呼应有限")
        elif color in COLOR_INTENT:
            facts.append(f"{color}色呼应{COLOR_INTENT[color]}")
        if patterns:
            facts.append(f"{patterns[0]}呼应{TEXTURE_INTENT[patterns[0]]}")
        if role in {"share", "tray"} and SHIP_SHAPE.search(item["title"]):
            facts.append("船型轮廓呼应海盗船主题，适合作为公共餐台的展示主件")
        if not strength and not pale_surface(item):
            facts.append(f"{color + '色' if color else '现有色调'}与海盗主题的暗色、旧木质感呼应较弱")
    elif color and not explicitly_matched and not pinned and not observed:
        if color in palette:
            facts.append(f"{color}色属于本套搭配色系")
        else:
            facts.append(f"图册记录主色为{color}色")

    if not theme and color and not photo_color(item):
        facts.append("原图颜色采样偏浅，图册色系仍需结合实拍确认")

    if not pinned:
        explicit_matches = matched_look(item, explicit_look or {})
        matching = [value for values in explicit_matches.values() for value in values]
        if matching:
            facts.append("符合客户描述的" + "、".join(matching[:4]) + "特征（按图册标签）")
        missing = [value for field, values in (explicit_look or {}).items() for value in values
                   if value not in explicit_matches.get(field, [])]
        if missing:
            facts.append("图册暂无法确认所需的" + "、".join(missing[:3]) + "特征")
        planned = matched_look(item, target_look or {})
        matching_target = list(dict.fromkeys(value for values in planned.values() for value in values if value not in matching))
        if matching_target and not theme:
            facts.append("图册的" + "、".join(matching_target[:3]) + "标签符合本套设计方向")
        if not observed and visual and color and actual_color_match(item, visual.get("palette", [])):
            facts.append(f"{color}色呼应参考资料中的主色")
    if material:
        if item.get("material_group") == material or material in item.get("tags", {}).get("material", []):
            facts.append(f"仓库材质为{material}，符合指定用料")
        elif item.get("material_group"):
            facts.append(f"仓库材质为{item['material_group']}，须与指定用料核对")

    if item.get("sizeNote"):
        facts.append(item["sizeNote"].rstrip("。"))
    elif roomy and role in (roomy_limits or {}) and actual_size:
        present, ideal = roomy_preference(item, role, roomy_limits)
        if ideal:
            facts.append(f"{actual_size}符合偏大的主件规格")
        elif not present:
            facts.append(f"{actual_size}低于本轮偏大的主件规格，陈列气势有限")
        else:
            facts.append(f"选用{actual_size}的可用规格")
    elif actual_size:
        value = known_inches(item)
        limits = (preferred_sizes or {}).get(role)
        if limits and value is not None and limits[0] <= value <= limits[1]:
            facts.append(f"{actual_size}符合该用途的常用尺寸")
        else:
            facts.append(f"图册规格为{actual_size}")
            if limits and service_fit(item, role, preferred_sizes or {}) == 0:
                facts.append("与这一用餐位置的常用规格或器型有差异，建议核实实际盛装用途")

    menu = dishes_for_role(visual,role)
    if menu:
        numbers = list(dict.fromkeys(number for dish in menu for number in dish.get("sources", [])))
        source = "菜单（资料 " + "、".join(map(str, numbers[:3])) + "）" if numbers else "菜单"
        lead = "供取用或分装" if role in {"spoon","sticks","rest","tray","sauce","fork","knife"} else "承接"
        facts.append(f"按{source}的上菜用途，{lead}" + "、".join(dict.fromkeys(dish["label"] for dish in menu[:4])))
    elif buffet and role in BUFFET_USES:
        facts.append(BUFFET_USES[role])
        if role == "plate" and SPECIAL_DISPLAY.search(item["title"]):
            facts.append("造型偏展示，个人取餐的便利性仍需确认")
    else:
        from photo_consultant import FOOD
        if use := FOOD.get(role):
            facts.append(use)
    if review := item.get("photoReview"):
        if not review.get("usable") or review.get("quality",0)<2:
            facts.append(review.get("detail","仓库图片仍需确认"))
    if item.get("commercialFeatures"):
        facts.append("图册或人工记录" + "、".join(item["commercialFeatures"]))
    if historical:
        facts.insert(0, "按已选款复核")
    return "。".join(dict.fromkeys(facts)) + "。"
