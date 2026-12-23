"""Review observable references, serving dimensions and catalog photographs before set ranking."""
from collections import Counter, defaultdict
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re

import appearance_cache
import boards
import database as store
import catalog_knowledge as knowledge
import product_visual_search as images
import similar_appearance as appearance
import fine_match
import size_matching


PLATES = {"plate", "share", "side", "tray", "soup"}
COLOR_ALIASES = {"深灰": "灰", "香槟金": "金", "青": "绿"}
PALE = {"白", "米白"}
DARK = {"黑", "灰"}
WARM = {"金", "黄", "橙", "棕"}
COLOR_NAMES = {"灰": "炭灰", "黑": "墨黑", "金": "暖金", "蓝": "海蓝", "绿": "青绿", "棕": "暖棕"}
DUMPLINGS = re.compile(r"小笼|小籠|蒸饺|蒸餃|饺子|餃子|包子|蒸包|锅贴|鍋貼|生煎|点心|dumpling|xiaolongbao|xiao\s+long\s+bao|\bbao\b|potstickers?|har\s+gow|dim\s+sum|steamed\s+buns?", re.I)
ASIAN = re.compile(r"小笼|小籠|中[式餐]|包子|日式|拉面|寿司|壽司|韩式|亞洲|亚洲|dumpling|xiaolongbao|xiao\s+long\s+bao|potsticker|ramen|udon|wonton|chow\s*mein|bok\s*choy|\bbao\b|sushi|korean|chinese|japanese", re.I)
COLD_DRINK = re.compile(r"冷饮|冷飲|果茶|奶茶|冰沙|冰饮|冰飲|气泡水|氣泡水|果汁|冰咖啡|奶昔|smoothies?|boba|milk\s*tea|fruit\s*tea|cold\s*(?:drink|tea|brew)|iced\s*(?:tea|coffee)|sparkling|lemonade|juice|milkshake|soft\s+drink", re.I)

# Service ranges are inferred only when the customer has provided no actual measurement.
SERVING_RANGES = {
    "plate": (8.5, 14, 0, 0), "share": (9, 15, 0, 0), "side": (4, 8.5, 0, 0),
    "rice": (3.5, 6, 120, 500), "bowl": (3.5, 6.5, 100, 650),
    "noodle": (7.2, 11, 650, 2300), "soup": (5.5, 10, 420, 1800),
    "sauce": (2, 4.8, 0, 250), "cup": (0, 0, 80, 320), "water": (0, 0, 300, 700),
}
IDEAL_RANGES = {"plate": (11, 13), "share": (10, 13.8), "side": (5, 7.5),
    "rice": (4, 5.5), "bowl": (4, 5.5), "noodle": (8, 10), "soup": (6.5, 9), "sauce": (2.5, 4)}
IDEAL_VOLUME = {"water": (350, 550), "rice": (160, 400), "bowl": (150, 400),
                "noodle": (900, 1800), "soup": (600, 1400), "cup": (120, 250)}


def color_family(color):
    if color in DARK:
        return "dark"
    if color in WARM:
        return "warm"
    if color in PALE:
        return "pale"
    return color


def area(piece):
    x0, y0, x1, y1 = piece["box"]
    return (x1-x0)*(y1-y0)/1_000_000


def body_color(photo, role):
    """Sample the lower visible body of cups/bowls, away from food or flowers."""
    import cv2
    import numpy as np
    hsv = cv2.cvtColor(np.asarray(photo.resize((80, 80))), cv2.COLOR_RGB2HSV)
    hue, saturation, light = hsv[45:70, 16:64].reshape(-1, 3).T
    visible = (saturation >= 24) & (light >= 30)
    choices = [(name, float(((hue >= low) & (hue < high) & visible).mean()))
               for name, low, high in (("绿",40,95),("蓝",95,127),("紫",127,165),("橙",9,20))]
    name, strength = max(choices, key=lambda pair: pair[1])
    if strength >= .56 and (role == "bowl" or name != "橙" or np.median(saturation) > 70):
        return name
    return ""


