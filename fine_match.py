"""Compare tableware geometry, surface colour and ornament independently.

Coarse retrieval supplies candidates. Every clearly observed reference facet is
then checked against real product photos and corroborating catalog information.
"""
from collections import Counter
from functools import lru_cache
import math
import re

import appearance_cache
import boards
import catalog_knowledge as knowledge
import database as store
import product_visual_search as vision
import similar_appearance as appearance
import size_matching


ROUND = {"圆形", "近圆形"}
DARK = {"黑", "灰", "深灰"}
PALE = {"白", "米白"}
WARM = {"金", "香槟金", "黄", "橙", "棕"}
PLATE_ROLES = {"plate", "share", "side", "soup"}
ANGLE = re.compile(r"六[边角方]|八[边角方]|五边|多边|长方|正方|三角|方[盘碟]|四方|长[条盘]|梯形")
ROUND_TITLE = re.compile(r"圆[盘碟碗]|圆形|帽形盘|圆平盘")
IRREGULAR = re.compile(r"不规则|异[形型]|心形|花瓣|花形|荷叶|月牙|波浪|梅花|贝壳")
BOLD = {"木纹", "编织纹", "花卉纹", "卡通图案", "几何图案", "撞色/双色", "描边/色边"}
STONE = {"斑点纹", "石纹", "细颗粒纹", "砂纹", "麻面"}
PLAIN = {"素面", "细颗粒纹", "砂纹"}
PATTERN_NAME = {"放射纹":"放射纹", "太阳纹":"放射纹", "细颗粒纹":"细颗粒纹", "砂纹":"细颗粒纹", "麻面":"细颗粒纹"}


def family(color):
    if color in DARK:
        return "dark"
    if color in PALE:
        return "pale"
    if color in WARM:
        return "warm"
    return color


def ellipse_shape(mask):
    """Fit the visible perimeter, ignoring segments clipped by the frame."""
    import cv2
    import numpy as np

    contour, *_ = cv2.findContours(mask.astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contour:
        return ""
    edge = max(contour, key=cv2.contourArea).reshape(-1, 2).astype("float32")
    height, width = mask.shape
    visible = edge[(edge[:,0]>2) & (edge[:,0]<width-3) & (edge[:,1]>2) & (edge[:,1]<height-3)]
    if len(visible) < 28:
        return ""
    try:
        (cx,cy),(diam1,diam2),angle = cv2.fitEllipse(visible)
    except cv2.error:
        return ""
    if not 0.48*min(width,height) <= min(diam1,diam2) or max(diam1,diam2)>2.5*max(width,height):
        return ""
    radians = np.deg2rad(angle)
    centered = visible - (cx,cy)
    x = (centered[:,0]*np.cos(radians)+centered[:,1]*np.sin(radians))/(diam1/2)
    y = (-centered[:,0]*np.sin(radians)+centered[:,1]*np.cos(radians))/(diam2/2)
    radii = np.sqrt(x*x+y*y)
    bins = np.unique(np.floor((np.arctan2(y,x)+np.pi)/(np.pi/12)).astype(int))
    if len(bins)<8 or np.quantile(np.abs(radii-1),.80)>.105:
        return ""
    if max(diam1,diam2)/min(diam1,diam2)<=1.65:
        return "圆形"
    return ""


def hue_masks(rgb):
    import cv2
    import numpy as np
    h,s,v = cv2.split(cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV))
    chroma = (s>=34)&(v>=43)
    return {
        "dark": (v<=155)&(s<=83), "pale": (v>=174)&(s<=32),
        "蓝": (h>=91)&(h<132)&chroma, "绿": (h>=39)&(h<96)&chroma,
        "紫": (h>=130)&(h<164)&chroma, "红": ((h<8)|(h>=166))&chroma,
        "warm": ((h<44)|(h>=170))&chroma,
        "gold": (h>=15)&(h<=43)&(s>=77)&(v>=75),
        "橙": (h>=7)&(h<22)&chroma, "黄": (h>=17)&(h<44)&chroma
    }


