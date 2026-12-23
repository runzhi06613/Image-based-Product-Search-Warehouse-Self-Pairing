"""Keep catalog exceptions and image provenance separate in the review queue."""

import re
import unicodedata


LABELS = {"sku": "货号", "size": "尺寸或容量", "category": "品类", "shape": "形状",
          "reading": "图册识读或同货号", "series": "系列页题", "other": "其他原表提示",
          "source": "仅图源说明", "archived": "已归档的低质资料"}
ISSUES = tuple(key for key in LABELS if key not in ("source", "archived"))
IMAGE_NOTES = ("共用原图", "同表代表图")
SKU_CONFLICT = """EXISTS (SELECT 1 FROM catalog_review_actions audit
    WHERE audit.product_id=v.product_id AND audit.field='sku_check:' || v.id AND audit.previous=v.sku)"""
SKU_PLACEHOLDER = re.compile(r"待[核录确认补]|未知|无货号|未填|不详|pdf|^[-—/]+$|^(?:none|null|n/?a|unknown)$", re.I)
MEASURE_IN_SKU = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:(?:[x×*]\s*\d+(?:[.,]\d+)?\s*){0,3}"
    r"(?:cm|mm|ml|厘米|毫米|毫升|英寸|英吋|in\b|[\"”″])|"
    r"(?:[x×*]\s*\d+(?:[.,]\d+)?\s*){2,3})", re.I)


def sku_issue(value):
    value = unicodedata.normalize("NFKC", value or "").strip()
    if not value:
        return "货号未录入"
    if MEASURE_IN_SKU.fullmatch(value):
        return "原货号栏是尺寸或容量"
    if SKU_PLACEHOLDER.search(value):
        return "原货号待核"
    return ""


def initialize(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS catalog_review_actions (
        product_id TEXT NOT NULL REFERENCES products(id), field TEXT NOT NULL, previous TEXT NOT NULL,
        value TEXT NOT NULL, evidence TEXT NOT NULL, at TEXT NOT NULL,
        PRIMARY KEY (product_id, field, at))""")
    remaining = "notes"
    for word in (*IMAGE_NOTES, "货号待核", "规格待核", "尺寸待核", "厘米尺寸需核对", "形状待核",
                 "品类待核", "识读有差异", "同货号补录", "系列页题待核", "、", "，", "；", " "):
        remaining = f"replace({remaining},'{word}','')"
    pending = " OR ".join(ISSUES)
    connection.execute("DROP VIEW IF EXISTS catalog_review_queue")
    connection.execute(f"""CREATE VIEW catalog_review_queue AS
        WITH flagged AS (
            SELECT p.id, p.warehouse,
                (p.visible=0 AND instr(p.notes,'已从可选库归档：')>0) AS archived,
                (instr(p.notes,'货号待核')>0 OR EXISTS (
                    SELECT 1 FROM variants v WHERE v.product_id=p.id AND
                    (catalog_sku_issue(v.sku)<>'' OR {SKU_CONFLICT})
                )) AS sku,
                (instr(p.notes,'规格待核')>0 OR instr(p.notes,'尺寸待核')>0 OR instr(p.notes,'厘米尺寸需核对')>0
                 OR EXISTS (
                    SELECT 1 FROM variants v WHERE v.product_id=p.id AND
                        ((v.actual IS NOT NULL AND trim(v.actual)<>'' AND v.actual_ok=0)
                        OR (v.inches IS NOT NULL AND v.inch_ok=0) OR (v.volume IS NOT NULL AND v.volume_ok=0))
                 )) AS size,
                (p.category='review' OR p.title='名称待核'
                 OR (instr(p.notes,'品类待核')>0 AND p.method!='人工归类')) AS category,
                (p.shape='待核形状' OR trim(p.shape)='') AS shape,
                (instr(p.notes,'识读有差异')>0 OR instr(p.notes,'同货号补录')>0) AS reading,
                (instr(p.notes,'系列页题待核')>0) AS series,
                (trim({remaining})<>'') AS other,
                (instr(p.notes,'共用原图')>0 OR instr(p.notes,'同表代表图')>0) AS image_source
            FROM products p WHERE p.reviewed=0 AND (
                p.notes<>'' OR p.category='review' OR p.shape='待核形状' OR EXISTS (
                    SELECT 1 FROM variants v WHERE v.product_id=p.id AND v.sku IS NOT NULL
                        AND catalog_sku_issue(v.sku)='原货号栏是尺寸或容量'
                )
            )
        )
        SELECT *, (NOT archived AND ({pending})) AS pending,
            (NOT archived AND image_source AND NOT ({pending})) AS source
        FROM flagged""")


def counts(connection, warehouse):
    fields = ", ".join(f"coalesce(sum(CASE WHEN pending THEN {key} ELSE 0 END),0) AS {key}" for key in ISSUES)
    fields += ", coalesce(sum(source),0) AS source, coalesce(sum(archived),0) AS archived, coalesce(sum(pending),0) AS pending"
    where, values = ("WHERE warehouse=?", (warehouse,)) if warehouse else ("", ())
    return dict(connection.execute(f"SELECT {fields} FROM catalog_review_queue {where}", values).fetchone())


def details(connection, ids, *, evidence=False):
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    result = {row["id"]: {"issues": [field for field in ISSUES if row[field]], "sourceOnly": bool(row["source"]),
                         "archived": bool(row["archived"])}
              for row in connection.execute(f"SELECT * FROM catalog_review_queue WHERE id IN ({marks})", ids)}
    if evidence:
        for row in connection.execute(f"""SELECT product_id,field,value,evidence,at FROM catalog_review_actions
            WHERE product_id IN ({marks}) ORDER BY at DESC""", ids):
            result.setdefault(row["product_id"], {"issues": [], "sourceOnly": False}).setdefault("evidence", []).append(dict(row))
    return result


def sku_check(connection, product, variant, sku):
    row = connection.execute("""SELECT evidence FROM catalog_review_actions
        WHERE product_id=? AND field=? AND previous=? ORDER BY at DESC LIMIT 1""",
                             (product, f"sku_check:{variant}", sku)).fetchone()
    return row["evidence"] if row else ""