def refine_reference_context(visual, queries, pdf_image=None):
    """Preserve distinct main-piece designs rather than averaging room/background colors."""
    if not visual or not queries:
        return visual, queries
    from PIL import Image
    updated, primary, objects = [], [], defaultdict(list)
    sources = {entry["number"]: entry for entry in visual.get("referenceSources", [])}
    for order, (path, page, pieces) in enumerate(queries, 1):
        number = next((obj.get("reference_no") for obj in pieces if obj.get("reference_no")), order)
        if sources.get(number, {}).get("scene") == "餐厅环境":
            updated.append((path, page, pieces)); continue
        try:
            raw = pdf_image(path.read_bytes(), page) if page and pdf_image else path.read_bytes()
            with Image.open(BytesIO(raw)) as opened:
                photo = images.rgb_image(opened)
            photo.thumbnail((1200,1200))
        except (OSError, ValueError):
            updated.append((path,page,pieces)); continue
        refined=[]
        valid = [obj for obj in pieces if images.valid_box(obj.get("box"))]
        for obj in appearance.focus_order(valid):
            crop=images.crop(photo,obj["box"])
            if crop is None:
                refined.append(obj); continue
            new=dict(obj)
            role=new["role"]
            if not new.get("catalogReview") and not new.get("focused"):
                if role in PLATES:
                    look,_=appearance.plate_profile(crop,new.get("shape",""),role=role)
                    if look.color:
                        new["color"]=COLOR_ALIASES.get(look.color,look.color)
                        new["appearanceColor"]=look.color
                    if look.shape:
                        new["shape"]={"近圆形":"圆形","方形":"正方形"}.get(look.shape,look.shape)
                    if look.pattern:
                        new["appearancePattern"]=look.pattern
                        if look.pattern in knowledge.PATTERNS:
                            new["pattern"]=list(dict.fromkeys([look.pattern,*new.get("pattern",[])]))
                elif role in {"bowl","rice","cup","water"}:
                    color=body_color(crop,role)
                    if color:
                        new["color"]=color
            new["reference_no"]=number
            new["page"]=page
            isolated = (new.get("catalogReview") or new.get("focused") or
                        (sources.get(number,{}).get("scene")=="餐具特写" and area(new)>.86))
            if isolated:
                measured=fine_match.inspect_catalog(crop,role,new.get("color",""))
                new["precision"]={**measured,"color":new.get("color") or measured.get("color",""),
                                  "shape":new.get("shape") or measured.get("shape",""),
                                  "pattern":new.get("appearancePattern") or next(iter(new.get("pattern",[])),measured.get("pattern",""))}
                new["isolatedReference"]=True
            else:
                new["precision"]=fine_match.reference_surface(crop,role,new)
            visible=new["precision"]
            if visible.get("shape") and not new.get("shape"):
                new["shape"]={"近圆形":"圆形"}.get(visible["shape"],visible["shape"])
            if visible.get("color"):
                new["color"]=COLOR_ALIASES.get(visible["color"],visible["color"])
            if visible.get("pattern"):
                new["appearancePattern"]=visible["pattern"]
                if visible["pattern"] in knowledge.PATTERNS:
                    new["pattern"]=list(dict.fromkeys([visible["pattern"],*new.get("pattern",[])]))
            if new.get("primary") and role in {"plate","share","soup"} and area(new)>=.12 and new.get("color"):
                primary.append({**new,"reference":number,"prominence":area(new)})
            objects[role].append(new)
            refined.append(new)
        updated.append((path,page,refined or pieces))
    if not primary and not objects:
        return visual, queries
    by_family={}
    for piece in primary:
        family=color_family(piece["color"])
        old=by_family.get(family)
        # Strong ornament and size break ties inside a family of reference dishes.
        ornament = piece.get("appearancePattern")
        strength = piece["prominence"] + (.35 if ornament in {"斑点纹","石纹","放射纹"} else .07 if ornament else 0)
        if old is None or strength>old[0]:
            by_family[family]=(strength,piece)
    leads=[row[1] for family,row in by_family.items() if family!="pale"]
    leads += [row[1] for family,row in by_family.items() if family=="pale"]
    leads=leads[:3]
    pieces={p["role"]:dict(p) for p in visual.get("pieces",[])}
    for role, rows in objects.items():
        votes=Counter(r.get("color") for r in rows if r.get("color"))
        if not votes:
            continue
        current=pieces.setdefault(role,{"role":role,"shape":"","pattern":[],"form":[]})
        current["color"]=votes.most_common(1)[0][0]
    accessory={role: [color for color,_ in Counter(p.get("color") for p in rows if p.get("color")).most_common(3)]
               for role, rows in objects.items() if role not in {"plate","share","tray","soup"}}
    # Multiple examples of differently colored dinner plates are design options, not a single global palette.
    palette=list(dict.fromkeys([*(p["color"] for p in leads),
                               *(color for values in accessory.values() for color in values),*visual.get("palette",[])]))[:8]
    return {**visual,"pieces":list(pieces.values()),"palette":palette,
            "designReferences":leads,"referenceMainPieces":primary,"referenceAccessoryColors":accessory,
            "precisionObjects":[obj for group in objects.values() for obj in group]},updated