def measure(rgb, region, color=""):
    """Use the full visible surface for coverage and its relevant pixels for hue."""
    import cv2
    import numpy as np

    masks = hue_masks(rgb)
    signals = {key: round(float(values[region].mean()),3)
               for key, values in masks.items()} if np.count_nonzero(region)>20 else {}
    label = family(color)
    preferred = masks.get(label)
    sample = region & preferred if preferred is not None else region
    if np.count_nonzero(sample)<max(20,.2*np.count_nonzero(region)):
        sample=region
    if not np.count_nonzero(sample):
        return {"signals":signals,"lab":[],"texture":[]}
    lab=cv2.cvtColor(rgb,cv2.COLOR_RGB2LAB).astype("float32")
    median=np.median(lab[sample],axis=0)
    # OpenCV's Lab stores L* on a 0..255 scale and offsets a*,b* by 128.
    lab_value=[round(float(median[0])*100/255,1),round(float(median[1])-128,1),round(float(median[2])-128,1)]
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY).astype("float32")
    residual=np.abs(gray-cv2.GaussianBlur(gray,(0,0),1.2))
    inner=cv2.erode(sample.astype("uint8"),np.ones((5,5),np.uint8))!=0
    if np.count_nonzero(inner)<40:
        inner=sample
    gradient_x=cv2.Sobel(gray,cv2.CV_32F,1,0)
    gradient_y=cv2.Sobel(gray,cv2.CV_32F,0,1)
    gx=gradient_x[inner]; gy=gradient_y[inner]
    coherence=math.hypot(float((gx*gx-gy*gy).sum()),float((2*gx*gy).sum()))/max(1.,float((gx*gx+gy*gy).sum()))
    texture=[round(float(np.quantile(residual[inner],p)),2) for p in (.5,.75,.90)]
    texture.append(round(coherence,3))
    return {"signals":signals,"lab":lab_value,"texture":texture}


def plate_pixels(photo,color,catalog):
    """Separate plate surfaces from white listing backgrounds and food."""
    import cv2
    import numpy as np
    from PIL import Image

    subject=appearance.catalog_subject(photo,"plate") if catalog else photo
    rgb=np.asarray(subject.resize((224,224),Image.Resampling.LANCZOS))
    y,x=np.mgrid[-1:1:224j,-1:1:224j]
    r=x*x+y*y
    ring=(r>=.31)&(r<=.86)
    if catalog:
        # Enclosed pale centers are part of the dish and must count toward its hue.
        pixels=rgb.astype("int16")
        corners=np.concatenate((pixels[:10,:10].reshape(-1,3),pixels[:10,-10:].reshape(-1,3),
                                pixels[-10:,:10].reshape(-1,3),pixels[-10:,-10:].reshape(-1,3)))
        bg=np.median(corners,axis=0)
        if min(bg)>=220 and max(bg)-min(bg)<=23:
            mask=(np.max(np.abs(pixels-bg),axis=2)>24).astype("uint8")
            mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((5,5),np.uint8))
            contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
            if contours:
                largest=max(contours,key=cv2.contourArea)
                if cv2.contourArea(largest)>=rgb.shape[0]*rgb.shape[1]*.12:
                    cv2.drawContours(mask,[cv2.convexHull(largest)],-1,1,-1)
                    ring&=mask!=0
    else:
        relevant=hue_masks(rgb).get(family(color))
        if relevant is not None and relevant[ring].mean()>=.25:
            # The reference may contain food at center and a white table around its perimeter.
            ring &= relevant
    return rgb,ring,subject


