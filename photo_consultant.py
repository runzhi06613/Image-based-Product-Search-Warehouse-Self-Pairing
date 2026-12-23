"""Verified candidate scope, photo focus, and customer-facing pairing details."""

from collections import Counter
from decimal import Decimal, InvalidOperation
import json
from functools import lru_cache
from pathlib import Path
import re
import unicodedata

import boards
import catalog_review
import database as store


SKILLS = Path(__file__).resolve().parent / "data" / "styling-experts"
if not SKILLS.is_dir():
    SKILLS = Path(__file__).resolve().parent / "examples" / "styling-experts"
MAX_SKUS = 200
CURRENCIES = {"CNY": "元", "USD": "美元", "JPY": "日元"}
BUDGET = re.compile(r"预算(?:上限|每套|一套)?[\s:：约在不超过以内]*([¥￥$]?)\s*([\d,]+(?:\.\d{1,2})?)\s*(人民币|美金|美元|日元|元|USD|JPY|CNY)?", re.I)
COMMERCIAL = {"可叠放(省空间)": "可叠放", "可进洗碗机": "可进洗碗机", "耐摔/轻量化": "耐摔/轻量化"}
CORE = ("share", "plate", "noodle", "soup", "tray")
PAIR = ("bowl", "rice", "side", "cup", "water")
WESTERN = re.compile(r"西餐|牛排|法餐|意餐|西式|bistro|brasserie|steak", re.I)
CHINESE = re.compile(r"中[餐式国]|杭帮|江南|家常菜|小笼|蒸点|点心|筷子|筷架|dim sum|chinese", re.I)
SHARING = re.compile(r"杭帮|江南|家常|中[餐式]|分享|合餐|围桌|聚餐|包厢|共享", re.I)
DIM_SUM = re.compile(r"点心|小笼|蒸点|dim sum", re.I)
CAFE = re.compile(r"咖啡馆|咖啡店|咖啡厅|烘焙|下午茶|cafe|café|coffee", re.I)
BUFFET = re.compile(r"自助餐|自助式|\bbuffet\b", re.I)
BUFFET_ROLES = ("plate", "share", "tray", "bowl", "side")
OTHER_CUISINES = re.compile(r"日料|日式|居酒屋|寿司|韩餐|韩式|泰餐|泰式|越南菜|墨西哥|mexican|japanese|thai|korean", re.I)
FOOD = {"cup": "茶饮单独上桌", "water": "饮品单独上桌", "bowl": "便于分取共享菜",
        "rice": "便于个人分饭", "soup": "承接汤羹和带汁菜品", "noodle": "承接面条和汤汁",
        "share": "供多人夹取共享菜", "plate": "承接主菜并留出摆盘空间", "tray": "用于集中端送",
        "side": "分开前菜或点心", "sauce": "每位客人独立取用蘸料", "spoon": "供汤羹取用",
        "sticks": "供每位客人分餐夹取", "fork": "供客人叉取菜品", "knife": "用于切分主菜",
        "rest": "给筷子留独立落点"}


def sku_key(value):
    return unicodedata.normalize("NFKC", value or "").strip().casefold()


def real_sku(value):
    return not catalog_review.sku_issue(value)


def money(value):
    if value is None or value == "":
        return None
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise store.Problem("请填写有效的金额，最多保留两位小数。", 422)
    try:
        parsed = Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation:
        parsed = Decimal(-1)
    if not parsed.is_finite() or not 0 <= parsed <= 1_000_000 or parsed.as_tuple().exponent < -2:
        raise store.Problem("请填写 0 至 100 万之间的金额，最多保留两位小数。", 422)
    return int(parsed * 100)


