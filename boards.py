import json
from urllib.parse import urlsplit
import uuid

import database as store
import restaurant_references as references


ROLES = {
    "cup": ("茶杯", "cups", ""), "water": ("水杯", "cups", "饮品杯"),
    "bowl": ("小碗", "bowls", ""), "rice": ("饭碗", "bowls", ""),
    "soup": ("汤碗", "bowls", ""), "noodle": ("面碗", "bowls", "面碗"),
    "share": ("分享盘", "plates", ""), "plate": ("主餐盘", "plates", ""),
    "tray": ("托盘", "plates", "托盘"), "side": ("小碟", "dishes", ""),
    "sauce": ("蘸料碟", "sauce", ""), "spoon": ("汤勺", "cutlery", "勺与汤匙"),
    "sticks": ("筷子", "cutlery", "筷子"), "fork": ("餐叉", "cutlery", "餐叉"),
    "knife": ("餐刀", "cutlery", "餐刀"),
    "rest": ("筷架", "serving", ""), "accent": ("筷架或味碟", "serving", ""),
    "extra": ("自选餐具", "", ""),
}
PIECES = tuple(ROLES)
MAX_PIECES = 16
DEMAND_PROFILE = "restaurant-mix"
SOURCE_ONLY = set()


def initialize(path):
    config = store.ROOT / "data/styles.json"
    if not config.is_file():
        config = store.ROOT / "examples/styles.json"
    with config.open(encoding="utf-8") as resource:
        defaults = json.load(resource)["styles"]
    with store.db(path, write=True) as connection:
        if not getattr(connection, "is_mysql", False):
            connection.execute("""CREATE TABLE IF NOT EXISTS styling_profiles (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, place TEXT NOT NULL,
                description TEXT NOT NULL, reference TEXT NOT NULL, tone TEXT NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS styling_schemes (
                id TEXT PRIMARY KEY, profile TEXT NOT NULL REFERENCES styling_profiles(id),
                name TEXT NOT NULL, description TEXT NOT NULL, picks TEXT NOT NULL,
                baseline INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL, requirements TEXT NOT NULL DEFAULT '',
                selection_options TEXT NOT NULL DEFAULT '{}'
            )""")
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(styling_schemes)")}
            if "requirements" not in columns:
                connection.execute("ALTER TABLE styling_schemes ADD COLUMN requirements TEXT NOT NULL DEFAULT ''")
            if "selection_options" not in columns:
                connection.execute("ALTER TABLE styling_schemes ADD COLUMN selection_options TEXT NOT NULL DEFAULT '{}'")
        add_profile = """INSERT OR IGNORE INTO styling_profiles (id,name,place,description,reference,tone)
            VALUES (?,?,?,?,?,?)"""
        connection.execute(add_profile, (
            DEMAND_PROFILE, "按需求搭配", "", "按餐厅场景、菜单用途和参考图，从已录入的仓库中选款。", "", "warm"))
        for profile in defaults:
            keys = ("id", "name", "place", "description", "reference", "tone")
            connection.execute(add_profile, tuple(profile[key] for key in keys))
            for index, scheme in enumerate(profile["schemes"]):
                connection.execute("""INSERT OR IGNORE INTO styling_schemes
                    (id, profile, name, description, picks, baseline, position, requirements, selection_options)
                    VALUES (?,?,?,?,?,?,?,'','{}')""",
                    (scheme["id"], profile["id"], scheme["name"], scheme["description"],
                     json.dumps(scheme["picks"], separators=(",", ":")), 1, index))


def variant(connection, variant_id):
    row = connection.execute("""SELECT v.id, v.sku, v.internal_code, v.stock, v.inches, v.actual, v.volume, v.inch_ok, v.actual_ok, v.volume_ok,
        p.id AS product_id, p.title, p.category, p.subtype, p.shape, p.warehouse, p.material_group,
        p.series, p.photo, p.photo_note, p.visible, p.source_page
        FROM variants v JOIN products p ON p.id=v.product_id WHERE v.id=?""", (variant_id,)).fetchone()
    if row is None:
        raise store.Problem("仓库中找不到这个规格。", 404)
    item = dict(row)
    item["stockLabel"] = "库存待登记" if row["stock"] is None else f"已登记 {row['stock']} 件"
    item["facts"] = store.variant_label(row)
    item["dimensions"] = store.variant_label(row, dimensions_only=True)
    for key in ("inch_ok", "actual_ok", "volume_ok", "inches", "actual", "volume"):
        item.pop(key)
    return item


def role_label(role, item):
    if role == "accent":
        return "蘸料碟" if item["category"] == "sauce" else "筷架"
    return ROLES[role][0]


