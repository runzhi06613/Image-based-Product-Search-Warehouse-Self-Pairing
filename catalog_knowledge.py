"""Structured, searchable warehouse attributes with an evidence source per label."""

from collections import defaultdict
import colorsys
import json
import re
import unicodedata


AREAS = ("A 盘/碟类", "B 碗类", "C 杯/壶类", "D 餐具配件", "E 特种餐具")
KINDS = {
    "plates": "餐盘", "bowls": "通用碗", "dishes": "小碟", "sauce": "蘸料碟",
    "cups": "饮品杯", "cutlery": "餐具配件", "serving": "特种餐具",
}
KIND_RULES = {
    "plates": (("托盘", "托盘|托盆|茶盘"), ("分格盘", "分格|隔盘|[一二三四五六七八九十0-9两]格"),
               ("鱼盘", "鱼[盘碟]|鲍鱼盘"), ("意面盘", "意[面麵]|通心粉"),
               ("深盘", "深[圆方长椭]|深盘|深[型形]|汤盘"), ("平盘", "平圆|平盘|浅盘"),
               ("长盘", "长方[盘皿]|长条盘|长盘|椭圆长盘"), ("分享盘", "分享盘|点心盘|拼盘|小笼包盘")),
    "bowls": (("面碗", "面碗|麵碗|拉面|面斗|乌冬"), ("饭碗", "饭碗|茶泡"),
              ("汤碗", "汤[碗盅锅盆]|汤盅|羹碗|大盆"), ("甜品碗", "甜品碗|甜点碗|冰淇淋碗|雪糕碗"),
              ("沙拉碗", "沙拉"), ("小碗", "小碗|小号碗|味[增噌]碗")),
    "dishes": (("杯托", "杯[托碟盘]|底碟"), ("分格碟", "分格|[一二三四五六七八九十0-9两]格"),
               ("深碟", "深"), ("点心碟", "点心|甜点|小吃|前菜")),
    "sauce": (("分格蘸料碟", "分格|[一二三四五六七八九十0-9两]格"), ("酱料杯", "杯")),
    "cups": (("酒杯", "酒[杯盅]|高脚|香槟杯"), ("汤杯", "汤杯"), ("咖啡杯", "咖啡|拿铁|马克"),
             ("冷饮杯", "冷饮|饮料杯|果汁|冰杯|奶茶杯"), ("茶杯", "茶杯|茗|一口杯|茶盅")),
    "cutlery": (("筷架", "筷[架托]|筷子架"), ("筷子", "筷"), ("汤勺", "勺|匙|汤壳|捞"),
                 ("餐叉", "叉"), ("餐刀", "刀")),
    "serving": (("筷架", "筷[架托]|筷子架"), ("壶", "壶|分茶器"), ("蒸笼", "蒸[笼籠]"),
                ("锅", "锅|砂煲"), ("调味罐", "调味罐|酱油瓶|密封罐"), ("餐具盖", "盖[子]?$|[上内]盖|盖\\s*[)）]"),
                ("餐盒", "便当|餐盒|饭盒|分格盒"), ("隔热垫", "隔热|锅垫"),
                ("托盘", "托盘|托盆|茶盘")),
}
SHAPES = {
    "圆形": r"圆形|圓形|圆[盘碗碟皿盆]|圆口", "正方形": r"正方|四方|^方[盘碗碟杯]",
    "长方形": r"长方|矩形", "椭圆形": r"椭圆|蛋形|卵形", "梯形": r"梯形",
    "三角形": r"三角", "长条形": r"长[条條]|长盘", "异形": r"异[形型]|鲍鱼盘|荷叶形|心形|月牙形",
    "斗笠型": r"斗笠", "杯形": r"杯形", "有柄杯形": r"有柄杯|带[耳柄把].*杯|马克杯",
    "高脚杯形": r"高脚杯", "勺形": r"勺形|汤匙", "长条异形": r"长条异形", "双耳杯形": r"双耳杯",
}
PATTERNS = {
    "花卉纹": r"花卉|花朵|兰花|玉兰|梅花|雏菊|牡丹|莲花|荷花|蓝花|青花|樱花|枝花",
    "斑点纹": r"斑点|芝麻点|砂点|烟点|喷点|釉点|洒点|雪点|星尘|点纹",
    "螺旋/环纹": r"螺纹|螺旋|涡纹|星环|圈纹|环纹|同心纹",
    "条纹/刻线": r"条纹|线纹|刻线|拉丝纹|竖纹|横纹|坑纹|直纹|波纹",
    "编织纹": r"织纹|布纹|麻布纹|格纹|编织纹",
    "石纹": r"石纹|石头纹|大理石纹|岩石纹|黑岩|白岩|火岩|岩纹|炫石",
    "木纹": r"木纹|木理|木年轮", "裂纹": r"冰裂|开片|裂纹",
    "泼墨/晕染": r"泼墨|喷墨|晕染|水墨",
    "描边/色边": r"[金银蓝黑红棕褐描]边|描金|描银|描线|口线",
    "撞色/双色": r"双色|撞色|红白|内[红白蓝黑].*外[红白蓝黑]",
    "锤目纹": r"锤[点目纹]", "卡通图案": r"卡通|动漫|熊猫纹|动物印花",
    "几何图案": r"几何|棋盘格|回字纹", "素面": r"素面|纯色|无纹",
}
FORM = {
    "浅口": r"浅[口圆方盘碟碗]|平圆盘|平盘", "深口": r"深[口圆方长椭盘碟碗汤型]|加深|斗笠碗",
    "宽边": r"宽边|帽形|礼帽", "斜口": r"斜口|斜边|斜口面",
    "高脚": r"高脚|带座|高足", "直身": r"直身|直口|直边",
    "分格": r"分格|分隔|[一二三四五六七八九十0-9两]格",
    "有把手": r"有[耳柄把]|带[耳柄把]|马克杯|双耳", "微翘边": r"反口|翘边|外翻边",
}
MATERIALS = {
    "密胺(仿瓷)": r"密胺|美耐皿|三聚氰胺", "骨瓷": r"骨瓷", "强化瓷": r"强化瓷",
    "陶瓷": r"陶瓷|(?<!仿)瓷器", "粗陶/炻器": r"粗陶|炻器",
    "304/316不锈钢": r"(?:304|316)\\s*不锈钢|不锈钢\\s*(?:304|316)",
    "不锈钢（钢号待核）": r"不锈钢", "无铅玻璃": r"无铅玻璃", "玻璃": r"玻璃",
    "竹木": r"竹木|实木|(?:竹|木)筷|竹蒸笼|原木|榉木|黑檀",
    "PC聚碳酸酯": r"聚碳酸酯|(?<![a-z0-9])PC(?![a-z0-9])",
    "其他塑料": r"亚克力|有机玻璃|塑料|(?<![a-z0-9])(?:PP|PET)(?![a-z0-9])",
}
FINISHES = {
    "哑光/磨砂外观": r"哑光|磨砂|砂光|亚光|消光", "亮面外观": r"亮面|亮光|镜面",
    "金边外观": r"金边|描金", "釉感外观": r"窑变|釉|青瓷|晶釉",
    "釉下彩": r"釉下彩", "哑光釉": r"哑光釉", "窑变釉": r"窑变釉",
    "手工拉坯": r"手工拉坯", "镀金边": r"镀金边",
}
STYLES = {
    "极简/侘寂风": r"极简|简约|侘寂", "日式和风": r"日式|和风|日本|wabi.sabi",
    "北欧ins": r"北欧|scandinavian", "新中式/复古": r"中式|复古|青花|青瓷|水墨",
    "法式轻奢": r"法式|轻奢", "市井烟火/大排档": r"大排档|市井",
    "工业风": r"工业风", "可爱/卡通": r"卡通|儿童|可爱",
}
SCENES = {
    "日料/居酒屋": r"日式|味[增噌]|日料|居酒屋|拉面|寿司|刺身|鳗鱼",
    "火锅/烤肉": r"火锅|涮肉|烤肉|烤串", "西餐/Bistro": r"牛排|意面|咖啡|bistro|西餐",
    "咖啡厅/烘焙": r"咖啡|马克|拿铁|甜品|面包|蛋糕|烘焙",
    "中式快餐/简餐": r"分格盘|快餐|便当|饭碗|茶杯|筷子|小笼包",
    "高端私房菜": r"私房菜", "团餐/食堂": r"快餐盘|团餐|食堂",
    "家用礼盒": r"家用礼盒|餐具礼盒", "中式宴席/分享": r"鱼盘|分享盘|长盘|蒸笼",
    "面馆": r"面碗|拉面|米线", "茶饮/饮品": r"饮品杯|冷饮杯|茶杯|饮料杯|奶茶",
}
FUNCTIONS = ("防烫/隔热", "带手柄", "分格", "可叠放(省空间)", "可进洗碗机", "可进微波炉",
             "耐高温/可进烤箱", "防滑", "耐摔/轻量化")