def read_options(raw, requirements):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise store.Problem("看图配套的筛选条件有误。", 422)
    lines = raw.get("skuList", "")
    if not isinstance(lines, str) or len(lines) > 8000:
        raise store.Problem("候选货号列表过长。", 422)
    codes = {}
    for entry in filter(None, (entry.strip() for entry in re.split(r"[,，;；\r\n]+", lines))):
        label, equals, price = entry.partition("=")
        key = sku_key(label)
        if not real_sku(label) or len(key) > 72 or (equals and not price.strip()):
            raise store.Problem("请按行填写有效的仓库货号，也可以填写「货号=单件报价」。", 422)
        amount = money(price) if equals else None
        if key in codes and codes[key] is not None and amount not in (None, codes[key]):
            raise store.Problem(f"货号 {label.strip()} 有不同报价，请保留一个。", 422)
        if key not in codes or amount is not None:
            codes[key] = amount
    if len(codes) > MAX_SKUS:
        raise store.Problem(f"每次最多限定 {MAX_SKUS} 个候选货号。", 422)
    currency = raw.get("currency", "CNY")
    if not isinstance(currency, str) or currency not in CURRENCIES:
        raise store.Problem("请选择整套预算和报价所用的币种。", 422)
    budget = money(raw.get("budget"))
    if budget is None:
        for match in BUDGET.finditer(requirements):
            symbol, amount, unit = match.groups()
            text_currency = {"$": "USD", "美元": "USD", "美金": "USD", "USD": "USD", "JPY": "JPY", "日元": "JPY",
                             "CNY": "CNY", "元": "CNY", "人民币": "CNY"}.get((unit or symbol).upper(), currency)
            if any(price is not None for price in codes.values()) and text_currency != currency:
                raise store.Problem("文字预算与候选报价的币种不一致，请用同一币种。", 422)
            budget, currency = money(amount), text_currency
    return {"codes": codes, "currency": currency, "budget": budget,
            "commercial": not bool(re.search(r"家用|家庭自用|home use", requirements, re.I))}


def read_focus(raw):
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise store.Problem("圈选范围有误，请重新框选。", 422)
    attachment, role, box = raw.get("attachment"), raw.get("role", ""), raw.get("box")
    if (not isinstance(attachment, str) or not re.fullmatch(r"[0-9a-f]{32}", attachment)
            or not isinstance(role, str) or (role and role not in set(boards.ROLES) - {"extra", "accent"})
            or not isinstance(box, list) or len(box) != 4
            or any(type(value) is not int or not 0 <= value <= 1000 for value in box)
            or box[2] - box[0] < 40 or box[3] - box[1] < 40):
        raise store.Problem("圈选范围太小或不完整，请重新框选餐具。", 422)
    return {"attachment": attachment, "role": role, "box": box}


def overlap(box, other):
    width = max(0, min(box[2], other[2]) - max(box[0], other[0]))
    height = max(0, min(box[3], other[3]) - max(box[1], other[1]))
    common = width * height
    return common / ((box[2] - box[0]) * (box[3] - box[1]) + (other[2] - other[0]) * (other[3] - other[1]) - common)


def focus_query(focus, observed):
    eligible = [obj for obj in (observed or {}).get("objects", []) if not focus["role"] or obj["role"] == focus["role"]]
    hit = max(eligible, key=lambda obj: overlap(focus["box"], obj["box"]), default=None)
    if hit and overlap(focus["box"], hit["box"]) < 0.08:
        hit = None
    pieces = (observed or {}).get("pieces", [])
    role = focus["role"] or (hit and hit["role"]) or (
        pieces[0]["role"] if len(pieces) == 1 and observed.get("scene") == "餐具特写" else "")
    if not role:
        raise store.Problem("这块区域的品类还无法确认，请在框选时指定盘、碗或其他品类。", 422)
    return {"color": "", "shape": "", "pattern": [], "form": [], **(hit or {}),
            "role": role, "box": focus["box"], "evidence": "客户圈选的餐具区域", "focused": True}


@lru_cache(maxsize=1)
def case_methods():
    records = {}
    for skill in sorted(SKILLS.glob("*/pairing.json")):
        record = json.loads(skill.read_text(encoding="utf-8"))
        record["method"] = (skill.parent / "work.md").read_text(encoding="utf-8")
        records[record["id"]] = record
    return records


