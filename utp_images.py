"""Compare the actual 1688 catalog or variant photo with a detected item."""

from base64 import b64encode
from collections import defaultdict
from functools import lru_cache
from io import BytesIO
import re
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from image_jobs import NoRedirect
import product_visual_search as vision
import similar_appearance as appearance
import fine_match
import catalog_knowledge as knowledge


CDN = {"cbu01.alicdn.com", "img.alicdn.com", "gw.alicdn.com"}
MAX_IMAGE = 2_000_000
VARIANT_COLORS = {
    "金": r"香槟金|金色|金黄|金釉|金箔|古铜金", "香槟金": r"香槟金",
    "黑": r"黑色|黑岩|深黑|曜黑|磨砂黑|雅黑|枪黑|钛黑|黑钛|墨黑", "深灰": r"深灰|炭灰",
    "灰": r"灰色|浅灰", "白": r"纯白|瓷白|白色", "米白": r"米白|奶白|象牙白",
    "橙": r"橙色|桔色", "蓝": r"海蓝|靛蓝|蓝色|蓝釉", "绿": r"绿色|青绿|墨绿|青釉",
    "红": r"红色|红釉|朱红", "银": r"银色|银灰", "棕": r"棕色|深咖|褐色",
}


def url(value):
    if not isinstance(value, str) or len(value) > 380 or any(ord(char) <= 32 for char in value):
        return ""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ""
    if parsed.scheme == "https" and parsed.netloc in CDN and parsed.path.startswith("/img/"):
        return value
    return ""


@lru_cache(maxsize=96)
def download(link):
    from PIL import Image

    if not url(link):
        return None
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(
                Request(link, headers={"User-Agent": "Mozilla/5.0", "Accept": "image/*"}), timeout=5) as response:
            if not response.headers.get_content_type().startswith("image/"):
                return None
            raw = response.read(MAX_IMAGE + 1)
        if len(raw) > MAX_IMAGE:
            return None
        with Image.open(BytesIO(raw)) as opened:
            if opened.format not in {"JPEG", "WEBP", "PNG"} or opened.width * opened.height > 12_000_000:
                return None
            opened.thumbnail((540, 540))
            return vision.rgb_image(opened)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def variants_for_images(detail):
    choices = {}
    for option in detail.get("options") or []:
        for value in option.get("values") or []:
            if value.get("available") is not False and (link := url(value.get("imageUrl"))):
                choices[str(value.get("id"))] = link, str(value.get("label") or "")
    by_photo = defaultdict(list)
    for variant in detail.get("variants") or []:
        for option in variant.get("options") or []:
            if variant.get("title") and (photo := choices.get(str(option.get("id")))):
                by_photo[photo[0]].append(str(variant["title"]))
    for link, caption in choices.values():
        if not by_photo[link] and caption:
            by_photo[link].append(caption)
    return by_photo


def declared_colors(label):
    return {color for color, rule in VARIANT_COLORS.items() if re.search(rule, label)}


def photos(detail, look, role, divided, focused):
    options = variants_for_images(detail)
    ordered = []
    for link, variants in options.items():
        variants = list(dict.fromkeys(title for title in variants
                                     if not appearance.text_conflict(title, role, look, divided)))
        colors = set().union(*(declared_colors(title) for title in variants))
        if not variants or (look.color and colors and not any(appearance.compatible_color(look.color, color)
                                                              for color in colors)):
            continue
        preferred = any(appearance.compatible_color(look.color, color) for color in colors)
        ordered.append((not preferred, link, variants[:2]))
    if not ordered and options and look.color and all(declared_colors(" ".join(value)) for value in options.values()):
        return []
    ordered.sort(key=lambda row: row[0])
    seen = {link for _, link, _ in ordered}
    if not ordered or focused:
        for value in (detail.get("main_image"), *(detail.get("images") or [])[:2]):
            if (link := url(value)) and link not in seen:
                ordered.append((True, link, []))
                seen.add(link)
    return [(link, variants) for _, link, variants in ordered[:4 if focused else 2]]


def thumbnail(image):
    preview = image.copy()
    preview.thumbnail((192, 192))
    data = BytesIO()
    preview.save(data, "WEBP", quality=76)
    return "data:image/webp;base64," + b64encode(data.getvalue()).decode()