def reference_surface(photo,role,observed):
    import cv2
    import numpy as np
    from PIL import Image

    color=observed.get("appearanceColor") or observed.get("color","")
    shape=observed.get("shape","")
    pattern=observed.get("appearancePattern") or next(iter(observed.get("pattern",[])),"")
    if role in PLATE_ROLES:
        rgb,region,_=plate_pixels(photo,color,False)
        if not shape:
            # Saturated or dark rims provide reliable arcs even when cut off by the camera.
            masks=hue_masks(rgb)
            mask=masks.get(family(color))
            if mask is not None:
                mask=cv2.morphologyEx(mask.astype("uint8"),cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
                shape=ellipse_shape(mask)
        facts=measure(rgb,region,color)
        if not pattern and facts["texture"]:
            mid, upper, peaks, coherence=facts["texture"]
            if upper>=2.0 and coherence<=.58:
                pattern="细颗粒纹"
            elif upper<2.4:
                pattern="素面"
        return {"color":color,"shape":shape,"pattern":pattern,**facts}
    rgb=np.asarray(photo.resize((160,160),Image.Resampling.LANCZOS))
    # The lower body excludes flowers/food inside bowls and most highlights at the lip.
    region=np.zeros(rgb.shape[:2],bool)
    if role in {"bowl","rice","cup","water"}:
        region[86:135,27:133]=True
        signals=hue_masks(rgb)
        possible=[(label,float(signals[label][region].mean())) for label in ("绿","蓝","warm","dark","pale","紫")]
        chromatic = [(key, ratio) for key, ratio in possible if key in {"绿","蓝","warm","紫"}]
        key, ratio = max(chromatic, key=lambda value:value[1])
        if ratio >= (.24 if role in {"bowl","rice"} and key=="绿" else .32 if role in {"bowl","rice"} else .52):
            color = "棕" if key == "warm" else key
        else:
            neutral, strength = max(possible, key=lambda value:value[1])
            if strength >= .55:
                color = {"dark":"深灰","pale":"白","warm":"棕"}.get(neutral,neutral)
    else:
        region[20:140,20:140]=True
    return {"color":color,"shape":shape,"pattern":pattern,**measure(rgb,region,color)}


def title_shape(item):
    title=item.get("title","")
    if ANGLE.search(title):
        if "长" in title or "矩形" in title:
            return "长方形"
        if re.search(r"正方|四方|方盘|方碟",title):
            return "正方形"
        return "多边形"
    if IRREGULAR.search(title):
        return "近圆形" if ROUND_TITLE.search(title) else "异形"
    if ROUND_TITLE.search(title):
        return "圆形"
    shape=item.get("shape","")
    return shape if shape in knowledge.SHAPES or shape in ROUND else ""



def radial_top(photo):
    """Detect a prominent straight-line radial decoration on an isolated top view."""
    import cv2
    import numpy as np
    from PIL import Image
    preview=photo.copy()
    preview.thumbnail((400,400))
    pixels=np.asarray(preview,dtype="int16")
    bg=np.median(np.concatenate((pixels[0],pixels[-1],pixels[:,0],pixels[:,-1])),axis=0)
    if min(bg)<215:
        return False
    mask=(np.max(np.abs(pixels-bg),axis=2)>22).astype("uint8")
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours,key=cv2.contourArea,reverse=True)[:3]:
        x,y,w,h=cv2.boundingRect(contour)
        if min(w,h)<26 or not .76<=w/h<=1.30:
            continue
        image=preview.crop((x,y,x+w,y+h)).resize((180,180),Image.Resampling.LANCZOS)
        gray=cv2.GaussianBlur(cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2GRAY),(3,3),.8)
        yy,xx=np.mgrid[-1:1:180j,-1:1:180j]
        edge=cv2.Canny(gray,55,110)*((xx*xx+yy*yy<.82).astype("uint8"))
        lines=cv2.HoughLinesP(edge,1,np.pi/180,threshold=24,minLineLength=40,maxLineGap=4)
        if lines is None:
            continue
        angles=set()
        for a,b,c,d in lines.reshape(-1,4):
            vx,vy=c-a,d-b
            distance=abs((90-a)*vy-(90-b)*vx)/max(1.,math.hypot(vx,vy))
            if distance<13:
                angles.add(int((math.atan2(vy,vx)%math.pi)/math.pi*12))
        if len(angles)>=4:
            return True
    return False