COMMERCIAL = ("爆款常青", "新品/季节限定", "引流低价", "高毛利", "易碎(需加厚包装)", "支持定制LOGO", "整箱起批")
COLORS = {
    "白": r"瓷白|雾白|白玉|纯白|白色|白岩|米白|[红黑]白|白[盘碗碟杯]|\\bwhite\\b",
    "米白": r"米白|奶白|暖白|米黄|象牙|乳白|米点|米色|奶咖|原土",
    "黑": r"曜石|黑曜|炭黑|雅黑|乌黑|黑色|黑岩|墨黑|黑[盘碗碟杯]|\\bblack\\b",
    "蓝": r"蓝|靛", "绿": r"青瓷|墨绿|青绿|祖母绿|橄榄绿|淡绿|草绿|湖绿|绿色|绿[盘碗碟杯]",
    "红": r"红|绛", "棕": r"棕|褐|摩卡|陶土|咖啡色|咖色", "灰": r"灰",
    "粉": r"粉色|浅粉|玫粉", "紫": r"紫", "黄": r"黄色|金黄|淡黄", "橙": r"橙", "透明": r"透明|无色",
    "银": r"银色|银咖啡杯", "金": r"金色|金属金",
}
LABELS = {
    "area": "仓区分类", "kind": "细分品类", "shape": "器型", "form": "结构", "pattern": "花纹",
    "color": "色系", "material": "基础材质", "finish": "工艺与表面", "style": "视觉风格", "scene": "适用业态",
    "function": "功能特性", "commercial": "商业属性",
}
VALUES = {
    "area": AREAS, "kind": tuple(dict.fromkeys([*KINDS.values(), *(label for rules in KIND_RULES.values() for label, _ in rules)])),
    "shape": tuple(SHAPES), "form": tuple(FORM), "pattern": tuple(PATTERNS), "color": tuple(COLORS),
    "material": tuple(MATERIALS), "finish": tuple(FINISHES), "style": tuple(STYLES), "scene": tuple(SCENES),
    "function": FUNCTIONS, "commercial": COMMERCIAL,
}
SINGLE = {"area", "kind", "shape", "material"}


