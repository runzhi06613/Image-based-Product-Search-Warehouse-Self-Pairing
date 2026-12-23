"""Create an entirely fictional sample catalog and an offline visual index."""
from hashlib import sha256
from pathlib import Path
import gzip
import json
import math
import sys

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import product_visual_search as vision


PALETTES = [
    ("灰", (79, 83, 84), "DEMO-A", "示例仓库 A"),
    ("蓝", (65, 102, 146), "DEMO-B", "示例仓库 B"),
    ("绿", (69, 124, 104), "DEMO-C", "示例仓库 B"),
]
# These values are invented examples for running the workbench.
PRODUCTS = [
    ("圆形主餐盘", "plates", "通用餐盘", "圆形", (28, 28, 2.4), None, "plate"),
    ("长方形分享盘", "plates", "鱼盘与长盘", "长方形", (32, 19, 3), None, "share"),
    ("圆形小碗", "bowls", "小碗", "圆形", (11, 11, 5.5), 240, "bowl"),
    ("圆形饭碗", "bowls", "饭碗", "圆形", (13, 13, 6.5), 350, "bowl"),
    ("圆形汤碗", "bowls", "汤碗与汤盅", "圆形", (20, 20, 8.5), 900, "bowl"),
    ("圆形面碗", "bowls", "面碗", "圆形", (23, 23, 9), 1150, "bowl"),
    ("圆形小碟", "dishes", "通用碟", "圆形", (15, 15, 2.2), None, "side"),
    ("圆形味碟", "sauce", "蘸料碟", "圆形", (8, 8, 2.6), 70, "side"),
    ("带柄茶杯", "cups", "咖啡杯与茶杯", "有柄杯形", (9, 7, 7), 180, "cup"),
    ("直身饮料杯", "cups", "饮品杯", "杯形", (8, 8, 11), 350, "cup"),
    ("汤勺", "cutlery", "勺与汤匙", "勺形", (14, 4, 2.3), None, "spoon"),
    ("长方形托盘", "plates", "托盘", "长方形", (35, 24, 2.5), None, "share"),
    ("商用筷子", "cutlery", "筷子", "长条形", (24, 0.8, 0.8), None, "sticks"),
]


def illuminate(color, factor):
    return tuple(max(0, min(255, round(channel * factor))) for channel in color)


def illustration(kind, color, seed):
    """Original, schematic product illustration. No real manufacturer image is used."""
    size = (480, 360)
    photo = Image.new("RGB", size, "white")
    shadow = Image.new("RGB", size, "white")
    ImageDraw.Draw(shadow).ellipse((102, 253, 380, 299), fill=(213, 215, 215))
    photo.paste(shadow.filter(ImageFilter.GaussianBlur(13)))
    draw = ImageDraw.Draw(photo)
    dark, light = illuminate(color, .75), illuminate(color, 1.24)
    if kind in {"plate", "side"}:
        box = (67, 65, 413, 284) if kind == "plate" else (118, 99, 362, 267)
        draw.ellipse(box, fill=dark)
        for offset in range(2, 22):
            draw.ellipse((box[0]+offset, box[1]+offset, box[2]-offset, box[3]-offset), fill=illuminate(color, .90+offset*.009))
        draw.ellipse((box[0]+30, box[1]+30, box[2]-30, box[3]-30), fill=color, outline=light, width=3)
        for step in range(160):
            angle = step * 2.399 + seed
            radius = math.sqrt((step+1)/160)
            x = 240 + (box[2]-box[0]-70)/2 * radius * math.cos(angle)
            y = (box[1]+box[3])/2 + (box[3]-box[1]-70)/2 * radius * math.sin(angle)
            draw.ellipse((x-1,y-1,x+1,y+1), fill=illuminate(color, .84))
    elif kind == "share":
        draw.rounded_rectangle((58, 100, 422, 263), radius=25, fill=dark)
        draw.rounded_rectangle((66, 92, 414, 247), radius=22, fill=color, outline=light, width=4)
        draw.rounded_rectangle((91, 114, 389, 226), radius=15, outline=dark, width=3)
    elif kind == "bowl":
        draw.polygon([(101,114),(141,245),(199,274),(281,274),(339,245),(379,114)], fill=color)
        draw.ellipse((101,65,379,166), fill=dark, outline=light, width=5)
        draw.ellipse((128,85,352,146), fill=illuminate(color, .88))
        for y in range(163, 245, 15):
            draw.arc((131,y-25,349,y+15),0,180,fill=illuminate(color,1.1),width=2)
    elif kind == "cup":
        draw.rounded_rectangle((298,124,362,235),radius=26,outline=dark,width=13)
        draw.rounded_rectangle((155,104,316,269),radius=22,fill=color)
        draw.ellipse((155,72,316,142),fill=dark,outline=light,width=4)
        draw.ellipse((174,87,297,126),fill=illuminate(color,.85))
    elif kind == "spoon":
        draw.rounded_rectangle((119,167,370,196),radius=14,fill=color,outline=dark,width=2)
        draw.ellipse((60,127,201,233),fill=light,outline=dark,width=3)
        draw.ellipse((79,145,182,216),fill=color)
    elif kind == "sticks":
        for y in (148,188):
            draw.rounded_rectangle((48,y,432,y+14),radius=7,fill=color,outline=dark,width=2)
    return photo


def main():
    data = ROOT / "data"
    media = ROOT / "web" / "media"
    seed_file = data / "catalog.json.gz"
    if seed_file.exists() or (data / "catalog.sqlite3").exists():
        raise SystemExit("Existing catalog detected. Use a fresh checkout for the demo.")
    data.mkdir(parents=True, exist_ok=True)
    media.mkdir(parents=True, exist_ok=True)
    products, images = [], {}
    for color, rgb, code, warehouse in PALETTES:
        for number, (title, category, subtype, shape, dimensions, volume, kind) in enumerate(PRODUCTS,1):
            index = len(products) + 1
            product_id = f"p{index:05d}"
            sku = f"{code}-{number:02d}"
            photo = "item-" + sha256(("fictional-catalog:" + sku).encode()).hexdigest()[:24] + ".png"
            dimension_text = "×".join(str(value) for value in dimensions) + " cm"
            illustration(kind, rgb, index).save(media / photo)
            products.append({
                "id": product_id, "sort_order": index, "title": f"{color}色{title}",
                "series": f"示例{color}色系列", "shape": shape, "category": category, "subtype": subtype,
                "method": "原创演示数据", "source_tab": "示例", "source_row": index, "source_page": 0,
                "source_index": "", "notes": "", "source_specs": {"规格": dimension_text},
                "photo": photo, "spec_photo": None, "photo_note": "原创合成演示图",
                "visible": True, "featured": 0, "warehouse": warehouse, "material_group": "密胺" if kind == "sticks" else "陶瓷",
                "variants": [{"id": product_id + "-01", "sku": sku, "inches": round(max(dimensions)/2.54,2),
                              "actual": dimension_text, "volume": volume, "inch_ok": True, "actual_ok": True,
                              "volume_ok": volume is not None}],
            })
            images[photo] = {"shade": list(rgb)}
    with gzip.open(seed_file, "wt", encoding="utf-8") as file:
        json.dump({"products": products}, file, ensure_ascii=False)
    (data / "image-index.json").write_text(json.dumps({"images": images}, ensure_ascii=False), encoding="utf-8")
    count = vision.build(ROOT / "web", data, images)
    print(f"Created {len(products)} fictional products and indexed {count} synthetic illustrations.")
    print("Start the local server with python server.py")


if __name__ == "__main__":
    main()