def design_ideas(ideas, visual, customer, pinned, theme):
    sources=(visual or {}).get("designReferences",[])
    if len(sources)<2 or pinned or theme or customer["colors"] or customer["role_colors"].get("plate") or customer["role_colors"].get("share"):
        return ideas
    directions=[]
    accessories=(visual or {}).get("referenceAccessoryColors",{})
    accents=accessories.get("bowl",[]) + accessories.get("cup",[])
    for source in sources:
        color=source["color"]
        near= ["黑","棕"] if color in WARM else ["灰","黑"] if color=="蓝" else ["黑","灰"] if color in DARK else ["灰","黑"]
        palette=list(dict.fromkeys([color,*near,*accents,"白"]))[:4]
        pattern=source.get("appearancePattern") or next(iter(source.get("pattern",[])),"")
        name=COLOR_NAMES.get(color,color+"色")+(pattern or "主件")
        directions.append({"name":name,"palette":palette,"reference":source["reference"],"primaryColor":color,
                           "referenceObject":source,"reason":f"以参考图 {source['reference']} 的{source.get('appearanceColor') or color}色主件"+(f"及{pattern}" if pattern else "")+"为配套依据。"})
    return (directions + ideas)[:len(ideas)]


def direction_colors(direction, visual, role, focus):
    if not direction.get("primaryColor"):
        return []
    main=direction["primaryColor"]
    accessory=(visual or {}).get("referenceAccessoryColors",{})
    if role==focus:
        return [main]
    if role in ("plate","share","noodle","side"):
        return list(dict.fromkeys([main,*( ["棕","橙","黄","黑"] if main in WARM else ["灰","黑"] )]))
    if role=="soup":
        # A separate pale soup vessel is justified when the references actually contain one.
        pale=[p["color"] for p in (visual or {}).get("referenceMainPieces",[]) if p["color"] in PALE]
        return list(dict.fromkeys([*pale,main,"灰","黑","白"]))
    if role in ("rice","bowl","sauce"):
        return list(dict.fromkeys([*accessory.get("bowl",[]),main,"黑"]))
    if role=="cup":
        return list(dict.fromkeys([*accessory.get("cup",[]),"黑","灰"]))
    if role=="water":
        return ["棕","橙","黄","透明"] if main in WARM else ["透明","灰"]
    return list(dict.fromkeys([main,"黑","灰", *( ["棕"] if main in WARM else [] )]))