def matched(text, rules):
    return [name for name, pattern in rules.items() if re.search(pattern, text, re.I)]


def shade_color(rgb):
    if not rgb or len(rgb) != 3:
        return ""
    hue, saturation, light = colorsys.rgb_to_hsv(*(value / 255 for value in rgb))
    if light < .31:
        return "黑"
    if saturation < .105:
        return "白" if light > .79 else "灰"
    if hue < .15 and light > .7 and saturation < .30:
        return "米白"
    if hue < .12:
        if light > .78 and saturation < .43 and hue < .025:
            return "粉"
        return "红" if hue < .032 and light > .40 else "棕" if hue < .077 or light < .63 else "橙"
    if hue < .19:
        return "黄"
    if hue < .47:
        return "绿"
    if hue < .72:
        return "蓝"
    return "紫" if hue < .9 else "红"


def evidence(item, appearance):
    category, title, series = item["category"], item["title"], item["series"]
    if category == "review":
        if re.search(r"[盘皿碟]$", title):
            category = "plates" if not title.endswith("碟") else "dishes"
        elif re.search(r"锅[身县]?$", title):
            category = "serving"
    base = f"{title} {series}"
    documents = {key: {} for key in LABELS}

    def put(facet, values, source):
        for value in values:
            documents[facet].setdefault(value, source)

    if category in KINDS:
        title_kind = next((label for label, regex in KIND_RULES[category] if re.search(regex, title)), "")
        kind = title_kind or next((label for label, regex in KIND_RULES[category] if re.search(regex, item["subtype"])), "")
        kind = kind or KINDS[category]
        area = {"plates": 0, "dishes": 0, "sauce": 0, "bowls": 1, "cups": 2, "cutlery": 3, "serving": 4}[category]
        if kind in {"筷架", "托盘"}:
            area = 3
        elif kind == "壶":
            area = 2
        elif kind == "分格盘" and re.search("便当|餐盒", title):
            kind, area = "餐盒", 4
        put("area", [AREAS[area]], "品类规则")
        put("kind", [kind], "图册品名" if title_kind else "图册分类")
        put("scene", matched(title + " " + kind, SCENES), "按器皿用途推断")

    explicit_shape = matched(title, SHAPES)
    if item["shape"] in SHAPES and (not explicit_shape or item["shape"] in explicit_shape):
        put("shape", [item["shape"]], "图册器型")
    elif explicit_shape:
        put("shape", [explicit_shape[0]], "图册品名")
    put("form", matched(title, FORM), "图册品名")
    put("pattern", matched(base, PATTERNS), "图册品名/系列")
    put("finish", matched(base, FINISHES), "图册品名/系列")
    put("style", matched(base, STYLES), "图册品名/系列")
    if set(documents["pattern"]) & {"石纹", "木纹", "斑点纹"}:
        put("style", ["极简/侘寂风"], "按纹理推断")
    if "卡通图案" in documents["pattern"]:
        put("style", ["可爱/卡通"], "按纹理推断")

    material = matched(re.sub("有机玻璃", "亚克力", base), MATERIALS)
    if "仿瓷" in base and "陶瓷" in material:
        material.remove("陶瓷")
    if item["material_group"] == "陶瓷":
        put("material", ["陶瓷"], "原图册材质分类")
    elif material:
        put("material", material[:1], "图册品名/系列")
    elif (item["material_group"] == "密胺"
          and category in {"plates", "bowls", "sauce", "dishes"}):
        put("material", ["密胺(仿瓷)"], "图册材质范围")

    colors = matched(base, COLORS)
    if "米白" in colors and not re.search(r"瓷白|白玉|纯白|白色|雾白|白岩|红白|外白|内白", base):
        colors = [value for value in colors if value != "白"]
    if series.strip() in {"黑", "白", "绿", "蓝", "红", "灰"}:
        colors.append(series.strip())
    if color := shade_color(appearance.get("shade")):
        if not colors or color in colors or set(documents["pattern"]) & {"描边/色边", "撞色/双色"}:
            put("color", [color], "仓库原图色调")
        if color == "白" and colors and not set(documents["pattern"]) & {"描边/色边", "撞色/双色"}:
            rgb = appearance["shade"]
            if min(rgb) > 194 and max(rgb) - min(rgb) < 15 and "透明" not in colors:
                put("color", ["白"], "仓库原图色调")
    put("color", colors, "图册品名/系列")
    if "有把手" in documents["form"]:
        put("function", ["带手柄"], "图册品名")
    if "分格" in documents["form"]:
        put("function", ["分格"], "图册品名")
    if re.search(r"隔热[垫套]|防烫[套垫]", title):
        put("function", ["防烫/隔热"], "图册品名")
    return documents