# Require a positive dining category for ambiguous short Chinese product names.
# "叉" and "刀" alone also match gardening and industrial implements.
NON_DINING_UTENSIL = re.compile(r"农具|农用|开荒|锄头|耙子|叉车|货叉|园艺|鱼叉|烧烤签|宠物|一次性|外卖打包|水果签|水果叉|蛋糕签|塑料叉|竹签|木工|切割机|手术|铸造件|半成品")
NON_DINING_VESSEL = re.compile(r"文房四宝|砚台|墨碟|墨池|笔搁|毛笔|水盂|宠物|花盆|一次性|外卖打包")
DINING_FORK = re.compile(r"餐叉|西餐.{0,10}叉|牛排叉|正餐叉|甜品叉|四齿叉|酒店.{0,12}叉|刀叉勺|刀叉套装")
DINING_KNIFE = re.compile(r"餐刀|牛排刀|西餐.{0,10}刀|正餐刀|刀叉")
FORK_VARIANT = re.compile(r"叉|fork", re.I)
KNIFE_VARIANT = re.compile(r"刀|knife", re.I)


def supplier_category(title, role, variant=None):
    if not isinstance(title,str):
        return False
    if role in {"plate","share","side","soup","bowl","rice","noodle","tray","sauce","cup","water"}:
        return not NON_DINING_VESSEL.search(title+" "+(variant or ""))
    if role not in {"fork", "knife", "spoon", "sticks", "rest"}:
        return True
    if not isinstance(title, str) or NON_DINING_UTENSIL.search(title+" "+(variant or "")):
        return False
    if role in {"fork", "knife"}:
        positive = DINING_FORK if role == "fork" else DINING_KNIFE
        piece = FORK_VARIANT if role == "fork" else KNIFE_VARIANT
        if not positive.search(title):
            return False
        # A variant that identifies a different utensil cannot stand in for a fork/knife.
        if variant and re.search(r"刀|叉|勺|匙|筷|fork|spoon|knife", variant, re.I):
            return bool(piece.search(variant))
        if variant == "" and re.search(r"刀叉|叉勺|勺叉|叉匙", title):
            return False
    return True


def supplier_check(image, title, variants, target, role):
    """Check the actual listing image and its associated variant, facet by facet."""
    if not fine_match.utensil_geometry(image,role):
        return None
    target={**target,"allowChampagne":True}
    best=None
    for variant in variants or [""]:
        if not supplier_category(title,role,variant):
            continue
        variant = variant or title
        if appearance.text_conflict(variant,role,appearance.Appearance(target.get("color",""),
                                                                    target.get("shape",""),target.get("pattern",""))):
            continue
        declared=declared_colors(variant)
        requested=target.get("color","")
        # A polished metal fork can reflect a dark table and look black in the
        # photograph. Require the selected finish to be documented as well.
        if role in {"fork","knife"} and requested in {"黑","灰","深灰","金","香槟金","棕"}:
            finish = declared or declared_colors(title)
            if not finish or not all(fine_match.family(color)==fine_match.family(requested) for color in finish):
                continue
        if declared and target.get("color") and not any(appearance.compatible_color(target["color"], color) or
                                                        fine_match.family(target["color"])==fine_match.family(color)
                                                        for color in declared):
            continue
        label=variant if fine_match.title_shape({"title":variant}) else title+" "+variant
        patterns=[name for name,rule in knowledge.PATTERNS.items() if re.search(rule,variant)]
        if not patterns:
            patterns=[name for name,rule in knowledge.PATTERNS.items() if re.search(rule,title)]
        if re.search(r"太阳纹|放射纹|放射刻线",variant+" "+title):
            patterns.append("放射纹")
        requested=target.get("color","")
        catalog_color=next((color for color in declared if appearance.compatible_color(requested,color)),requested)
        item={"title":label,"color":catalog_color,"tags":{"pattern":patterns}}
        measured=fine_match.inspect_catalog(image,role,catalog_color)
        review=fine_match.compare(target,item,role,{"usable":True},surface=measured)
        if review["accepted"] and (best is None or review["score"]>best[0]):
            best=(review["score"],[variant] if variants else [],review)
    return best