def method_for(brief, visual, reference):
    text = " ".join([brief, *((visual or {}).get("rooms") or []),
                     *(item["label"] for item in (visual or {}).get("menu", [])[:16])])
    chosen = reference
    if not chosen and re.search(r"杭帮|合餐|共享", brief, re.I):
        chosen = "sharing-table"
    if not chosen and DIM_SUM.search(brief):
        chosen = "dim-sum-table"
    if not chosen and not any(pattern.search(brief) for pattern in (WESTERN, OTHER_CUISINES, CAFE)):
        if DIM_SUM.search(text):
            chosen = "dim-sum-table"
        elif SHARING.search(text) and CHINESE.search(text):
            chosen = "sharing-table"
    return case_methods().get(chosen)


def use_cases(brief, visual, requested, excluded, pinned, method, narrowly_requested=False, interpreted=()):
    observed = [item["role"] for item in (visual or {}).get("pieces", [])]
    menu = (visual or {}).get("menu_roles", [])
    focus = (visual or {}).get("focusRole")
    if narrowly_requested:
        service = []
        observed = []
        menu = []
    elif BUFFET.search(brief) and not menu and not observed:
        service = BUFFET_ROLES
    elif method:
        service = method["roles"]
    elif CAFE.search(brief):
        service = ["cup", "side", "spoon"]
    elif WESTERN.search(brief):
        service = ["plate", "side", "fork", "knife", "water"]
    elif OTHER_CUISINES.search(brief) and (menu or observed):
        service = []
    elif CHINESE.search(brief):
        service = ["share", "plate", "rice", "sauce", "sticks"]
    elif menu or len(observed) >= 3:
        service = []
    elif any(role in ("cup", "water", "spoon") for role in observed):
        service = ["cup" if "water" not in observed else "water", "side", "spoon"]
    else:
        service = list(interpreted) or ["plate", "share", "bowl", "side"]
    order = [focus, *pinned, *(role for role in boards.PIECES if role in requested), *menu, *observed, *service]
    return [role for role in dict.fromkeys(order) if role in boards.ROLES and (role not in excluded or role in pinned)]


def candidate_rows(entries, config):
    real = [item for item in entries if real_sku(item["sku"]) and (item["stock"] is None or item["stock"] > 0)]
    available = Counter(sku_key(item["sku"]) for item in real)
    notes = []
    if config["codes"]:
        matched = [item for item in real if sku_key(item["sku"]) in config["codes"]]
        unknown = [key for key in config["codes"] if key not in available]
        if unknown:
            notes.append("当前仓库范围内无可用规格的候选货号：" + "、".join(unknown[:8]) + ("等" if len(unknown) > 8 else "。"))
        real = matched
    ambiguous = any(price is not None and available[key] > 1 for key, price in config["codes"].items())
    if ambiguous:
        notes.append("部分报价货号对应多个仓库规格，需确认规格后核价。")
    for item in real:
        key = sku_key(item["sku"])
        item["quote"] = config["codes"].get(key) if available[key] == 1 else None
    return real, notes


def documented_features(connection):
    rows = connection.execute("""SELECT product_id,label,source FROM product_tags
        WHERE facet='function' AND (source LIKE '人工%' OR source LIKE '供应商%' OR source LIKE '图册明确%')""")
    records = {}
    for row in rows:
        if row["label"] in COMMERCIAL:
            records.setdefault(row["product_id"], []).append(COMMERCIAL[row["label"]])
    return records


def compatible(role, item):
    if role == "rest":
        return "筷架" in item["tags"].get("kind", ()) or bool(re.search(r"筷(?:子)?[架托]", item["title"]))
    if role == "sauce":
        return bool(re.search(r"味[碟皿盘]|蘸|调料|调味|酱[碟油]|佐料|料碟|醋碟|醋皿", item["title"]))
    return True