def metadata(data):
    images = {}
    for name in ("image-index.json", "restored-images.json", "supplier-images.json", "ceramic-images.json"):
        path = data / name
        if path.is_file():
            body = json.loads(path.read_text(encoding="utf-8"))
            images.update(body.get("images", body))
    return images


def initialize(connection, data):
    connection.execute("""CREATE TABLE IF NOT EXISTS product_tags (
        product_id TEXT NOT NULL REFERENCES products(id), facet TEXT NOT NULL, label TEXT NOT NULL,
        source TEXT NOT NULL, position INTEGER NOT NULL, PRIMARY KEY(product_id, facet, label))""")
    connection.execute("CREATE INDEX IF NOT EXISTS product_tag_filter ON product_tags(facet, label, product_id)")
    connection.execute("""CREATE TABLE IF NOT EXISTS product_tag_overrides (
        product_id TEXT NOT NULL REFERENCES products(id), facet TEXT NOT NULL, labels TEXT NOT NULL,
        PRIMARY KEY(product_id, facet))""")
    appearances = metadata(data)
    overrides = defaultdict(dict)
    for row in connection.execute("SELECT * FROM product_tag_overrides"):
        overrides[row["product_id"]][row["facet"]] = json.loads(row["labels"])
    rows = connection.execute("SELECT * FROM products").fetchall()
    connection.execute("DELETE FROM product_tags")
    connection.executemany("INSERT INTO product_tags VALUES (?,?,?,?,?)", (
        datum for row in rows for datum in tag_rows(row, appearances, overrides[row["id"]])
    ))


