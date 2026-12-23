"""Answer warehouse facts directly, independent of the recommendation model."""

import re
import unicodedata

import boards
import catalog_matching
import catalog_review
import database as store


IDENTIFIER = re.compile(r"(?<![\w-])[pP]\d{5}(?:-\d{2})?(?![\d-])", re.ASCII)
INTERNAL_CODE = re.compile(r"(?<![A-Z0-9-])(?:LI|RUN|ZHI)-(?:LI|HONG|BING)-\d{4,8}(?![A-Z0-9-])", re.I)
CATALOG_CODE = rf"{catalog_matching.CERAMIC_SKU}|(?:[A-Za-z]{{1,10}}[- ]?)?\d{{2,12}}(?:-\d{{1,7}}(?:\.\d+)?)?"
CODE_ONLY = re.compile(CATALOG_CODE)
FIELDS = {
    "sku": r"货号|SKU|款号|型号|产品编码|编号|品番|item\s*(?:number|no\.?)(?!\w)|model\s*number",
    "dimensions": r"尺寸|规格|容量|直径|长宽|多大|多宽|多高|多长|英寸数|dimensions?|diameter|size",
    "stock": r"库存|现货|库位|几件|剩多少|stock",
    "price": r"报价|单价|多少元|多少钱|价格|price",
    "source": r"哪个仓库|哪个系列|哪家仓|哪一页|第几页|资料|商品信息|产品信息|商品详情",
}
QUESTION = re.compile(r"多少|什么|哪些?|哪个|能否|是否|分别|查询|查找|查一下|查|看一下|看看|告诉|发我|发一下|"
                      r"报给我|报一下|列出|列一下|给我(?:看|个|一下)?|是什么|想知道|呢|吗|[?？]|\b(?:what|find|show|list)\b", re.I)
PAIRING = re.compile(r"(?:帮我|请|给我|再|重新|按这款|围绕这[款个只]|用这款).{0,13}"
                     r"(?:搭配(?:一[套组]|方案|一下|一款)|(?:配|选|筛)[出个一两二三新这]|重新筛选|生成方案)|"
                     r"^(?:按|以|围绕|用).{1,32}(?:配套|搭配|为主|为基础)", re.I)
EXPLICIT = re.compile(rf"(?:货号|款号|型号|SKU|编号)\s*[:：#是为]?\s*({CATALOG_CODE})", re.I)
POINTER = re.compile(r"这[个款只件套组]|那[个款只件套组]|本轮|刚才|之前|上次|我选|你选|选中|选定|选的|已选|锁定|清单|方案|上面|前面")
CLAUSES = re.compile(r"[，,。；;\n！!？?]")
NEGATED = re.compile(r"不要|不用|无需|别显示|隐藏|去掉|不显示|不带")
MEASURE = re.compile(r"\d+(?:\.\d+)?\s*(?:英寸|英吋|寸|厘米|毫米|毫升|cm\b|mm\b|ml\b)", re.I)
LIMIT = 15


def key(value):
    return unicodedata.normalize("NFKC", value or "").strip().casefold().replace(" ", "")


def fields_for(text):
    found = set()
    for clause in CLAUSES.split(text):
        if NEGATED.search(clause):
            continue
        found.update(field for field, pattern in FIELDS.items() if re.search(pattern, clause, re.I))
    return found


def requested(text):
    text = unicodedata.normalize("NFKC", text).strip()
    if not text or PAIRING.search(text):
        return False
    if CODE_ONLY.fullmatch(text) or IDENTIFIER.fullmatch(text) or INTERNAL_CODE.fullmatch(text):
        return True
    fields = fields_for(text)
    if fields and (QUESTION.search(text) or not MEASURE.search(text) and len(text) <= 14 and
                   not re.search(r"要|需要|优先|以内|至少|大概|配|找一|预算", text)):
        return True
    return bool((EXPLICIT.search(text) or INTERNAL_CODE.search(text)) and not re.search(r"搭配|配套|为主|保留|筛选", text))


def requested_codes(text):
    values = INTERNAL_CODE.findall(text)
    text = INTERNAL_CODE.sub(" ", text)
    values.extend([*IDENTIFIER.findall(text), *(match[1] for match in EXPLICIT.finditer(text))])
    values.extend(match[1] for match in catalog_matching.SKU.finditer(text)
                  if not IDENTIFIER.fullmatch(match[1]) and not re.search(r"^(?:sku)[ -]|\b(?:cm|mm|ml)\b", match[1], re.I))
    if CODE_ONLY.fullmatch(text) and not re.match(r"SKU\s+", text, re.I):
        values.insert(0, text)
    return list(dict.fromkeys(key(value) for value in values))


def by_codes(connection, codes, warehouse, series):
    if not codes:
        return [], []
    marks = ",".join("?" * len(codes))
    aliases = " OR ".join("instr('/' || replace(lower(v.sku), ' ', '') || '/', ?) > 0" for _ in codes)
    available = list(connection.execute(f"""SELECT v.id, v.sku, v.internal_code, p.id AS product_id FROM variants v
        JOIN products p ON p.id=v.product_id
        WHERE (?='' OR p.warehouse=?) AND (?='' OR p.series=?)
        AND (lower(p.id) IN ({marks}) OR lower(v.id) IN ({marks})
             OR lower(v.internal_code) IN ({marks}) OR replace(lower(trim(v.sku)), ' ', '') IN ({marks}) OR {aliases})
        ORDER BY p.visible DESC, p.sort_order, v.position""",
        [warehouse, warehouse, series, series, *codes, *codes, *codes, *codes, *(f"/{code}/" for code in codes)]))
    found = set()
    matches = []
    for code in codes:
        ids = [row["id"] for row in available if code in
               (key(row["id"]), key(row["product_id"]), key(row["internal_code"]), key(row["sku"]), *key(row["sku"]).split("/"))]
        matches.extend((id_, "", "") for id_ in ids)
        if ids:
            found.add(code)
    return matches, [code for code in codes if code not in found]