def direction_fit(item, role, focus, direction, visual, written_colors):
    if written_colors or not direction.get("primaryColor"):
        return 0
    wanted=direction_colors(direction,visual,role,focus)
    color=item.get("color","")
    strength=4 if color in wanted[:1] else 3 if color in wanted[1:] else 2 if wanted and color_family(color)==color_family(wanted[0]) else 0
    if role==focus and wanted and color_family(color)==color_family(wanted[0]):
        strength=max(strength,4)
    spotted=item.get("_photo_reviews",{}).get(role,{}).get("colorSignals",{})
    # Reject confusing series labels in the main rank: visible dark/blue/warm surfaces must really occur on the photo.
    if spotted and wanted and role in {focus, "share", "noodle", "side", "rice", "sauce", "cup", "water", "soup"}:
        family=color_family(wanted[0]);strong=spotted.get(family,0)
        if role == focus:
            # The visible serving surface matters more than a tiny colored rim or a series name.
            strength += round(18 * strong)
            if family not in {"pale", "透明"}:
                strength -= round(10 * spotted.get("pale", 0))
            if wanted[0] == "金":
                strength += round(10 * spotted.get("gold", 0))
        elif role == "water":
            # Clear and warm-tinted beverage cups are distinct from green/blue glass.
            unwanted = max(spotted.get("绿", 0), spotted.get("蓝", 0), spotted.get("红", 0))
            strength += round(10 * spotted.get("warm", 0)) if wanted[0] in WARM else 0
            strength -= round(10 * unwanted)
        elif strong >= .40:
            strength += 4
        elif strong >= .22:
            strength += 2
        elif family not in {"pale", "透明"} and spotted.get("pale", 0) >= .62:
            strength -= 7
    if role==focus:
        source=direction.get("referenceObject",{})
        shape=source.get("shape")
        round_wanted=shape=="圆形" or (not shape and source.get("box") and .65<=(source["box"][2]-source["box"][0])/max(1,source["box"][3]-source["box"][1])<=1.65)
        title=item.get("title","")
        if round_wanted:
            if item.get("shape")=="圆形" or re.search(r"圆[盘碟]|帽形盘",title):strength+=3
            elif re.search(r"长方|长盘|方盘|船|鱼盘|带柄|分格|半圆",title):strength-=4
        review = item.get("_photo_reviews", {}).get(role, {})
        patterns = set(source.get("pattern", []))
        if source.get("appearancePattern"):
            patterns.add(source["appearancePattern"])
        if patterns & set(item.get("tags", {}).get("pattern", [])):
            strength += 3
        if review.get("pattern") in patterns:
            strength += 5
        actual=size_matching.catalog_dimensions(item)
        if role=="plate" and len(actual)>=2:
            if 1<=actual[-1]<=4.2:strength+=2
            elif actual[-1]>5.5:strength-=2
    return strength


def menu_text(visual):
    return " ".join(d["label"] for d in (visual or {}).get("menu",[]))


def service_roles(visual, requirements=""):
    if not (visual or {}).get("menu"):
        return set()
    text=menu_text(visual)+" "+requirements
    roles=set(visual.get("menu_roles",[]))
    if DUMPLINGS.search(text):
        roles.update({"share","sauce"})
    if "rice" in roles or "side" in roles or "share" in roles:
        roles.add("plate")
    if roles & {"noodle","soup"}:
        roles.add("spoon")
    if ASIAN.search(text):
        roles.update({"sticks","rest"})
    if COLD_DRINK.search(text):
        roles.add("water")
    visible={p["role"] for p in visual.get("pieces",[])}
    roles |= visible & {"cup","water","tray","fork","knife","rest","spoon","sticks"}
    if "share" in roles and (visual.get("designReferences") or "tray" in visible):
        roles.add("tray")
    if "sauce" in roles and "rice" in roles:
        roles.discard("bowl")
    return roles


def confirmed_volume(item):
    return item.get("volume") if item.get("volume_ok") else None


def size_consistent(role,item):
    inches=item.get("inches") if item.get("inch_ok") else None
    actual=size_matching.catalog_dimensions(item)
    if not inches or not actual or role in {"sticks","rest","spoon","fork","knife","tray"}:
        return True
    primary=max(actual) if role in {"plate","share","side","sauce","rice","bowl","noodle","soup"} else actual[0]
    ratio=primary/(inches*2.54)
    if role in {"plate","share"} and item.get("shape") in {"圆形","正方形","椭圆形","待核形状"}:
        return .84<=ratio<=1.20
    return .60<=ratio<=1.55