def tag_rows(item, appearances, overrides):
    document = evidence(item, appearances.get(item["photo"], {}))
    for facet, values in overrides.items():
        document[facet] = dict.fromkeys(values, "人工核对")
    return [(item["id"], facet, label, source, index)
            for facet, pairs in document.items() for index, (label, source) in enumerate(pairs.items())]


def refresh(connection, item, appearances):
    overrides = {row["facet"]: json.loads(row["labels"]) for row in connection.execute(
        "SELECT facet, labels FROM product_tag_overrides WHERE product_id=?", (item["id"],))}
    connection.execute("DELETE FROM product_tags WHERE product_id=?", (item["id"],))
    connection.executemany("INSERT INTO product_tags VALUES (?,?,?,?,?)", tag_rows(item, appearances, overrides))


def update(connection, product_id, values):
    if not isinstance(values, dict) or any(key not in VALUES for key in values):
        raise ValueError("标签属性不在词库中。")
    for facet, labels in values.items():
        if (not isinstance(labels, list) or any(value not in VALUES[facet] for value in labels)
                or len(labels) > (1 if facet in SINGLE else len(VALUES[facet]))):
            raise ValueError(f"{LABELS[facet]}包含无效或过多标签。")
        connection.execute("""INSERT INTO product_tag_overrides VALUES (?,?,?)
            ON CONFLICT(product_id,facet) DO UPDATE SET labels=excluded.labels""",
                           (product_id, facet, json.dumps(list(dict.fromkeys(labels)), ensure_ascii=False)))


def index(connection, product_ids=None, *, sources=False):
    records = defaultdict(lambda: defaultdict(list))
    query = "SELECT product_id, facet, label, source FROM product_tags"
    args = ()
    if product_ids is not None:
        args = tuple(product_ids)
        if not args:
            return records
        query += f" WHERE product_id IN ({','.join('?' for _ in args)})"
    for row in connection.execute(query + " ORDER BY product_id, facet, position", args):
        records[row["product_id"]][row["facet"]].append(
            {"label": row["label"], "source": row["source"]} if sources else row["label"])
    return records


def facets():
    return [{"id": key, "label": label, "values": VALUES[key], "single": key in SINGLE}
            for key, label in LABELS.items()]


def normalize_text(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).casefold())