def verify_attributes(query, detail):
    target={"color":query.look.color,"shape":query.look.shape,"pattern":query.look.pattern,"strict":True}
    results=[]
    for link,variants in photos(detail,query.look,query.role,query.divided,True):
        image=download(link)
        if image is None:
            continue
        checked=supplier_check(image,detail.get("title",""),variants,target,query.role)
        if checked:
            score, matched, review=checked
            results.append((score,image,matched,review))
    if not results:
        return None
    _, image, variants, check=max(results,key=lambda row:row[0])
    difference = "，供货图偏香槟金" if check["target"].get("color")=="金" and check.get("actualColor")=="香槟金" else ""
    return {"preview":thumbnail(image),"variants":variants,
            "verification":"实拍相近"+"、".join(check["checks"])+difference+"，规格和货源待确认"}


class Matcher:
    def __init__(self, query, gallery):
        from PIL import Image

        with Image.open(BytesIO(query.image)) as photo:
            tile = vision.rgb_image(photo)
        self.query = query
        self.look = query.look or appearance.Appearance()
        self.target = {}
        if query.precision:
            self.target = fine_match.reference_surface(tile,query.role,{"color":self.look.color,"shape":self.look.shape,"appearancePattern":self.look.pattern})
            self.target.update(color=self.look.color,shape=self.look.shape,pattern=self.look.pattern,strict=True)
        self.session = gallery.load()[3] if gallery.ready else None
        self.rim = query.role in appearance.PLATES and self.look.shape in appearance.ROUND
        view = appearance.isolated_rim(tile) if self.rim else tile
        self.vector = vision.features(self.session, [view])[0]

    def verify(self, detail):
        import numpy as np

        role, look = self.query.role, self.look
        criteria = dict(self.query.refinement)
        prepared = []
        for link, variants in photos(detail, look, role, self.query.divided, self.query.focused):
            image = download(link)
            if image is None:
                continue
            precise=None
            if self.query.precision:
                precise=supplier_check(image,detail.get("title",""),variants,self.target,role)
                if not precise:
                    continue
                _, variants, check=precise
            if role in appearance.PLATES:
                candidate, cropped = appearance.plate_profile(image, catalog=True, role=role)
                if not criteria and not self.query.precision and appearance.conflicts(look, candidate):
                    continue
                if not self.query.precision and look.color in appearance.WARM and candidate.color not in appearance.WARM:
                    continue
                if not self.query.precision and look.pattern == "放射纹" and candidate.pattern != look.pattern:
                    continue
            else:
                candidate, cropped = appearance.Appearance(), vision.trim(image)
            if criteria and not any(appearance.refinement_matches(criteria, {}, label, candidate)
                                    for label in (variants or [detail.get("title") or ""])):
                continue
            view = appearance.isolated_rim(cropped) if self.rim else cropped
            prepared.append((view, image, candidate, variants, precise))
        if not prepared:
            return None
        vectors = vision.features(self.session, [view for view, _, _, _, _ in prepared])
        accepted = []
        for similarity, (_, image, candidate, variants, precise) in zip(vectors @ self.vector / 2, prepared):
            cues = []
            if look.color and candidate.color and appearance.compatible_color(look.color, candidate.color):
                cues.append(("供货图偏香槟金" if look.color == "金" and candidate.color == "香槟金"
                             else "色调接近"))
            if look.shape and candidate.shape and not appearance.conflicts(look, candidate):
                cues.append("器型接近")
            if look.pattern and look.pattern == candidate.pattern:
                cues.append(look.pattern + "接近")
            # Colour and ornament on the isolated surface provide extra evidence when the camera angles differ.
            floor = .59
            if self.rim:
                floor = .58 if len(cues) >= 2 else .65
            if precise:
                difference = "供货图偏香槟金" if precise[2]["target"].get("color")=="金" and precise[2].get("actualColor")=="香槟金" else ""
                cues = ["实拍相近"+"、".join(precise[2]["checks"]), *([difference] if difference else []), "规格和货源待确认"]
                floor = .52
            if similarity < floor:
                continue
            accepted.append((float(similarity) + .045 * len(cues), image, variants, cues))
        if not accepted:
            return None
        score, photo, variants, cues = max(accepted, key=lambda row: row[0])
        return score, {"preview": thumbnail(photo), "variants": variants,
                       "verification": " · ".join(cues) or "商品图外观接近"}
