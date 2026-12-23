import gzip
import json
import re
import sqlite3
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import catalog_knowledge as knowledge
import catalog_recommendation_review as recommendation_review
import catalog_review
from taxonomy import CATEGORIES


ROOT = Path(__file__).resolve().parent
SEED = ROOT / "data/catalog.json.gz"
SUPPLIER_SEED = ROOT / "data/supplier-catalog.json.gz"
CERAMIC_SEED = ROOT / "data/ceramic-catalog.json.gz"
MATERIAL_GROUPS = ("密胺", "陶瓷", "铁制品")
SIZE_RANGES = {"under6": (0, 6), "6to8": (6, 8), "8to10": (8, 10), "10plus": (10, 1000)}
REQUEST_STATUS = {"new": "待接单", "working": "跟进中", "done": "已处理"}


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


@contextmanager
def db(path, write=False):
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.create_function("catalog_sku_issue", 1, catalog_review.sku_issue, deterministic=True)
    connection.create_function("catalog_valid_actual", 1, recommendation_review.valid_actual, deterministic=True)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS products (
                id TEXT PRIMARY KEY, sort_order INTEGER NOT NULL,
                title TEXT NOT NULL, series TEXT NOT NULL, shape TEXT NOT NULL,
                category TEXT NOT NULL, subtype TEXT NOT NULL, method TEXT NOT NULL,
                source_tab TEXT NOT NULL, source_row INTEGER NOT NULL, source_page INTEGER NOT NULL,
                source_index TEXT, notes TEXT NOT NULL, source_specs TEXT NOT NULL,
                photo TEXT, spec_photo TEXT, photo_note TEXT NOT NULL,
                visible INTEGER NOT NULL, featured INTEGER NOT NULL,
                reviewed INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1,
                warehouse TEXT NOT NULL DEFAULT '默认仓库', material_group TEXT
            );
            CREATE TABLE IF NOT EXISTS variants (
                id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES products(id), position INTEGER NOT NULL,
                sku TEXT, inches REAL, actual TEXT, volume REAL,
                inch_ok INTEGER NOT NULL, actual_ok INTEGER NOT NULL, volume_ok INTEGER NOT NULL,
                stock INTEGER CHECK(stock >= 0), location TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1,
                internal_code TEXT
            );
            CREATE TABLE IF NOT EXISTS inquiries (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, request_key TEXT NOT NULL UNIQUE,
                company TEXT NOT NULL, contact TEXT NOT NULL, notes TEXT NOT NULL,
                status TEXT NOT NULL, followup TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS inquiry_items (
                inquiry_id TEXT NOT NULL REFERENCES inquiries(id), variant_id TEXT NOT NULL REFERENCES variants(id),
                product_id TEXT NOT NULL REFERENCES products(id), sku TEXT, title TEXT NOT NULL,
                series TEXT NOT NULL, spec TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
                PRIMARY KEY (inquiry_id, variant_id)
            );
            CREATE TABLE IF NOT EXISTS movements (
                id INTEGER PRIMARY KEY, variant_id TEXT NOT NULL REFERENCES variants(id),
                stock_before INTEGER, stock_after INTEGER NOT NULL, location TEXT NOT NULL,
                reason TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS assistant_settings (
                id INTEGER PRIMARY KEY CHECK(id=1), document TEXT NOT NULL, version INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS product_category ON products(visible, category, subtype, sort_order);
            CREATE INDEX IF NOT EXISTS product_series ON products(visible, series, sort_order);
            CREATE INDEX IF NOT EXISTS variant_product ON variants(product_id, position);
            CREATE INDEX IF NOT EXISTS variant_stock ON variants(stock);
        """)
        product_columns = {column[1] for column in connection.execute("PRAGMA table_info(products)")}
        if "warehouse" not in product_columns:
            connection.execute("ALTER TABLE products ADD COLUMN warehouse TEXT NOT NULL DEFAULT '默认仓库'")
        if "material_group" not in product_columns:
            connection.execute("ALTER TABLE products ADD COLUMN material_group TEXT")
        connection.execute("CREATE INDEX IF NOT EXISTS product_warehouse ON products(warehouse, visible, sort_order)")
        connection.execute("CREATE INDEX IF NOT EXISTS product_material ON products(material_group, visible, sort_order)")
        if "internal_code" not in {column[1] for column in connection.execute("PRAGMA table_info(variants)")}:
            connection.execute("ALTER TABLE variants ADD COLUMN internal_code TEXT")
        connection.execute("""CREATE UNIQUE INDEX IF NOT EXISTS variant_internal_code
            ON variants(internal_code COLLATE NOCASE) WHERE internal_code IS NOT NULL""")

    with db(path, write=True) as connection:
        if SEED.is_file() and not connection.execute("SELECT 1 FROM products LIMIT 1").fetchone():
            seed_catalog(connection, SEED, "默认仓库")
        if SUPPLIER_SEED.is_file():
            seed_catalog(connection, SUPPLIER_SEED)
        if CERAMIC_SEED.is_file():
            seed_catalog(connection, CERAMIC_SEED)
        # Supplier grouping is separate from the physical material recorded in a product's catalog tags.
        connection.execute("""UPDATE products SET material_group = CASE
            WHEN instr(title, '不锈钢') OR instr(series, '不锈钢')
              OR instr(title, '铁制') OR instr(title, '铸铁') OR title = '铁铲'
            THEN '铁制品'
            WHEN instr(title, '陶瓷') OR instr(series, '陶瓷') THEN '陶瓷'
            ELSE '密胺' END WHERE material_group IS NULL""")
        knowledge.initialize(connection, ROOT / "data")
        catalog_review.initialize(connection)
        recommendation_review.initialize(connection, ROOT / "data/catalog-recommendation-audit.json.gz")


def seed_catalog(connection, path, default_warehouse=None):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        seed = json.load(file)
    products = []
    specs = []
    known = {row["id"]: (row["warehouse"], row["photo"]) for row in connection.execute(
        "SELECT id, warehouse, photo FROM products"
    )}
    keys = ("id", "sort_order", "title", "series", "shape", "category", "subtype", "method",
            "source_tab", "source_row", "source_page", "source_index", "notes", "source_specs",
            "photo", "spec_photo", "photo_note", "visible", "featured", "warehouse", "material_group")
    for item in seed["products"]:
        item["warehouse"] = item.get("warehouse") or default_warehouse
        item.setdefault("material_group", None)
        if item["id"] in known:
            if known[item["id"]] != (item["warehouse"], item["photo"]):
                raise ValueError(f"Catalog ID already has a different source: {item['id']}")
            continue
        item["source_specs"] = json.dumps(item["source_specs"], ensure_ascii=False)
        item["featured"] = int(item.get("featured", 0))
        products.append(tuple(item[key] for key in keys))
        for position, variant in enumerate(item["variants"], 1):
            specs.append((variant["id"], item["id"], position, variant["sku"], variant["inches"],
                          variant["actual"], variant["volume"], variant["inch_ok"], variant["actual_ok"], variant["volume_ok"]))
    placeholders = ",".join("?" for _ in keys)
    connection.executemany(f"INSERT INTO products ({','.join(keys)}) VALUES ({placeholders})", products)
    connection.executemany("""INSERT INTO variants
        (id, product_id, position, sku, inches, actual, volume, inch_ok, actual_ok, volume_ok)
        VALUES (?,?,?,?,?,?,?,?,?,?)""", specs)


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(value, length):
    if not isinstance(value, str) or len(value.strip()) > length:
        raise Problem(f"文字长度须在 {length} 字以内。")
    return value.strip()


def integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise Problem(f"请输入 {minimum} 至 {maximum} 的整数。")
    return value


def numeric(value, maximum):
    if value is None:
        return None
    if type(value) not in (int, float) or not 0 < value <= maximum:
        raise Problem(f"规格数值须大于 0 且不超过 {maximum}。")
    return value


def slice_page(query, default=20):
    try:
        return max(1, min(10000, int(query.get("page", 1)))), max(1, min(60, int(query.get("limit", default))))
    except (TypeError, ValueError):
        return 1, default


def require_row(connection, table, row_id):
    row = connection.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if row is None:
        raise Problem("这条记录不存在。", 404)
    return row


def version_check(row, body):
    if type(body.get("version")) is not int or body["version"] != row["version"]:
        raise Problem("这条记录刚被更新。请重新打开后再保存。", 409)


def dictionary_rows(connection, statement, values=()):
    return [dict(row) for row in connection.execute(statement, values)]


PRODUCT_FIELDS = "p.id, p.title, p.warehouse, p.material_group, p.series, p.shape, p.category, p.subtype, p.photo, p.photo_note"


def warehouses(connection, admin=False):
    where = "" if admin else "WHERE visible = 1 AND photo IS NOT NULL AND category != 'review'"
    return dictionary_rows(connection, f"""SELECT warehouse AS label, COUNT(*) AS count FROM products
        {where} GROUP BY warehouse ORDER BY MIN(sort_order), warehouse""")


def config(connection, admin=False):
    public_where = "" if admin else "WHERE visible = 1"
    counts = dict(connection.execute(f"SELECT category, COUNT(*) FROM products {public_where} GROUP BY category"))
    groups = []
    for key, (label, subtypes) in CATEGORIES.items():
        if key == "review" and not admin:
            continue
        cover = connection.execute("""SELECT photo FROM products WHERE category = ? AND visible = 1
            ORDER BY featured DESC, notes != '', sort_order LIMIT 1""", (key,)).fetchone()
        groups.append(dict(id=key, label=label, subtypes=subtypes, count=counts.get(key, 0), photo=cover[0] if cover else None))
    series = dictionary_rows(connection, f"""SELECT series AS label, COUNT(*) AS count,
        (SELECT photo FROM products p WHERE p.series = groups.series {'' if admin else 'AND p.visible = 1'}
            ORDER BY featured DESC, notes != '', sort_order LIMIT 1) AS photo
        FROM products AS groups {public_where} GROUP BY series ORDER BY MIN(sort_order)""")
    shapes = [row[0] for row in connection.execute(f"""SELECT shape FROM products {public_where}
        GROUP BY shape ORDER BY shape = '待核形状', COUNT(*) DESC, shape""")]
    return dict(categories=groups, series=series, shapes=shapes, count=sum(counts.values()),
                warehouses=warehouses(connection, admin), materialGroups=MATERIAL_GROUPS, tagFacets=knowledge.facets())


def catalog(connection, query, admin=False, *, require_photo=False, omit_photos=(), catalog_scope=None):
    page, size = slice_page(query, 20)
    conditions, arguments = ["1" if admin else "p.visible = 1"], []
    if require_photo:
        conditions += ["p.photo IS NOT NULL", "p.category != 'review'"]
    if omit_photos:
        conditions.append(f"p.photo NOT IN ({','.join('?' for _ in omit_photos)})")
        arguments.extend(omit_photos)
    if catalog_scope:
        for field, key in (("warehouse", "warehouses"), ("category", "categories")):
            if values := catalog_scope[key]:
                conditions.append(f"p.{field} IN ({','.join('?' for _ in values)})")
                arguments.extend(values)
    material_group = query.get("material_group")
    if material_group and material_group not in MATERIAL_GROUPS:
        raise Problem("请选择有效的材质分类。", 422)
    for field in ("category", "subtype", "warehouse", "series", "shape", "material_group"):
        if query.get(field):
            conditions.append(f"p.{field} = ?")
            arguments.append(query[field])
    for facet, values in knowledge.VALUES.items():
        if query.get("tag_" + facet) in values:
            conditions.append("EXISTS (SELECT 1 FROM product_tags t WHERE t.product_id=p.id AND t.facet=? AND t.label=?)")
            arguments.extend((facet, query["tag_" + facet]))

    if admin:
        visibility = {"review": "EXISTS (SELECT 1 FROM catalog_review_queue r WHERE r.id=p.id AND r.pending=1)",
                      "source": "EXISTS (SELECT 1 FROM catalog_review_queue r WHERE r.id=p.id AND r.source=1)", "visible": "p.visible = 1",
                      "review-archive": "EXISTS (SELECT 1 FROM catalog_review_queue r WHERE r.id=p.id AND r.archived=1)",
                      "hidden": "p.visible = 0", "stocked": "EXISTS (SELECT 1 FROM variants WHERE product_id = p.id AND stock IS NOT NULL)"}
        if query.get("status") in visibility:
            conditions.append(visibility[query["status"]])
        if query.get("status") == "review" and query.get("issue") in catalog_review.ISSUES:
            conditions.append(f"EXISTS (SELECT 1 FROM catalog_review_queue r WHERE r.id=p.id AND r.{query['issue']}=1)")
    elif query.get("match_accent") == "accent":
        conditions.append("p.category = 'sauce' OR instr(p.title, '筷子架') OR instr(p.title, '筷架')")
    elif query.get("match_accent") == "rest":
        conditions.append("instr(p.title, '筷子架') OR instr(p.title, '筷架')")

    search_text = unicodedata.normalize("NFKC", query.get("q", "")[:160]).casefold().strip()
    # A query such as “陶瓷茶杯” can use the collection and the product name together.
    if search_text.startswith("陶瓷") and not search_text.startswith("陶瓷 "):
        search_text = "陶瓷 " + search_text[2:]
    terms = search_text.split()[:8]
    for term in terms:
        if term in MATERIAL_GROUPS:
            conditions.append("p.material_group = ?")
            arguments.append(term)
            continue
        conditions.append("""(instr(lower(p.title || ' ' || p.series || ' ' || p.subtype || ' ' || p.shape), ?) > 0
            OR lower(p.id) = ? OR EXISTS (SELECT 1 FROM variants v WHERE v.product_id = p.id AND
                (lower(v.id)=? OR instr(lower(v.sku), ?) > 0 OR instr(lower(v.internal_code), ?) > 0))
            OR EXISTS (SELECT 1 FROM product_tags t WHERE t.product_id=p.id AND instr(lower(t.label), ?) > 0))""")
        arguments.extend((term, term, term, term, term, term))

    if query.get("size") in SIZE_RANGES:
        conditions.append("EXISTS (SELECT 1 FROM variants v WHERE v.product_id = p.id AND v.inch_ok = 1 AND v.inches >= ? AND v.inches < ?)")
        arguments.extend(SIZE_RANGES[query["size"]])

    where = " AND ".join(f"({part})" for part in conditions)
    order = {"catalog": "p.sort_order", "title": "p.title, p.sort_order",
             "series": "p.series, p.sort_order"}.get(query.get("sort"), "p.featured DESC, p.sort_order")
    total = connection.execute(f"SELECT COUNT(*) FROM products p WHERE {where}", arguments).fetchone()[0]
    page = min(page, max(1, (total + size - 1) // size))
    fields = ", p.visible, p.reviewed, p.notes, p.source_page, p.version" if admin else ""
    items = dictionary_rows(connection, f"""SELECT {PRODUCT_FIELDS}{fields},
        (SELECT count(*) FROM variants WHERE product_id = p.id) AS variant_count,
        (SELECT sku FROM variants WHERE product_id = p.id AND sku IS NOT NULL ORDER BY position LIMIT 1) AS first_sku,
        (SELECT internal_code FROM variants WHERE product_id=p.id AND internal_code IS NOT NULL ORDER BY position LIMIT 1) AS first_internal_code,
        (SELECT min(inches) FROM variants WHERE product_id = p.id AND inch_ok = 1) AS min_size,
        (SELECT max(inches) FROM variants WHERE product_id = p.id AND inch_ok = 1) AS max_size,
        (SELECT sum(stock) FROM variants WHERE product_id = p.id) AS stock_total,
        (SELECT count(stock) FROM variants WHERE product_id = p.id) AS stock_recorded
        FROM products p WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?""",
        [*arguments, size, (page - 1) * size])
    tags = knowledge.index(connection, [row["id"] for row in items])
    reviews = catalog_review.details(connection, [row["id"] for row in items]) if admin else {}
    for row in items:
        row["tags"] = tags.get(row["id"], {})
        if admin:
            row["review"] = reviews.get(row["id"], {"issues": [], "sourceOnly": False})
        if not admin:
            row.pop("stock_total")
            row.pop("stock_recorded")
    return dict(total=total, items=items, page=page, limit=size)


def product(connection, product_id, admin=False):
    row = require_row(connection, "products", product_id)
    if not admin and not row["visible"]:
        raise Problem("此款式当前无法浏览。", 404)
    variants = dictionary_rows(connection, "SELECT * FROM variants WHERE product_id = ? ORDER BY position", (product_id,))
    if admin:
        item = dict(row)
        item["source_specs"] = json.loads(item["source_specs"])
        for variant in variants:
            variant["skuCaution"] = catalog_review.sku_check(connection, product_id, variant["id"], variant["sku"])
            variant["skuIssue"] = catalog_review.sku_issue(variant["sku"])
            if variant["internal_code"] and variant["skuIssue"]:
                variant["skuIssue"] = "原图册未印货号"
    else:
        item = {key: row[key] for key in ("id", "title", "series", "shape", "category", "subtype", "photo", "photo_note", "material_group")}
        for variant in variants:
            for field, condition in (("inches", "inch_ok"), ("actual", "actual_ok"), ("volume", "volume_ok")):
                if not variant[condition]:
                    variant[field] = None
            variant["availability"] = ("待确认" if variant["stock"] is None else "有现货记录" if variant["stock"] else "暂无现货")
            for field in ("stock", "location", "version", "inch_ok", "actual_ok", "volume_ok", "product_id", "position"):
                del variant[field]
    tags = knowledge.index(connection, [product_id], sources=True).get(product_id, {})
    result = dict(item, variants=variants, tags=tags)
    if admin:
        result["review"] = catalog_review.details(connection, [product_id], evidence=True).get(
            product_id, {"issues": [], "sourceOnly": False})
    return result


def update_product(connection, product_id, body):
    row = require_row(connection, "products", product_id)
    version_check(row, body)
    title = clean(body.get("title"), 100)
    category, subtype = clean(body.get("category"), 30), clean(body.get("subtype"), 48)
    shape = clean(body.get("shape"), 32)
    visible, reviewed = body.get("visible"), body.get("reviewed")
    if not title or not shape or category not in CATEGORIES or subtype not in CATEGORIES[category][1]:
        raise Problem("请填写款式、形状和对应的品类。")
    if type(visible) is not bool or type(reviewed) is not bool:
        raise Problem("请选择展示和复核状态。")
    if (visible or reviewed) and (category == "review" or title == "名称待核"):
        raise Problem("请先确认款式名称和品类。")
    if reviewed and not row["reviewed"]:
        if shape == "待核形状":
            raise Problem("请先确认形状，或保留待核对状态。", 422)
        missing = connection.execute(f"""SELECT 1 FROM variants v WHERE product_id=? AND
            (catalog_sku_issue(v.sku)<>'' OR
             (actual IS NOT NULL AND trim(actual)<>'' AND actual_ok=0)
             OR (inches IS NOT NULL AND inch_ok=0) OR (volume IS NOT NULL AND volume_ok=0)
             OR {catalog_review.SKU_CONFLICT}) LIMIT 1""", (product_id,)).fetchone()
        if missing:
            raise Problem("有货号或原图册规格尚未核对。请先在下面更新对应规格。", 422)
    method = "人工归类" if (category, subtype) != (row["category"], row["subtype"]) else row["method"]
    connection.execute("""UPDATE products SET title=?, category=?, subtype=?, shape=?, visible=?, reviewed=?,
        method=?, version=version+1 WHERE id=?""", (title, category, subtype, shape, visible, reviewed, method, product_id))
    if "tags" in body:
        try:
            knowledge.update(connection, product_id, body["tags"])
        except ValueError as error:
            raise Problem(str(error), 422) from None
    knowledge.refresh(connection, require_row(connection, "products", product_id), knowledge.metadata(ROOT / "data"))
    return product(connection, product_id, True)


def update_variant(connection, variant_id, body):
    row = require_row(connection, "variants", variant_id)
    version_check(row, body)
    if body.get("action") == "spec":
        sku = clean(body.get("sku", ""), 64) or None
        if sku and catalog_review.sku_issue(sku) == "原货号栏是尺寸或容量":
            raise Problem("这里填写的是尺寸或容量。请把它录入对应的规格字段。", 422)
        actual = clean(body.get("actual", ""), 100) or None
        inches = numeric(body.get("inches"), 120)
        volume = numeric(body.get("volume"), 500000)
        connection.execute("""UPDATE variants SET sku=?, actual=?, inches=?, volume=?, inch_ok=1, actual_ok=1,
            volume_ok=1, version=version+1 WHERE id=?""", (sku, actual, inches, volume, variant_id))
        recommendation_review.confirm_manual(connection, variant_id, sku, inches, actual)
    elif body.get("action") == "stock":
        location = clean(body.get("location", ""), 48)
        stock = integer(body.get("stock"), 0, 10000000)
        if row["stock"] != stock:
            reason = clean(body.get("reason", ""), 100)
            if not reason:
                raise Problem("请填写库存变动原因。")
            connection.execute("""INSERT INTO movements (variant_id, stock_before, stock_after, location, reason, created_at)
                VALUES (?,?,?,?,?,?)""", (variant_id, row["stock"], stock, location, reason, utc_now()))
        connection.execute("UPDATE variants SET stock=?, location=?, version=version+1 WHERE id=?", (stock, location, variant_id))
    else:
        raise Problem("请选择规格复核或库存登记。")
    return product(connection, row["product_id"], True)


def variant_label(variant, *, dimensions_only=False):
    actual = variant["actual"] if variant["actual_ok"] else None
    if dimensions_only and actual and ("/" in actual or not re.search(r"\d", actual)):
        # Some legacy catalog rows contain several unassigned metric sizes.
        actual = None
    return " / ".join(str(part) for part in (
        f"{variant['inches']:g} 英寸" if variant["inch_ok"] and variant["inches"] else None,
        actual,
        f"{variant['volume']:g} mL" if not dimensions_only and variant["volume_ok"] and variant["volume"] else None,
    ) if part)


def create_inquiry(connection, body):
    request_key = clean(body.get("request_key"), 80)
    if not re.fullmatch(r"[A-Za-z0-9_-]{12,80}", request_key):
        raise Problem("清单请求已失效，请重新提交。")
    previous = connection.execute("SELECT id FROM inquiries WHERE request_key = ?", (request_key,)).fetchone()
    if previous:
        return dict(id=previous["id"])
    company = clean(body.get("company", ""), 100)
    contact = clean(body.get("contact"), 100)
    notes = clean(body.get("notes", ""), 1000)
    items = body.get("items")
    if not contact or not isinstance(items, list) or not 1 <= len(items) <= 60:
        raise Problem("请填写联系方式，并保留 1 至 60 种规格。")

    inquiry_id = "XP-" + datetime.now(timezone.utc).strftime("%y%m%d") + "-" + uuid.uuid4().hex[:8].upper()
    rows, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            raise Problem("清单里的规格有误。")
        variant_id = clean(item.get("variant_id"), 40)
        if variant_id in seen:
            raise Problem("清单有重复规格，请刷新后重试。")
        seen.add(variant_id)
        quantity = integer(item.get("quantity"), 1, 1000000)
        variant = connection.execute("""SELECT v.*, p.title, p.series FROM variants v JOIN products p ON p.id=v.product_id
            WHERE v.id=? AND p.visible=1""", (variant_id,)).fetchone()
        if variant is None:
            raise Problem("清单里有款式已下架，请调整后重试。", 409)
        rows.append((inquiry_id, variant_id, variant["product_id"], variant["sku"], variant["title"], variant["series"],
                     variant_label(variant), quantity))
    connection.execute("""INSERT INTO inquiries (id, created_at, request_key, company, contact, notes, status)
        VALUES (?,?,?,?,?,?,'new')""", (inquiry_id, utc_now(), request_key, company, contact, notes))
    connection.executemany("INSERT INTO inquiry_items VALUES (?,?,?,?,?,?,?,?)", rows)
    return dict(id=inquiry_id)


def inquiries(connection, query):
    page, size = slice_page(query, 20)
    clause = "WHERE status = ?" if query.get("status") in REQUEST_STATUS else ""
    args = [query["status"]] if clause else []
    total = connection.execute(f"SELECT COUNT(*) FROM inquiries {clause}", args).fetchone()[0]
    page = min(page, max(1, (total + size - 1) // size))
    items = dictionary_rows(connection, f"""SELECT i.id, i.created_at, i.company, i.contact, i.status,
        (SELECT COUNT(*) FROM inquiry_items WHERE inquiry_id=i.id) AS lines,
        (SELECT SUM(quantity) FROM inquiry_items WHERE inquiry_id=i.id) AS quantity
        FROM inquiries i {clause} ORDER BY i.created_at DESC, i.rowid DESC LIMIT ? OFFSET ?""", [*args, size, (page - 1) * size])
    return dict(total=total, items=items, page=page, limit=size)


def inquiry(connection, inquiry_id):
    row = dict(require_row(connection, "inquiries", inquiry_id))
    row.pop("request_key")
    row["items"] = dictionary_rows(connection, "SELECT * FROM inquiry_items WHERE inquiry_id=? ORDER BY rowid", (inquiry_id,))
    return row


def update_inquiry(connection, inquiry_id, body):
    row = require_row(connection, "inquiries", inquiry_id)
    version_check(row, body)
    status = clean(body.get("status"), 20)
    followup = clean(body.get("followup", ""), 1000)
    if status not in REQUEST_STATUS:
        raise Problem("请选择有效的跟进状态。")
    connection.execute("UPDATE inquiries SET status=?, followup=?, version=version+1 WHERE id=?", (status, followup, inquiry_id))
    return inquiry(connection, inquiry_id)


def movements(connection, query):
    page, size = slice_page(query, 20)
    total = connection.execute("SELECT COUNT(*) FROM movements").fetchone()[0]
    page = min(page, max(1, (total + size - 1) // size))
    items = dictionary_rows(connection, """SELECT m.*, p.title, p.series, v.sku FROM movements m
        JOIN variants v ON v.id=m.variant_id JOIN products p ON p.id=v.product_id
        ORDER BY m.id DESC LIMIT ? OFFSET ?""", (size, (page - 1) * size))
    return dict(total=total, items=items, page=page, limit=size)


def summary(connection, warehouse=""):
    where, arguments = ("WHERE warehouse = ?", (warehouse,)) if warehouse else ("", ())
    result = dict(connection.execute(f"""SELECT count(*) AS products, coalesce(sum(visible), 0) AS visible,
        count(DISTINCT series) AS series FROM products {where}""", arguments).fetchone())
    result["reviewBreakdown"] = catalog_review.counts(connection, warehouse)
    result["review"] = result["reviewBreakdown"]["pending"]
    condition = " AND p.warehouse = ?" if warehouse else ""
    result["stocked"] = connection.execute(f"""SELECT COUNT(*) FROM variants v JOIN products p ON p.id=v.product_id
        WHERE v.stock IS NOT NULL {condition}""", arguments).fetchone()[0]
    result["inquiries"] = connection.execute("SELECT COUNT(*) FROM inquiries WHERE status='new'").fetchone()[0]
    return result
