"""Rebuild an index of the current user-owned product illustrations or photographs."""
from pathlib import Path
import argparse
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import database
import product_visual_search


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "data/catalog.sqlite3")
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Create or import a catalog before building an index.")
    with database.db(args.database) as connection:
        names = [row["photo"] for row in connection.execute(
            "SELECT photo FROM products WHERE visible=1 AND photo IS NOT NULL")]
    print("Indexed", product_visual_search.build(ROOT / "web", ROOT / "data", names), "photos")


if __name__ == "__main__":
    main()
