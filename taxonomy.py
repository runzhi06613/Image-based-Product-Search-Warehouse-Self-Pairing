"""Storefront browsing categories and the first-pass Excel mapping."""

import re


CATEGORIES = {
    "plates": ("餐盘", ("通用餐盘", "分格餐盘", "意面盘", "鱼盘与长盘", "托盘")),
    "bowls": ("餐碗", ("通用餐碗", "面碗", "汤碗与汤盅", "饭碗", "沙拉碗", "小碗")),
    "dishes": ("碟与小盘", ("通用碟", "深碟", "分格碟", "杯托与底碟")),
    "sauce": ("味碟", ("蘸料碟", "分格味碟", "酱料杯")),
    "cups": ("杯具", ("饮品杯", "咖啡杯与茶杯", "汤杯", "高脚杯")),
    "cutlery": ("勺筷刀叉", ("勺与汤匙", "筷子", "餐叉", "餐刀")),
    "serving": ("餐盒与配件", ("餐盒与便当盒", "餐具盖", "餐用锅与壶", "摆台与其他配件")),
    "review": ("待分类", ("待分类",)),
}

INDEX_CATEGORIES = {
    "盘": "plates", "餐具碗": "bowls", "碟子": "dishes", "味碟": "sauce",
    "堂食杯子": "cups", "勺子": "cutlery",
}

# These expressions apply only to entries absent from the six-tab index.
EXTRA_CATEGORIES = (
    (r"盖(子)?$|奶酪盒\(盖|(?:盖|内胆)\)$|架|罐|纸巾|牙签|铁铲|(?:锅|壶)|(?:餐|便当|寿司|点心|饭|鳗鱼|筷子|双色|糖果|四方|长方|格|条纹|磨砂|奶酪|盒子|内胆).*盒|盒|^盖$", "serving"),
    (r"筷(子)?$|叉(子)?$|刀$", "cutlery"),
    (r"碗|盅", "bowls"),
    (r"味碟|酱料", "sauce"),
    (r"碟", "dishes"),
    (r"盘|皿", "plates"),
    (r"杯", "cups"),
    (r"匙|勺", "cutlery"),
)

SUBCATEGORIES = {
    "plates": ((r"[格隔]|分隔", "分格餐盘"), (r"意[面麵]|通心粉", "意面盘"),
               (r"托盘|托盆", "托盘"), (r"鱼盘|长盘|长条盘", "鱼盘与长盘")),
    "bowls": ((r"[面麵]|[拉汤湯]丼", "面碗"), (r"汤|湯|盅", "汤碗与汤盅"),
              (r"沙拉", "沙拉碗"), (r"饭|茶泡", "饭碗"), (r"小碗|小号.*碗", "小碗")),
    "dishes": ((r"底[碟盘]|杯托", "杯托与底碟"), (r"[格隔]", "分格碟"), (r"深", "深碟")),
    "sauce": ((r"[格隔]|分隔", "分格味碟"), (r"杯", "酱料杯")),
    "cups": ((r"汤|湯", "汤杯"), (r"咖啡|茶杯|拿铁|马克", "咖啡杯与茶杯"), (r"高脚", "高脚杯")),
    "cutlery": ((r"筷", "筷子"), (r"叉", "餐叉"), (r"刀", "餐刀")),
    "serving": ((r"盖|內盖", "餐具盖"), (r"锅|壶", "餐用锅与壶"),
                (r"筷子盒|纸巾盒|糖果盒|奶酪盒|糖盒罐", "摆台与其他配件"),
                (r"盒|内胆", "餐盒与便当盒")),
}


def classify(name, index_sheet, note):
    if "品类待核" in note or name == "名称待核":
        return "review", "待分类", "待复核"

    category = INDEX_CATEGORIES.get(index_sheet)
    method = "六类索引"
    if not category:
        category = next((group for pattern, group in EXTRA_CATEGORIES if re.search(pattern, name)), "review")
        method = "名称归类" if category != "review" else "待复核"
    options = SUBCATEGORIES.get(category, ())
    fallback = "摆台与其他配件" if category == "serving" else CATEGORIES[category][1][0]
    subtype = next((label for pattern, label in options if re.search(pattern, name)), fallback)
    return category, subtype, method
