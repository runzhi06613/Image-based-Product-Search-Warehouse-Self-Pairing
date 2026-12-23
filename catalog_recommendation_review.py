"""Gate automatic suggestions on catalog identifiers and measured specifications."""

import gzip
import json

import catalog_review
from size_matching import catalog_dimensions


SIZE_NOTES = ("货号待核", "规格待核", "尺寸待核", "厘米尺寸需核对", "识读有差异", "同货号补录")


def valid_actual(actual):
    values = catalog_dimensions({"actual_ok": True, "actual": actual})
    return bool(values) and all(0 < value <= 160 for value in values)


def initialize(connection, seed):
    connection.execute("""CREATE TABLE IF NOT EXISTS catalog_recommendation_audit (
        variant_id TEXT PRIMARY KEY REFERENCES variants(id),
        sku TEXT, inches REAL, actual TEXT,
        cleared INTEGER NOT NULL CHECK(cleared IN (0, 1)),
        priority INTEGER NOT NULL CHECK(priority IN (0, 1)),
        CHECK(priority <= cleared)
    )""")
    if seed.is_file():
        with gzip.open(seed, "rt", encoding="utf-8") as file:
            rows = json.load(file)
        connection.executemany("""INSERT OR IGNORE INTO catalog_recommendation_audit
            (variant_id,sku,inches,actual,cleared,priority)
            SELECT ?,?,?,?,?,? WHERE EXISTS (SELECT 1 FROM variants WHERE id=?)""",
                               ((*row, row[0]) for row in rows))
    connection.execute("DROP VIEW IF EXISTS recommendable_catalog_variants")
    clean_notes = " AND ".join(f"instr(p.notes, '{marker}')=0" for marker in SIZE_NOTES)
    connection.execute(f"""CREATE VIEW recommendable_catalog_variants AS
        SELECT v.id, v.product_id, coalesce(a.priority, 0) AS audit_priority
        FROM variants v JOIN products p ON p.id=v.product_id
        LEFT JOIN catalog_recommendation_audit a ON a.variant_id=v.id
        WHERE p.visible=1 AND p.category!='review' AND coalesce(p.photo,'')!=''
        AND catalog_sku_issue(v.sku)='' AND NOT {catalog_review.SKU_CONFLICT}
        AND (v.inches IS NULL OR (v.inch_ok=1 AND v.inches>0 AND v.inches<=120))
        AND (trim(coalesce(v.actual,''))='' OR (v.actual_ok=1 AND catalog_valid_actual(v.actual)))
        AND (v.inches IS NOT NULL OR trim(coalesce(v.actual,''))!='')
        AND ((a.variant_id IS NOT NULL AND a.cleared=1 AND v.sku IS a.sku AND v.inches IS a.inches AND v.actual IS a.actual)
            OR (a.variant_id IS NULL AND (p.reviewed=1 OR ({clean_notes}))))""")


def confirm_manual(connection, variant_id, sku, inches, actual):
    cleared = not catalog_review.sku_issue(sku) and bool(inches or actual) and (not actual or valid_actual(actual))
    connection.execute("""INSERT INTO catalog_recommendation_audit (variant_id,sku,inches,actual,cleared,priority)
        VALUES (?,?,?,?,?,0)
        ON CONFLICT(variant_id) DO UPDATE SET sku=excluded.sku, inches=excluded.inches, actual=excluded.actual,
        priority=CASE WHEN excluded.cleared=1 AND catalog_recommendation_audit.cleared=1
            AND catalog_recommendation_audit.sku IS excluded.sku AND catalog_recommendation_audit.inches IS excluded.inches
            AND catalog_recommendation_audit.actual IS excluded.actual THEN catalog_recommendation_audit.priority ELSE 0 END,
        cleared=excluded.cleared""", (variant_id, sku, inches, actual, cleared))