def inspect_catalog(photo,role,color):
    import cv2
    import numpy as np
    from PIL import Image
    photo=photo.copy()
    photo.thumbnail((560,560))
    if role in PLATE_ROLES:
        look, _=appearance.plate_profile(photo,catalog=True,role=role)
        rgb, region, _=plate_pixels(photo,color,True)
        facts=measure(rgb,region,color)
        pattern=look.pattern
        if not pattern and facts["texture"]:
            _, upper, _, coherence=facts["texture"]
            if upper>=2.0 and coherence<=.58:
                pattern="细颗粒纹"
            elif upper<2.4:
                pattern="素面"
        return {"color":look.color,"shape":look.shape,"pattern":pattern,**facts}
    crop=vision.trim(photo)
    crop=crop.resize((192,192),Image.Resampling.LANCZOS)
    rgb=np.asarray(crop)
    pixels=rgb.astype("int16")
    bg=np.median(np.concatenate((pixels[:8,:8].reshape(-1,3),pixels[:8,-8:].reshape(-1,3),pixels[-8:,:8].reshape(-1,3),pixels[-8:,-8:].reshape(-1,3))),axis=0)
    if min(bg)>=210 and max(bg)-min(bg)<=25:
        binary=(np.max(np.abs(pixels-bg),axis=2)>22).astype("uint8")
        contours,_=cv2.findContours(binary,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        mask=np.zeros(binary.shape,"uint8")
        if contours:
            largest=max(cv2.contourArea(c) for c in contours)
            for contour in contours:
                if cv2.contourArea(contour)>=max(20,.3*largest):
                    cv2.drawContours(mask,[cv2.convexHull(contour)],-1,1,-1)
        region=mask!=0
    else:
        region=np.ones(rgb.shape[:2],bool)
    ornament=""
    if role in {"rice","bowl","sauce"}:
        top,_=appearance.plate_profile(photo,catalog=True,role="plate")
        if top.pattern=="放射纹" or radial_top(photo):
            ornament="放射纹"
    return {"color":"","shape":"","pattern":ornament,**measure(rgb,region,color)}


@lru_cache(maxsize=8000)
def catalog_surface(path, stamp, role, color):
    """Memoize real product photographs across plans and requests."""
    from PIL import Image
    try:
        with Image.open(path) as opened:
            return inspect_catalog(vision.rgb_image(opened),role,color)
    except (OSError,ValueError):
        return {}


def product_surface(item,role):
    path=vision.photo_path(store.ROOT/"web",item.get("photo"))
    if not path:
        return {}
    try:
        color = item.get("color") or ""
        return appearance_cache.measure("surface", path, role, color, lambda stamp: catalog_surface(str(path),stamp,role,color))
    except OSError:
        return {}


def lab_distance(left,right):
    if not left or not right:
        return 100.
    # Lighting/camera exposure varies between restaurant photos and a catalogue.
    return math.sqrt(.60*(left[0]-right[0])**2+(left[1]-right[1])**2+(left[2]-right[2])**2)


def color_fit(target, candidate, item, role, strict):
    want=target.get("color","")
    requested=family(want)
    if not requested:
        return True,0,""
    signals=candidate.get("signals",{})
    declared=item.get("color","")
    visible=signals.get(requested,0)
    champagne = (target.get("allowChampagne") and want=="金" and candidate.get("color")=="香槟金"
                 and candidate.get("pattern")=="放射纹" and signals.get("warm",0)>=.70)
    if requested=="warm" and want in {"金","香槟金"}:
        visible=signals.get("warm",0) if champagne else signals.get("gold",0)
    distance=lab_distance(target.get("lab"),candidate.get("lab"))
    if requested=="dark":
        valid=(visible>=.44 and signals.get("pale",0)<=.45
               and max(signals.get("蓝",0), signals.get("绿",0), signals.get("warm",0))<.46)
        if family(declared)=="dark" and visible>=.60 and signals.get("pale",0)<.45:
            valid=True
        if role=="cup" and target.get("lab") and math.hypot(target["lab"][1],target["lab"][2])<10:
            valid = valid and max(signals.get("蓝",0),signals.get("绿",0),signals.get("warm",0),signals.get("红",0))<.22
    elif requested=="pale":
        valid=visible>=.60 and signals.get("红",0)<.12 and signals.get("warm",0)<.25
    elif requested=="透明":
        valid=declared=="透明" and max(signals.get("绿",0),signals.get("蓝",0),signals.get("warm",0))<.35
    else:
        minimum = .45 if strict else .32
        if role in {"rice","bowl","sauce"} and family(declared)==requested:
            minimum = .20
        valid=visible>=minimum
        # Reject a small colored rim and strongly different hue or lightness.
        if target.get("lab") and candidate.get("lab"):
            limit = 36 if champagne else 33 if strict else 43
            max_light_gap = 31 if strict else 36
            valid=valid and distance<=limit and abs(target["lab"][0]-candidate["lab"][0])<=max_light_gap
    if not signals:
        valid=False
    score=8*visible+max(0,14-distance*.36)
    if champagne:
        score-=6
    if declared and family(declared)==requested:
        score+=2
    if role in {"bowl","rice","sauce"} and requested=="绿":
        score-=8*max(0,signals.get("warm",0)-.20)
    return valid,round(score,2),want


def pattern_fit(target,candidate,item):
    want=target.get("pattern","")
    if not want:
        return True,0,""
    patterns=set(item.get("tags",{}).get("pattern",[]))
    visual=PATTERN_NAME.get(candidate.get("pattern",""),candidate.get("pattern",""))
    if want=="放射纹":
        valid=visual==want and not (patterns & {"木纹","编织纹"})
        return valid,10 if valid else 0,want
    if want in STONE:
        valid=not (patterns & BOLD) and (visual in STONE or bool(patterns & STONE))
        if want in {"斑点纹","石纹"} and visual not in {"斑点纹","石纹"} and not patterns & STONE:
            valid=False
        return valid,8 if visual in STONE else 5 if valid else 0,want
    if want in PLAIN:
        valid=not (patterns & (BOLD|{"石纹","斑点纹"})) and visual in PLAIN
        return valid,6 if valid else 0,want
    valid=want==visual or want in patterns
    return valid,7 if valid else 0,want


def compare(target,item,role,review,*,surface=None):
    """Return auditable facet-level results; an observed mismatch is a rejection."""
    surface=product_surface(item,role) if surface is None else surface
    want_shape=target.get("shape","")
    actual_shape=title_shape(item) or surface.get("shape","")
    if want_shape in ROUND:
        shape_ok=actual_shape in ROUND and not ANGLE.search(item.get("title",""))
        if target.get("strict") and want_shape=="圆形" and actual_shape=="近圆形" and IRREGULAR.search(item.get("title","")):
            shape_ok=False
    elif want_shape:
        shape_ok=want_shape==actual_shape or {want_shape,actual_shape}<={"长条形","长方形"}
    else:
        shape_ok=True
    color_ok,color_points,color=color_fit(target,surface,item,role,bool(target.get("strict")))
    texture_ok,texture_points,pattern=pattern_fit(target,surface,item)
    actual=target.get("lab")
    color_distance=lab_distance(actual,surface.get("lab")) if actual else None
    checks={"器型":shape_ok,"颜色":color_ok,"纹路":texture_ok}
    if not want_shape:checks.pop("器型")
    if not color:checks.pop("颜色")
    if not pattern:checks.pop("纹路")
    if target.get("quiet") and surface.get("pattern")=="放射纹" and not target.get("pattern"):
        checks["纹路"]=False
    accepted=bool(review.get("usable")) and bool(surface) and all(checks.values())
    score=color_points+texture_points+6*bool(want_shape and shape_ok)
    if role in {"cup","water","rice","sauce","bowl"}:
        score+=5*review.get("quality",0)
    # Weight the quality of the observed surface, not just the product's marketing label.
    if target.get("quiet") and set(item.get("tags",{}).get("pattern",[])) & {"螺旋/环纹","条纹/刻线"}:
        score-=4
    if target.get("texture") and surface.get("texture") and pattern in STONE|PLAIN:
        score+=max(0,5-abs(target["texture"][1]-surface["texture"][1])*.45)
    return {"accepted":accepted,"score":round(score,2),"checks":checks,"actualShape":actual_shape,"actualPattern":surface.get("pattern",""),
            "distance":round(color_distance,1) if color_distance is not None else None,
            "actualColor":surface.get("color","") or item.get("color",""),
            "target":{field:target.get(field,"") for field in ("shape","color","pattern")}}


def compatible_shape(item,target):
    wanted=target.get("shape","")
    actual=title_shape(item)
    if not wanted:
        return True
    if wanted in ROUND:
        dimensions=size_matching.catalog_dimensions(item)
        if target.get("strict") and wanted=="圆形" and len(dimensions)>=3 and min(dimensions[:2])>0:
            if max(dimensions[:2])/min(dimensions[:2])>1.14:
                return False
        return (not actual or actual in ROUND) and not (target.get("strict") and wanted=="圆形" and actual=="近圆形" and IRREGULAR.search(item.get("title","")))
    return not actual or actual==wanted or {actual,wanted}<={"长条形","长方形"}


def target_text(target):
    return "、".join(dict.fromkeys(value for value in (target.get("color","")+"色" if target.get("color") else "",
                         target.get("shape",""),target.get("pattern","")) if value))


def with_source(piece, *, role=None, pattern=True, shape=True, strict=True):
    result=dict(piece.get("precision",{}))
    result["shape"]=result.get("shape","") if shape else ""
    result["pattern"]=result.get("pattern","") if pattern else ""
    result.update(reference=piece.get("reference",piece.get("reference_no",0)),
                  box=piece.get("box",[]),page=piece.get("page",0),prominence=piece.get("prominence",0),
                  sourceRole=piece.get("sourceRole") or piece.get("role",""),strict=strict)
    if role:
        result["role"]=role
    return result


def best_color_piece(pieces, colors):
    """Prefer repeated, sufficiently visible vessels over a tiny patch at an edge."""
    eligible=[]
    for piece in pieces:
        result=piece.get("precision",{})
        color=result.get("color","")
        if family(color) not in colors or not result.get("lab"):
            continue
        box=piece.get("box",[])
        if len(box)!=4:
            continue
        area=(box[2]-box[0])*(box[3]-box[1])/1e6
        signal=result.get("signals",{}).get(family(color),0)
        if area>=.012 and signal>=.30:
            eligible.append((piece,area,signal))
    if not eligible:
        return None
    votes=Counter(family(piece["precision"]["color"]) for piece,_,_ in eligible)
    return max(eligible,key=lambda row:(votes[family(row[0]["precision"]["color"])],row[1]*row[2]))[0]


def direction_targets(direction, visual, roles, focus, customer, pinned, named=()):
    """Create observed targets only where an object or written requirement supports them."""
    visual=visual or {}
    observed=visual.get("precisionObjects",[])
    primary=direction.get("referenceObject")
    mains=visual.get("referenceMainPieces",[])
    if not primary and mains and not pinned:
        primary=max(mains,key=lambda obj:obj.get("prominence",0))
    targets={}
    if primary and focus and focus in roles and primary.get("precision"):
        targets[focus]=with_source(primary,role=focus)
    # A small bowl and a cup seen repeatedly establish the accent glaze and tea service.
    bowls=[piece for piece in observed if piece["role"] in {"bowl","rice"}]
    cups=[piece for piece in observed if piece["role"]=="cup"]
    accent=best_color_piece(bowls,{"绿","蓝","warm","dark","pale"})
    if accent:
        for role in ("rice","bowl","sauce"):
            if role in roles and role!=focus:
                targets[role]=with_source(accent,role=role,shape=False,pattern=False,strict=False)
                targets[role]["quiet"]=True
    tea=best_color_piece(cups,{"dark","pale","绿","蓝","warm"})
    if tea and "cup" in roles and "cup"!=focus:
        targets["cup"]=with_source(tea,role="cup",shape=False,pattern=False,strict=False)
        targets["cup"]["quiet"]=True
    pale=best_color_piece(mains,{"pale"})
    if pale and "soup" in roles and "soup"!=focus:
        targets["soup"]=with_source(pale,role="soup",shape=False,pattern=False,strict=False)
        # A plain white serving surface must not silently become a conspicuous red rim.
        targets["soup"]["plain"]=True
    for role in roles:
        direct=[piece for piece in observed if piece["role"]==role and (piece.get("sourceRole") or piece.get("focused") or piece.get("isolatedReference"))]
        if direct and role not in pinned and role not in named:
            direct_source=max(direct,key=lambda piece: (bool(piece.get("focused")), (piece["box"][2]-piece["box"][0])*(piece["box"][3]-piece["box"][1])))
            if direct_source.get("sourceRole") and role in {"rice","sauce"} and not direct_source.get("isolatedReference"):
                targets[role]=with_source(direct_source,role=role,shape=False,pattern=False,strict=False)
                targets[role]["quiet"]=True
            elif direct_source.get("precision"):
                targets[role]=with_source(direct_source,role=role,strict=True)
        if role not in targets and role != focus and primary and (style := style_target(role,direction,visual)):
            targets[role]=style
        if role in pinned or role in named:
            targets.pop(role,None)
            continue
        written_colors=customer["role_colors"].get(role) or customer["only"]
        written_shapes=customer["role_shapes"].get(role,[])
        written_pattern=customer["role_look"].get(role,{}).get("pattern",[])
        if role==focus:
            written_colors=written_colors or customer["colors"]
            written_pattern=written_pattern or customer["look"].get("pattern",[])
        if any((written_colors,written_shapes,written_pattern)):
            target=targets.setdefault(role,{"strict":True,"shape":"","color":"","pattern":""})
            target.pop("palette",None)
            if written_colors and target.get("color") not in written_colors:
                target["color"]=written_colors[0]
                target.pop("lab",None)
                target.pop("signals",None)
                target["reference"]=0
            if written_shapes and target.get("shape") not in written_shapes:
                target["shape"]=written_shapes[0]
                target["reference"]=0
            if written_pattern and target.get("pattern") not in written_pattern:
                target["pattern"]=written_pattern[0]
                target.pop("texture",None)
                target["reference"]=0
        if role in targets and targets[role].get("palette"):
            targets[role]["palette"]=[color for color in targets[role]["palette"] if color not in customer["avoid"]]
            if not targets[role]["palette"]:
                targets.pop(role)
                continue
        if role in targets and targets[role].get("color") in customer["avoid"]:
            # A clear textual exclusion takes precedence over an observed colour.
            targets[role].pop("color",None)
            targets[role].pop("lab",None)
            targets[role].pop("plain",None)
            if not any(targets[role].get(field) for field in ("shape","pattern")):
                targets.pop(role)
    return targets


def pool_order(rows, target, image_points):
    """Retrieve a broad set using known categories/colours, then compare real photos."""
    wanted=family(target.get("color",""))
    shape=target.get("shape","")
    pattern=target.get("pattern","")
    def ordering(item):
        known=family(item.get("color",""))
        patterns=set(item.get("tags",{}).get("pattern",[]))
        shades=item.get("catalogShade") or []
        tint=False
        if len(shades)==3:
            r,g,b=shades
            if wanted=="蓝":
                tint=b>r+8 and b>g
            elif wanted=="绿":
                tint=g>r+8 and g>b
            elif wanted=="dark":
                tint=max(shades)<=160 and max(shades)-min(shades)<=52
            elif wanted=="pale":
                tint=min(shades)>=175
            elif wanted=="warm":
                tint=r>b+12 and g>b+6
        return (known==wanted, tint, pattern in patterns or pattern in STONE and bool(patterns&STONE),
                title_shape(item)==shape, image_points.get(item["photo"],0), bool(item.get("audit_priority")))
    return sorted(rows,key=ordering,reverse=True)


def screen(rows,target,role,image_points,photo_review):
    """Examine every plausible primary candidate and do not backfill failures."""
    if not target or not any(target.get(field) for field in ("color","shape","pattern","palette")):
        return rows,{}
    if target.get("palette"):
        return screen_style(rows,target,role,image_points,photo_review)
    ordered=pool_order([item for item in rows if compatible_shape(item,target)],target,image_points)
    checked,accepted,judgments={},[],{}
    wanted=family(target.get("color",""))
    for item in ordered:
        photo=item["photo"]
        key=(photo,item.get("color",""),title_shape(item),tuple(item.get("tags",{}).get("pattern",[])))
        if key not in checked:
            # Clear contrary metadata can reject decoration; ambiguous colour labels are still photo-checked.
            tags=set(item.get("tags",{}).get("pattern",[]))
            if target.get("pattern") in STONE|PLAIN|{"放射纹"} and tags & BOLD:
                continue
            if target.get("quiet") and tags & BOLD:
                continue
            if target.get("plain") and tags & (BOLD|{"石纹","斑点纹"}):
                continue
            if wanted=="pale" and target.get("plain") and set(item.get("tags",{}).get("color",[])) - PALE:
                continue
            known=family(item.get("color",""))
            if wanted and known and known!=wanted and not image_points.get(photo) and target.get("strict"):
                # A strong contradictory listed colour is not a plausible exact match.
                # Unknown colours and the visual-retrieval hits still receive verification.
                continue
            review=photo_review(item,role)
            if not review["usable"]:
                continue
            checked[key]=compare(target,item,role,review)
        judgment=checked[key]
        if judgment["accepted"]:
            judgments[item["id"]]=judgment
            accepted.append(item)
        # For repeated accessories, a verified set offers enough choice. Primary targets
        # continue through all plausible metadata and retrieval hits to seek the best match.
        if not target.get("strict") and len({i["photo"] for i in accepted})>=24 and len(checked)>=56:
            break
    return accepted,judgments


def style_target(role, direction, visual):
    main=direction.get("primaryColor","")
    if not main:
        return None
    base=family(main)
    if role in {"share","side","noodle"}:
        colors=([main,"棕","黑","灰"] if base=="warm" else [main,"黑","灰"])
    elif role=="tray":
        colors=["黑","灰"]
    elif role in {"spoon","sticks"}:
        colors=["棕","黑","灰"] if base=="warm" else ["黑","灰","棕"]
    elif role=="rest":
        colors=["棕","黑","灰","白"] if base=="warm" else ["黑","灰","蓝","白"] if base=="蓝" else ["黑","灰","白"]
    elif role=="water":
        colors=["棕","黄","橙","透明"] if base=="warm" else ["透明"]
    else:
        return None
    return {"palette":list(dict.fromkeys(colors)),"role":role,"strict":False,
            "color":colors[0],"shape":"长方形" if role=="tray" else "",
            "pattern":"","reference":0,"box":[],"page":0}


def screen_style(rows,target,role,image_points,photo_review):
    """Find complementary ware within the planned visual palette and serving role."""
    desired=target["palette"]
    families={family(color) for color in desired}
    # Scan the stated palette and high-scoring actual retrieval hits first.
    ordered=sorted(rows,key=lambda item:(family(item.get("color","")) in families,
                                        -desired.index(item["color"]) if item.get("color") in desired else -len(desired),
                                        image_points.get(item["photo"],0)),reverse=True)
    accepted,judgments,checked=[],{},{}
    for item in ordered:
        known=family(item.get("color",""))
        if known and known not in families and not image_points.get(item["photo"]):
            continue
        tags=set(item.get("tags",{}).get("pattern",[]))
        if role in {"share","noodle","side","tray","spoon","rest"} and tags & BOLD:
            continue
        if role=="water" and known!="透明" and not re.search(r"PC|透明|饮料杯|冷饮杯|玻璃|茶色|茶杯|水杯",item["title"]+" "+item.get("series",""),re.I):
            continue
        if role=="tray" and title_shape(item) not in {"","长方形","长条形","正方形"}:
            continue
        if role=="side" and (title_shape(item) in {"多边形","长方形"} or "分格" in item.get("tags",{}).get("form",[])):
            continue
        if role=="share" and title_shape(item) in {"多边形","异形"} and re.search(r"梯形|三角|六边|异形",item["title"]):
            continue
        key=(item["photo"],item.get("color",""),tuple(sorted(tags)))
        if key not in checked:
            review=photo_review(item,role)
            if not review["usable"]:
                continue
            surface=product_surface(item,role)
            if role in {"share","noodle","side"} and known=="蓝" and review.get("colorSignals",{}).get("pale",0)>.46:
                checked[key]=None
                continue
            if role=="rest" and surface.get("texture") and surface["texture"][1]>5 and max(surface.get("signals",{}).get("绿",0),surface.get("signals",{}).get("warm",0))>.25:
                checked[key]=None
                continue
            match=[]
            for index,color in enumerate(desired):
                if known and known!=family(color) and known!="透明":
                    # A different catalog variant must never be inferred from an unrelated photo colour.
                    continue
                if color=="透明":
                    ok,points,_=color_fit({"color":color},surface,item,role,False)
                elif family(color)=="warm" and role=="water":
                    ok,points,_=color_fit({"color":color},surface,item,role,False)
                    # A clear brown/amber drinking glass may have a bright empty center.
                    ok=ok or (known=="warm" and surface.get("signals",{}).get("warm",0)>=.25)
                else:
                    ok,points,_=color_fit({"color":color},surface,item,role,False)
                if ok:
                    match.append((points+3*(len(desired)-index),color))
            if not match:
                checked[key]=None
            else:
                points,color=max(match)
                # Prefer clear photos and understated, consistent companion vessels.
                points+=5*review.get("quality",0)
                if role in PLATE_ROLES and surface.get("pattern") in STONE:
                    points+=2
                if role=="tray" and title_shape(item) in {"长方形","长条形"}:
                    points+=3
                checked[key]={"accepted":True,"score":round(points,2),"checks":{"配套色调":True},
                              "actualShape":title_shape(item),"actualPattern":surface.get("pattern",""),
                              "target":{"color":color,"shape":target.get("shape",""),"pattern":""},"style":True}
        judgment=checked[key]
        if judgment:
            judgments[item["id"]]=judgment
            accepted.append(item)
        if len({i["photo"] for i in accepted})>=28 and len(checked)>=64:
            break
    return accepted,judgments


def utensil_geometry(photo, role):
    if role not in {"fork","knife","spoon"}:
        return True
    import cv2
    import numpy as np
    preview=photo.copy()
    preview.thumbnail((280,280))
    rgb=np.asarray(preview,dtype="int16")
    if min(rgb.shape[:2])<18:
        return False
    corners=np.concatenate((rgb[:6,:6].reshape(-1,3),rgb[-6:,-6:].reshape(-1,3),
                            rgb[:6,-6:].reshape(-1,3),rgb[-6:,:6].reshape(-1,3)))
    bg=np.median(corners,axis=0)
    if min(bg)<205 or max(bg)-min(bg)>32:
        return True  # product detail/title and localized photo checks still apply for a lifestyle background
    mask=(np.max(np.abs(rgb-bg),axis=2)>19).astype("uint8")
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    total=rgb.shape[0]*rgb.shape[1]
    eligible=[c for c in contours if cv2.contourArea(c)>total*.008]
    if not eligible:
        return False
    largest=max(cv2.contourArea(c) for c in eligible)
    for c in eligible:
        if cv2.contourArea(c)<.20*largest:
            continue
        width,height=cv2.minAreaRect(c)[1]
        if min(width,height)>0 and max(width,height)/min(width,height)>=(2.6 if role in {"fork","knife"} else 1.65):
            return True
    return False