def saved_picks(row):
    return {role: value[0] if isinstance(value, list) else value for role, value in json.loads(row["picks"]).items()}


def index(connection):
    saved = store.dictionary_rows(connection, """SELECT id,name,description,requirements FROM styling_schemes
        WHERE baseline=0 ORDER BY rowid DESC""")
    series = store.dictionary_rows(connection, f"""SELECT p.series AS label, p.warehouse, p.material_group, COUNT(*) AS count FROM products p
        WHERE p.visible=1 AND p.category!='review' AND p.photo IS NOT NULL
        AND p.photo NOT IN ({','.join('?' for _ in SOURCE_ONLY)})
        AND EXISTS (SELECT 1 FROM variants WHERE product_id=p.id)
        GROUP BY p.warehouse, p.material_group, p.series ORDER BY MIN(p.sort_order)""", tuple(SOURCE_ONLY))
    return {"saved": saved, "roles": {key: value[0] for key, value in ROLES.items()}, "series": series,
            "references": list(references.library().values()), "maxPieces": MAX_PIECES,
            "warehouses": store.warehouses(connection), "materialGroups": store.MATERIAL_GROUPS}


def scheme_items(connection, picks):
    items = []
    for role in PIECES:
        if role in picks:
            item = variant(connection, picks[role])
            items.append(dict(item, role=role, role_label=role_label(role, item)))
    return items


def scheme(connection, scheme_id):
    row = store.require_row(connection, "styling_schemes", scheme_id)
    picks = saved_picks(row)
    options = json.loads(row["selection_options"])
    explanation = options.pop("explanation", None)
    result = dict(id=row["id"], profile=row["profile"], name=row["name"], description=row["description"], picks=picks,
                requirements=row["requirements"], items=scheme_items(connection, picks),
                options=options)
    if explanation and explanation.get("picks") == picks:
        apply_explanation(result, explanation)
    return result


def apply_explanation(scheme, explanation):
    fields = ("rationale", "pairingSummary", "pairingNotes", "menuCoverage", "itemReasons", "designIntent", "designPalette", "contextChat", "contextTurn")
    scheme.update({field: explanation[field] for field in fields if field in explanation})
    for item in scheme["items"]:
        entry = explanation.get("itemReasons", {}).get(item["role"], {})
        if entry.get("id") == item["id"]:
            item.update(selectionReason=entry["reason"], pairingRelation=entry.get("relation", ""), menuDishes=entry.get("menuDishes", []))


def matches(role, row):
    if role == "extra":
        return row["category"] != "review"
    if role in ("rest", "accent"):
        return "筷子架" in row["title"] or "筷架" in row["title"] or (role == "accent" and row["category"] == "sauce")
    _, category, subtype = ROLES[role]
    return row["category"] == category and (not subtype or row["subtype"] == subtype)


def search(connection, query, catalog_scope=None):
    role = query.get("role", "")
    if role not in ROLES:
        raise store.Problem("请选择要替换的餐具位置。")
    params = dict(query)
    _, params["category"], params["subtype"] = ROLES[role]
    if role in ("rest", "accent"):
        params.update(category="", match_accent=role)
    return store.catalog(connection, params, require_photo=True, omit_photos=SOURCE_ONLY, catalog_scope=catalog_scope)


def pick_ids(raw):
    if not isinstance(raw, dict) or set(raw) - set(ROLES):
        raise store.Problem("餐具位置有误，请重新选择。", 422)
    return {role: store.clean(value, 35) for role, value in raw.items()}


def selection_options(raw):
    if not isinstance(raw, dict):
        raise store.Problem("筛选条件格式有误。", 422)
    series = store.clean(raw.get("series", ""), 100)
    warehouse = store.clean(raw.get("warehouse", ""), 100)
    material_group = store.clean(raw.get("material_group", ""), 10)
    if material_group and material_group not in store.MATERIAL_GROUPS:
        raise store.Problem("请选择有效的材质分类。", 422)
    reference = store.clean(raw.get("reference", ""), 70)
    references.validate(reference)
    locked, added = (pick_ids(raw.get(key, {})) for key in ("locked", "added"))
    removed = raw.get("removed", [])
    if not isinstance(removed, list) or any(not isinstance(role, str) or role not in ROLES for role in removed):
        raise store.Problem("移除的餐具位置有误。", 422)
    if any(added[role] != locked[role] for role in added.keys() & locked.keys()) or set(removed) & (added.keys() | locked.keys()):
        raise store.Problem("同一位置的锁定、加选和移除条件冲突。", 422)
    return dict(series=series, warehouse=warehouse, material_group=material_group, reference=reference,
                locked=locked, added=added, removed=list(dict.fromkeys(removed)))