def serving_candidates(role, rows, visual, has_explicit_size=False):
    """Do not silently fill a needed drink/bowl position with an unsuitable tiny item."""
    if not (visual or {}).get("menu") or has_explicit_size:
        return rows
    if role in {"spoon","fork","knife","rest"}:
        accepted=[]
        for item in rows:
            actual=size_matching.catalog_dimensions(item)
            if role=="rest" and actual and max(actual)>12:continue
            if role in {"spoon","fork","knife"} and len(actual)>=2 and max(actual)/max(.1,sorted(actual)[-2])<1.65:continue
            accepted.append(item)
        return accepted
    if role not in SERVING_RANGES:
        return rows
    if role=="water" and not COLD_DRINK.search(menu_text(visual)):
        return rows
    minimum,maximum,min_volume,max_volume=SERVING_RANGES[role]
    accepted=[]
    for item in rows:
        if not size_consistent(role,item):continue
        length=size_matching.primary_inches(item)
        volume=confirmed_volume(item)
        if minimum and length is not None and not minimum<=length<=maximum:continue
        if role=="water" and (volume is None or re.search(r"公道杯|分茶|分酒|茶海|奶罐|量杯|酒壶|茶壶|调味|奶盅|手冲",item["title"])):continue
        if role in {"plate","share"}:
            actual=size_matching.catalog_dimensions(item)
            max_depth=4.8 if role=="plate" else 5.5
            if len(actual)>=2 and actual[-1]>max_depth and (len(actual)>=3 or item.get("shape") in {"圆形","正方形","椭圆形"} or actual[-1]<12):
                continue
        if role=="side" and re.search(r"分格|(?:[二三四五六七八九2-9]|两)格|分隔|杯托|杯碟",item["title"]):continue
        if role=="noodle" and re.search(r"异形|配件|碗盖|底座",item["title"]):continue
        if volume is not None and (min_volume and volume<min_volume or max_volume and volume>max_volume):continue
        if role=="rice" and re.search(r"旋风|异形大|船|带柄|有柄|单耳|双耳|分格|盘盖",item["title"]):continue
        if role=="plate" and re.search(r"船形|鱼盘|分格|带柄|配件|底盘",item["title"]):continue
        accepted.append(item)
    return accepted


def serving_fit(role,item,visual):
    if not (visual or {}).get("menu"):
        return 0
    length=size_matching.primary_inches(item);volume=confirmed_volume(item)
    lower,upper=IDEAL_RANGES.get(role,(0,0))
    low,high=IDEAL_VOLUME.get(role,(0,0))
    return 2*bool(lower and length is not None and lower<=length<=upper)+2*bool(low and volume is not None and low<=volume<=high)


