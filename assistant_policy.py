"""Configurable catalog scope and the workbench's published assistant rules."""

import json
from pathlib import Path

import database as store
from taxonomy import CATEGORIES


DEFAULT = {"warehouses": [], "categories": [], "referencePriority": "customer", "preferences": ""}
ROOT = Path(__file__).resolve().parent / "data/styling-experts"
if not ROOT.is_dir():
    ROOT = Path(__file__).resolve().parent / "examples/styling-experts"
RULES = [
    "询问货号、内部编号、尺寸、库存或商品资料时，先查仓库记录。相同货号有多个系列或规格时列出实际对应项。",
    "搭配优先使用已按原图册核对的款式。货号或尺寸有疑点的规格暂时排除。型号、尺寸、材质属性和库存事实都以可查记录为准。",
    "本轮文字硬条件、已确认的规格和指定货号优先。看图配套按客户的器型和配色筛选，再用菜单和案例补齐实际用途。",
    "按尺寸优先找精确规格。若客户填写目标尺寸，找不到时显示最接近的已核规格；明确上限或下限按所填范围执行。",
    "按客户指定的品类和数量配套。必需款在选品范围内缺失时标记缺项；已锁定的规格超出范围时需要调整。",
    "看图配套提供主方案和备选，按核心主件、配套器皿、细节补位排列。只有完整报价显示整套更低时标为降本。",
    "款式外观来自照片、已核资料和已确认规格。库存数量、材质认证、叠放和洗碗机能力按仓库或供应商证据说明。",
    "餐厅案例作为选品方法；客户资料保存到自己的搭配对话，查询记录不会改写搭配条件。",
]
EXPERTS = (
    ("space-and-palette", "空间与色彩分析", "根据光线、家具、材质和使用场景确定主辅配色。"),
    ("menu-and-service", "菜单与器皿分析", "根据菜品、酱汁、份量与上桌动作选择器型。"),
    ("sharing-table", "共享餐桌", "让共享菜和个人餐具的用途清楚分工。"),
    ("dim-sum-table", "点心餐桌", "安排点心、个人取食和蘸料器皿。"),
)


def read(connection):
    row = connection.execute("SELECT document,version FROM assistant_settings WHERE id=1").fetchone()
    return {**DEFAULT, **(json.loads(row["document"]) if row else {}), "version": row["version"] if row else 0}


def update(connection, body):
    current = read(connection)
    store.version_check(current, body)
    warehouses = {item["label"] for item in store.warehouses(connection, True)}
    categories = set(CATEGORIES) - {"review"}

    def values(key, allowed):
        selected = body.get(key)
        if not isinstance(selected, list) or any(not isinstance(code, str) or code not in allowed for code in selected):
            raise store.Problem("有仓库或品类已不在有效选项中，请重新加载规则。", 422)
        return list(dict.fromkeys(selected))

    priority = body.get("referencePriority")
    if priority not in ("customer", "restaurant"):
        raise store.Problem("请选择案例与客户参考图的优先顺序。", 422)
    document = {"warehouses": values("warehouses", warehouses), "categories": values("categories", categories),
                "referencePriority": priority, "preferences": store.clean(body.get("preferences", ""), 450)}
    version = current["version"] + 1
    connection.execute("""INSERT INTO assistant_settings (id,document,version) VALUES (1,?,?)
        ON CONFLICT(id) DO UPDATE SET document=excluded.document,version=excluded.version""",
                       (json.dumps(document, ensure_ascii=False), version))
    return {**document, "version": version}


def within(item, policy):
    return ((not policy["warehouses"] or item["warehouse"] in policy["warehouses"])
            and (not policy["categories"] or item["category"] in policy["categories"]))


def methods():
    return [{"name": label, "use": purpose, "skill": (ROOT / slug / "SKILL.md").read_text(encoding="utf-8")}
            for slug, label, purpose in EXPERTS if (ROOT / slug / "SKILL.md").is_file()]