def checked_picks(connection, raw):
    picks = pick_ids(raw)
    if not 1 <= len(picks) <= MAX_PIECES:
        raise store.Problem("请选择一套包含有效仓库款式的方案。")
    items = scheme_items(connection, picks)
    if len({item["product_id"] for item in items}) != len(items):
        raise store.Problem("同一个款式已在这套方案中，请换用其他款式。")
    for item in items:
        if not item["visible"] or not matches(item["role"], item) or not item["photo"] or item["photo"] in SOURCE_ONLY:
            raise store.Problem("有一件款式已归档、缺少实物图或与该位置不符。")
    return picks, items


def save_scheme(connection, body, *, explanation=None):
    profile = store.clean(body.get("profile"), 70)
    store.require_row(connection, "styling_profiles", profile)
    name = store.clean(body.get("name"), 34)
    description = store.clean(body.get("description", ""), 180)
    requirements = store.clean(body.get("requirements", ""), 600)
    if not name:
        raise store.Problem("请填写方案名称。")
    picks, items = checked_picks(connection, body.get("picks"))
    options = selection_options(body.get("options", {}))
    if any(picks.get(role) != value for role, value in (options["locked"] | options["added"]).items()):
        raise store.Problem("锁定或加选的款式已变化，请重新确认方案。", 422)
    if set(options["removed"]) & picks.keys() or (options["series"] and any(item["series"] != options["series"] for item in items)):
        raise store.Problem("方案款式与当前筛选条件不一致，请重新筛选后再保存。", 422)
    if options["warehouse"] and any(item["warehouse"] != options["warehouse"] for item in items):
        raise store.Problem("方案含有其他仓库的款式，请重新筛选后再保存。", 422)
    if options["material_group"] and any(item["material_group"] != options["material_group"] for item in items):
        raise store.Problem("方案含有其他材质分类的款式，请重新筛选后再保存。", 422)
    position = connection.execute("SELECT COALESCE(MAX(position),-1)+1 FROM styling_schemes WHERE profile=?", (profile,)).fetchone()[0]
    item_id = "scheme-" + uuid.uuid4().hex[:12]
    saved_options = dict(options)
    if explanation:
        saved_options["explanation"] = {field: explanation[field] for field in ("picks", "rationale", "pairingSummary", "pairingNotes", "menuCoverage", "itemReasons", "designIntent", "designPalette", "contextChat", "contextTurn") if field in explanation}
    connection.execute("""INSERT INTO styling_schemes
        (id, profile, name, description, picks, baseline, position, requirements, selection_options) VALUES (?,?,?,?,?,?,?,?,?)""",
        (item_id, profile, name, description, json.dumps(picks, separators=(",", ":")), 0, position, requirements,
         json.dumps(saved_options, ensure_ascii=False, separators=(",", ":"))))
    return scheme(connection, item_id)


def save_profile(connection, body, profile_id=None):
    name = store.clean(body.get("name"), 28)
    place = store.clean(body.get("place", ""), 32)
    description = store.clean(body.get("description", ""), 180)
    reference = store.clean(body.get("reference", ""), 500)
    if not name:
        raise store.Problem("请填写风格名称。")
    if reference:
        try:
            url = urlsplit(reference)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError
        except ValueError as exc:
            raise store.Problem("参考链接请使用完整的 HTTPS 地址。") from exc
    if profile_id:
        store.require_row(connection, "styling_profiles", profile_id)
        connection.execute("UPDATE styling_profiles SET name=?,place=?,description=?,reference=? WHERE id=?",
                           (name, place, description, reference, profile_id))
    else:
        source = store.require_row(connection, "styling_profiles", store.clean(body.get("template"), 70))
        profile_id = "style-" + uuid.uuid4().hex[:12]
        connection.execute("""INSERT INTO styling_profiles (id,name,place,description,reference,tone)
            VALUES (?,?,?,?,?,?)""", (profile_id, name, place, description, reference, source["tone"]))
        entries = connection.execute("SELECT * FROM styling_schemes WHERE profile=? ORDER BY position LIMIT 3", (source["id"],)).fetchall()
        for item in entries:
            connection.execute("""INSERT INTO styling_schemes
                (id, profile, name, description, picks, baseline, position, requirements, selection_options)
                VALUES (?,?,?,?,?,?,?,'','{}')""", ("scheme-"+uuid.uuid4().hex[:12], profile_id,
                item["name"], item["description"], item["picks"], 1, item["position"]))
    return {"id": profile_id}