def named_matches(connection, request, warehouse, series, detected_roles):
    title = key(request)
    rows = list(connection.execute("""SELECT id,title,category,subtype FROM products
        WHERE visible=1 AND (?='' OR warehouse=?) AND (?='' OR series=?) ORDER BY sort_order""",
                                   (warehouse, warehouse, series, series)))
    named = []
    for row in rows:
        cleaned = key(re.split(r"[（(]", row["title"], maxsplit=1)[0])
        if len(cleaned) >= 2 and cleaned in title:
            named.append((len(cleaned), row["id"]))
    if named:
        best = max(score for score, _ in named)
        ids = [pid for score, pid in named if score == best]
    elif detected_roles:
        ids = [row["id"] for row in rows if any(boards.matches(role, row) for role in detected_roles)]
    else:
        ids = []
    count = len(ids)
    variants = [(row["id"], "", "") for pid in ids[:LIMIT + 1] for row in connection.execute(
        "SELECT id FROM variants WHERE product_id=? ORDER BY position", (pid,))]
    return variants, count


def from_choices(current, choices, request):
    if choices and re.search(r"(?:第[一1]|主)[套组方]|一号方案", request):
        indexes = [0]
    elif len(choices) > 1 and re.search(r"第二|第2|平替|备选|降本", request):
        indexes = [1]
    elif len(choices) > 2 and re.search(r"第三|第3", request):
        indexes = [2]
    elif current:
        return [(id_, role, "当前已选") for role, id_ in current.items()]
    else:
        indexes = range(len(choices))
    return [(id_, role, f"方案 {index + 1}") for index in indexes for role, id_ in choices[index].items()]


def answer(connection, request, current, choices, roles, options):
    request = unicodedata.normalize("NFKC", request)
    fields = fields_for(request) or {"sku", "dimensions"}
    if re.search(r"编号|编码|内部\s*ID|款式ID", request, re.I):
        fields.add("id")
    query_key = key(request)
    warehouse = next((w["label"] for w in store.warehouses(connection, True) if key(w["label"]) in query_key), "")
    series = options["series"]
    detected_roles = roles(request)
    codes = requested_codes(request)
    variants, missing = by_codes(connection, codes, warehouse, series)
    exact_scope_miss = bool(codes and missing)
    product_count = None
    if not codes:
        context = from_choices(current, choices, request)
        relevant = [(id_, role, source) for id_, role, source in context
                    if not detected_roles or role in detected_roles]
        subject = QUESTION.sub("", request)
        for pattern in FIELDS.values():
            subject = re.sub(pattern, "", subject, flags=re.I)
        subject = re.sub(r"(?:产品|商品|款式|餐具|对应|登记|已经|一下|有|的|是|请|问|帮我|我|想|[\s,.。。，:：？！?!])", "", subject)
        if context and (POINTER.search(request) or not subject and not detected_roles):
            variants = relevant
        else:
            variants, product_count = named_matches(connection, request, warehouse or options["warehouse"], series, detected_roles)
            if relevant and variants:
                candidates = {id_ for id_, _, _ in variants}
                anchor_matches = [entry for entry in relevant if entry[0] in candidates]
                if anchor_matches:
                    variants, product_count = anchor_matches, None

    grouped = {}
    for id_, role, source in variants:
        entry = grouped.setdefault(id_, {"role": role, "sources": []})
        if source and source not in entry["sources"]:
            entry["sources"].append(source)
    limit = max(LIMIT, len(current))
    entries = []
    for id_, meta in list(grouped.items())[:limit]:
        try:
            item = boards.variant(connection, id_)
        except store.Problem as error:
            if error.status != 404:
                raise
            continue
        sku_issue = catalog_review.sku_issue(item["sku"])
        item["skuCaution"] = catalog_review.sku_check(connection, item["product_id"], id_, item["sku"])
        if sku_issue:
            item["sku"] = "原图册未印" if item["internal_code"] else "未录入" if not item["sku"] else "待核"
            if not item["internal_code"] and sku_issue == "原货号栏是尺寸或容量":
                item["skuCaution"] = "图册导入的原货号栏是尺寸或容量，可以使用已登记的内部规格编号定位。"
        if not codes and (warehouse or options["warehouse"]) and item["warehouse"] != (warehouse or options["warehouse"]):
            continue
        entries.append({field: item[field] for field in
                        ("id", "product_id", "title", "warehouse", "series", "photo", "sku", "internal_code", "facts", "dimensions",
                         "stock", "source_page", "visible", "skuCaution")} | meta)
    if entries:
        scope = "当前已选规格" if any("当前已选" in item["sources"] for item in entries) else "仓库资料"
        count = len(grouped)
        summary = f"从{scope}找到 {count} 个对应规格。"
        if count > limit or product_count is not None and product_count > limit:
            summary = f"先列出前 {limit} 个规格，可加上系列、仓库或货号缩小范围。"
        if "price" in fields:
            summary += "仓库档案没有统一价格，请按对应货号核价。"
        if exact_scope_miss:
            summary += f"当前范围内还没查到 {'、'.join(missing)}。"
    elif exact_scope_miss:
        summary = f"当前仓库范围内没有查到 {'、'.join(missing)}。你可以核对原货号或指定仓库。"
    else:
        summary = "还无法确定你指哪一款。请填款名、货号、内部编号，或先选中对应方案。"
    return {"kind": "lookup", "summary": summary, "items": entries, "fields": sorted(fields)}