def visual_breakdown(visual):
    if not visual or visual["scene"] == "菜单":
        return []
    def clean(text):
        return re.sub(r"[。！？!?；;]+", "，", str(text)).strip(" ，")
    rooms = visual.get("roomProfiles", [])
    styles = list(dict.fromkeys(s for room in rooms for s in room.get("style", [])))[:2]
    pieces = visual.get("pieces", [])
    palette = "、".join(visual.get("palette", [])[:4])
    patterns = list(dict.fromkeys(pattern for piece in pieces for pattern in piece.get("pattern", [])))[:3]
    traits = visual.get("traits") or {}
    style = ("、".join(styles) or traits.get("style") or
             "，".join(f"{piece['shape']}{boards.ROLES[piece['role']][0]}" for piece in pieces[:3] if piece.get("shape")))
    texture = traits.get("texture") or ("可见" + "、".join(patterns) if patterns else "表面纹理和材质从照片中较难辨认")
    scene = traits.get("atmosphere") or (rooms[0].get("observed") if rooms else "") or visual["summary"]
    return [f"{label} · {clean(value)[:150]}。" for label, value in (
        ("风格", style or "按图中布置与器型取线索"), ("主色", palette or "图中主色还不明确"),
        ("质感", texture), ("氛围", scene)) if value]


def total(items):
    if not items or any(item["quote"] is None for item in items):
        return None
    return sum(item["quote"] for item in items)


def format_price(amount, currency):
    return f"{Decimal(amount) / 100:,.2f} {CURRENCIES[currency]}"


def quote_text(config, items, missing):
    price = total(items)
    budget, currency = config["budget"], config["currency"]
    if price is None:
        return "部分款式待核价，暂无法确认整套是否在预算内。" if budget is not None else "整套报价待确认。"
    if missing:
        return f"已配款合计 {format_price(price, currency)}，缺项待补采核价。"
    result = f"每套合计 {format_price(price, currency)}"
    if budget is not None:
        result += f" · {'预算内' if price <= budget else '超过预算'}"
    return result + "。"


def group(role, focus):
    if role == focus or role in CORE:
        return "核心主件"
    return "配套器皿" if role in PAIR else "细节补位"


def describe(choice, index, focus, shortages, method, budget_label, reduced):
    groups = {name: [] for name in ("核心主件", "配套器皿", "细节补位")}
    for item in choice["items"]:
        role = item["role"]
        notes = []
        if item.get("selectionReason"):
            notes.append(item["selectionReason"])
        elif item.get("basis") == "以此款配套":
            notes.append("保留已确认规格")
        elif item.get("basis") == "参考图匹配":
            notes.append("参考图与仓库实拍特征相近")
        if role in FOOD and not item.get("selectionReason"):
            notes.append(FOOD[role])
        if item.get("commercialFeatures") and not item.get("selectionReason"):
            notes.append("已记录" + "、".join(item["commercialFeatures"]))
        if item.get("representativePhoto"):
            notes.append("图册为系列代表图")
        if item.get("sizeNote") and not item.get("selectionReason"):
            notes.append(item["sizeNote"])
        groups[group(role, focus)].append(dict(role=role, name=item["role_label"], title=item["title"],
            photo=item["photo"], sku=item["sku"], dimensions=item["dimensions"], detail="，".join(notes),
            relation=item.get("pairingRelation", "")))
    for role, detail in shortages.items():
        groups[group(role, focus)].append(dict(role=role, name=boards.ROLES[role][0], missing=True, detail=detail))
    choice["sections"] = [{"name": name, "items": items} for name, items in groups.items()]
    choice["priceLabel"] = budget_label
    choice["label"] = "主方案" if index == 0 else "降本方案" if reduced else "平替方案"
    if method:
        choice["description"] = method["decision"]
    main = next((item for item in choice["items"] if item["role"] == focus), None)
    main = main or next((item for item in choice["items"] if item["role"] in CORE), choice["items"][0])
    if not choice.get("name"):
        choice["name"] = f"{main['title']}配套"