@lru_cache(maxsize=4096)
def image_review(path, modified, role):
    """Conservative silhouette check of a short-listed real catalog photograph."""
    import cv2
    import numpy as np
    from PIL import Image
    try:
        with Image.open(path) as opened:
            photo=images.rgb_image(opened)
        photo.thumbnail((224,224))
    except (OSError,ValueError):
        return {"usable":False,"quality":0,"detail":"图册实拍无法读取"}
    rgb=np.asarray(photo,dtype=np.int16);height,width=rgb.shape[:2]
    if min(width,height)<18:
        return {"usable":False,"quality":0,"detail":"图册图片过小"}
    pixels=np.concatenate([rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]])
    bg=np.median(pixels,axis=0)
    if min(bg)<210 or max(bg)-min(bg)>25:
        # Background is not reliably separable, so retain the original catalog record.
        return {"usable":True,"quality":1,"detail":"图册背景复杂，需结合原图确认"}
    threshold=12 if role in {"fork","knife"} else 27
    mask=(np.max(np.abs(rgb-bg),axis=2)>threshold).astype(np.uint8)
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    components=[(cv2.contourArea(c),c) for c in contours if cv2.contourArea(c)>=max(5,width*height*.002)]
    components.sort(key=lambda val:-val[0]);total=width*height
    if not components:
        return {"usable":True,"quality":1,"detail":"浅色单品轮廓需结合图册确认"}
    largest=components[0][0]
    if role in {"fork","knife","spoon"}:
        slender=[]
        for a,c in components:
            if a/total<max(.006,largest/total*.18):continue
            box=cv2.minAreaRect(c)[1]
            if min(box)>0:slender.append(max(box)/min(box))
        if max(slender,default=0)<(2.8 if role in {"fork","knife"} else 1.65) and largest/total>.10:
            return {"usable":False,"quality":0,"detail":"图册主体轮廓与细长餐具不符"}
    if role in {"plate","share","side","sauce","bowl","rice","soup","noodle","cup","water"} and largest/total<.12 and len(components)>=5 and mask.mean()>.10:
        return {"usable":False,"quality":0,"detail":"图册图片主要为文字或零碎内容"}
    hsv=cv2.cvtColor(rgb.astype(np.uint8),cv2.COLOR_RGB2HSV)
    h,s,v=hsv.reshape(-1,3).T
    # Fill enclosed silhouettes so uncolored (including white) interiors count.
    subject = np.zeros_like(mask)
    for component_area, contour in components:
        if component_area >= .25 * largest:
            cv2.drawContours(subject, [cv2.convexHull(contour)], -1, 1, -1)
    foreground = subject.reshape(-1) != 0
    h,s,v=h[foreground],s[foreground],v[foreground]
    color_signals={}
    if len(h)>=24:
        pure=(s>=30)&(v>=45)
        color_signals={name:float(((h>=low)&(h<high)&pure).mean()) for name,low,high in (
            ("gold",18,43),("绿",43,92),("蓝",92,130),("紫",130,163),("红",0,8))}
        color_signals["gold"] = float(((h >= 18) & (h < 43) & (s >= 96) & (v >= 72)).mean())
        color_signals["warm"]=float((((h<=43)|(h>=170))&pure).mean())
        color_signals["dark"]=float((v<125).mean())
        color_signals["pale"]=float(((v>=175)&(s<25)).mean())
    quality=2
    if role in {"cup","water","spoon","fork","knife"} and len(components)>1 and components[1][0]/largest>.18:
        # A small cup displayed alongside a bowl or other utensil is an ambiguous
        # product image. Prefer single-item photographs where available.
        quality=1
    if len(components)>1 and components[1][0]/largest>.35:
        # Same-color multiple specifications are valid, but independent color samples can be ambiguous.
        masks=[]
        for _,c in components[:3]:
            region=np.zeros((height,width),np.uint8);cv2.drawContours(region,[c],-1,1,-1)
            sampled=rgb[(region!=0)&(mask!=0)]
            if len(sampled):masks.append(np.median(sampled,axis=0))
        if len(masks)>=2 and max(float(np.linalg.norm(a-b)) for a in masks for b in masks)>90:
            quality=1
    pattern = ""
    if role in {"plate", "share", "side", "soup"}:
        profile, _ = appearance.plate_profile(photo, catalog=True, role=role)
        pattern = profile.pattern
    return {"usable":True,"quality":quality,"colorSignals":color_signals,"pattern":pattern,"detail":"实拍主体轮廓已核对" if quality==2 else "图册含不同颜色或角度的陈列，需核对选中版本"}


def review_photo(item,role):
    path=images.photo_path(store.ROOT/"web",item.get("photo"))
    if not path:
        return {"usable":False,"quality":0,"detail":"缺少仓库实拍文件"}
    try:
        return appearance_cache.measure("quality", path, role, "", lambda stamp: image_review(str(path),stamp,role))
    except OSError:return {"usable":False,"quality":0,"detail":"图册实拍无法读取"}
