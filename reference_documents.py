"""Read typed or photographed menus and separate them from visual styling references."""

from collections import Counter
import importlib.util
from io import BytesIO
import re
import sys
from threading import Lock, local

import database as store
import visual_reference as vision


VENDOR = store.ROOT / "vendor/reference-files"
if VENDOR.is_dir():
    sys.path.append(str(VENDOR))

TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "application/pdf": "pdf"}
MAX_PDF_PAGES = 80
PDF_LOCK = Lock()
OCR = local()
MENU_MARKER = re.compile(r"菜单|菜單|价目|餐牌|\bmenu\b|à la carte", re.I)
MENU_ROLES = tuple((role, re.compile(pattern, re.I)) for role, pattern in (
    ("noodle", r"[汤湯牛肉担擔酱醬拌炒撈][面麵]|面类|麵類|拉面|拉麵|米线|米線|河粉|乌冬|意面|意麵|\b(?:noodles?|ramen|udon|pasta|chow\s*mein)\b"),
    ("share", r"小笼|小籠|蒸饺|蒸餃|饺子|餃子|汤包|湯包|包子|点心|點心|分享|拼盘|拼盤|全鱼|整鱼|\b(?:dim sum|dumplings?|bao|xiao\s*long\s*bao|xiaolongbao|potstickers?|har\s*gow|steamed\s*buns?|fried\s*golden\s*buns?|scallion\s*pancake|sharing|family.style|platter|whole fish)\b"),
    ("soup", r"汤(?!面|麵)|湯(?!面|麵)|羹|汤盅|\b(?:soups?|broth|chowder|consommé)\b"),
    ("rice", r"米饭|白饭|白飯|炒饭|炒飯|盖饭|蓋飯|饭类|飯類|\b(?:rice|risotto)\b"),
    ("sauce", r"蘸料|酱料|醬料|调味汁|調味汁|\b(?:dipping sauce|condiments?)\b"),
    ("side", r"冷[菜盘]|[凉涼][菜拌]|小菜|前菜|沙拉|甜点|甜點|甜品|蛋糕|布丁|提拉米苏|冰淇淋|拍黄瓜|皮蛋豆腐|红油抄手|紅油抄手|凉拌牛腱|炸鱿鱼|炸薯条|芝麻球|春卷|\b(?:appeti[sz]ers?|salads?|desserts?|side dishes|cr[eè]me br[uû]l[eé]e|tiramisu|cheesecake|panna cotta|ice cream|cakes?|brownies?|tofu with century egg|spicy wonton|cold wonton|cold\s*wonton|popcorn chicken|chicken wings|fried shrimp ball|fried squid|cheese fries|egg roll|sesame ball|beef shank)\b"),
    ("plate", r"主菜|主餐|牛排|鸡排|雞排|烤鱼|烤魚|烤鸭|烤鴨|炒蔬菜|孜然牛肉|蒜炒|四季豆|葱爆|\b(?:entr[eé]es?|main courses?|steak|roast chicken|cumin beef|vegetables?|stir.fry|garlic spinach|garlic broccoli|bok choy|green bean)\b"),
    ("water", r"冷饮|冷飲|果茶|奶茶|冰沙|气泡水|氣泡水|饮品|飲品|特饮|特飲|果汁|汽水|苏打|蘇打|奶昔|\b(?:smoothies?|boba|milk tea|fruit tea|iced tea|iced coffee|sparkling|beverages?|juice|soft drinks?|milkshake|lemonade|lychee|mango cloud|peach cloud|strawberry cloud|passion fruit cloud)\b"),
    ("cup", r"茗茶|茶饮|茶飲|茶水|[热熱冰红紅花]茶|乌龙茶|烏龍茶|绿茶|綠茶|普洱|咖啡|\b(?:tea|coffee|espresso)\b"),
))
PRICE = re.compile(r"(?:[¥￥$€£]\s*\d|\d{1,4}(?:[.,]\d\d)?\s*元$|\s\d{1,4}(?:[.,]\d\d)?\s*(?:/份)?$)")
MENU_FORMATS = (
    ("点心/小吃共享", r"小笼|小籠|点心|點心|汤包|湯包|dim sum|dumplings?|xiaolongbao|bao buns?"),
    ("面饭简餐", r"面类|麵類|饭类|飯類|盖饭|蓋飯|米线|米線|rice bowls?|noodle bowls?|combos?"),
    ("前菜与主菜分道", r"前菜|主菜|主餐|appeti[sz]ers?|entr[eé]es?|main courses?"),
    ("套餐/品鉴菜单", r"品鉴菜单|套餐|tasting menu|prix fixe|set menu"),
    ("家庭式分享", r"全鱼|整鱼|烤鸭|烤鴨|分享菜|family.style|whole fish|sharing platters?"),
    ("茶饮与甜点", r"茶饮|茶飲|咖啡|甜品|烘焙|desserts?|tea|coffee|pastr(?:y|ies)"),
)


def pdf_available():
    return importlib.util.find_spec("pypdfium2") is not None


def ocr_available():
    return importlib.util.find_spec("rapidocr_onnxruntime") is not None


def photo_text(photo):
    if not ocr_available():
        return ""
    if not hasattr(OCR, "engine"):
        import cv2
        from rapidocr_onnxruntime import RapidOCR

        cv2.setNumThreads(1)
        OCR.engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1, print_verbose=False)
    import numpy as np
    from PIL import Image

    photo = photo.convert("RGB")
    photo.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
    detections, _ = OCR.engine(np.asarray(photo)[:, :, ::-1].copy())
    return "\n".join(str(line[1]).strip() for line in detections or [] if float(line[2]) >= .45 and line[1])


DISH_CODE = re.compile(r"^([A-Z])\s*(\d{1,2}|B)(?:[.．、:\s]+|(?=[A-Z]))(.*)$")
MENU_HEADING = re.compile(r"^(?:noodle/?fried\s*rice|handcraft\s*(?:steamed|soup)\s*dumpling|appeti[sz]ers?|vegetables?|wonton|pan fried|smoothies?|special|fruit tea|主食|前菜|菜单|菜單|飲品|饮品)(?:\s*[|丨(（]|$)",re.I)
NOT_DISH = re.compile(r"^(?:add\s+|recommended\b|highly\s+reco|spicy$|come\s+with|serve\s+w/|[（(]|\+)|(?:cheese foam\s*\+|boba\s*\+)",re.I)
ONLY_PRICE = re.compile(r"^[¥￥$€£S]?\s*\d+(?:[.,]\d{1,2})?\s*元?$",re.I)


def menu_role(label):
    label=re.sub(r"^[A-Z]\s*(?:\d{1,2}|B)[.．、:\s]*", "", label)
    # A named entree with optional rice is still a main course.
    if re.search(r"cumin beef|scallion beef|孜然牛肉|葱爆牛肉|葱爆孜然牛肉",label,re.I):
        return "plate"
    # Cold tea / mixed drinks must be classified before the hot tea role.
    return next((role for role, pattern in MENU_ROLES if pattern.search(label)), "")


def menu_entries(text, filename):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    entries, priced, pending = [], 0, ""
    structured = sum(bool(DISH_CODE.match(line)) for line in lines) >= 3
    for index, line in enumerate(lines):
        if ONLY_PRICE.fullmatch(line) or re.fullmatch(r"[\d\s.,¥￥$€£/%+-]+", line):
            priced += bool(PRICE.search(line)); continue
        if len(line)<2 or len(line)>180 or NOT_DISH.search(line) or MENU_HEADING.search(line):
            pending=""; continue
        code=DISH_CODE.match(line)
        if code:
            if not code[3].strip():
                pending=code[1]+code[2]+". ";continue
            pending=""
        elif pending:
            line=pending+line;pending="";code=DISH_CODE.match(line)
        role=menu_role(line)
        has_price=bool(PRICE.search(line))
        next_price=index+1<len(lines) and bool(ONLY_PRICE.fullmatch(lines[index+1]))
        priced+=has_price
        # Numbered dishes often span two OCR lines. Keep actual dish names and skip duplicate translations/ingredients.
        if code or (structured and (has_price or next_price) and (role or re.search(r"[A-Za-z]{3}",line))) or (not structured and (role or has_price)):
            label=re.sub(r"\s*[¥￥$€£]\s*\d+(?:[.,]\d+)?\s*$","",line).strip()
            if not label or any(e["label"]==label for e in entries):continue
            entries.append({"label":label[:140],"role":role,"group":code[1] if code else ""})
    # Infer an unclassified numbered dish from the section's actual recognized dishes only when agreement is strong.
    groups={}
    for item in entries:
        if item["group"] and item["role"]:
            groups.setdefault(item["group"],Counter())[item["role"]]+=1
    for item in entries:
        votes=groups.get(item.pop("group"),Counter())
        if not item["role"] and votes:
            role,total=votes.most_common(1)[0]
            if total>=2 and total/sum(votes.values())>=.65:item["role"]=role
    recognized=sum(bool(entry["role"]) for entry in entries)
    if entries and (MENU_MARKER.search(filename+"\n"+text) or recognized>=4 or priced>=2 and recognized>=1):
        return entries[:100]
    return []


def photo_preview(raw):
    from PIL import Image, ImageOps

    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in vision.IMAGE_FORMATS or image.width * image.height > 48_000_000:
                raise store.Problem("请选择尺寸在 4800 万像素以内的 JPG、PNG 或 WebP 图片。", 422)
            return ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, Image.DecompressionBombError) as error:
        raise store.Problem("图片无法读取，请重新选择文件。", 422) from error


def browser_preview(raw, edge):
    from PIL import Image, ImageOps

    try:
        with Image.open(BytesIO(raw)) as original:
            if original.format not in vision.IMAGE_FORMATS or original.width * original.height > 48_000_000:
                raise ValueError
            if original.format == "JPEG":
                original.draft("RGB", (edge * 2, edge * 2))
            photo = ImageOps.exif_transpose(original)
            photo.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            output = BytesIO()
            photo.save(output, "WEBP", quality=83)
            return output.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise store.Problem("参考图无法预览，请重新添加图片。", 422) from error


CATALOG_REVIEW_VERSION = 1


def catalog_observation(refiner, raw, observed=None):
    if not refiner:
        return None
    try:
        return refiner(raw, observed)
    except (OSError, RuntimeError, ValueError, store.Problem) as error:
        print(f"Reference catalog comparison: {type(error).__name__}", flush=True)
        return None


def review_catalog(parsed, raw, refiner):
    if not refiner or parsed.get("menu") or not parsed.get("observed") or parsed.get("catalogReviewVersion", 0) >= CATALOG_REVIEW_VERSION:
        return parsed
    previous = parsed["observed"]
    corrected = catalog_observation(refiner, raw, previous)
    if corrected:
        parsed = {**parsed, "observed":corrected, "summary":corrected["summary"], "scene":corrected["scene"],
                  "detectorObservation":previous}
    return {**parsed, "catalogReviewVersion":CATALOG_REVIEW_VERSION}


def analyze_image(raw, filename, refiner=None):
    text = photo_text(photo_preview(raw))
    menu = menu_entries(text, filename)
    observed = None
    if not menu:
        if observed := catalog_observation(refiner, raw):
            return {**report(menu, observed, [{"page": 1, "source": "图片 OCR", "text": text}]),
                    "catalogReviewVersion":CATALOG_REVIEW_VERSION}
        try:
            observed = vision.analyze(raw)
        except store.Problem:
            if not text:
                raise
    return review_catalog(report(menu, observed, [{"page": 1, "source": "图片 OCR", "text": text}]), raw, refiner)


def pdf_visual_page(raw, number):
    import pypdfium2 as pdfium

    with PDF_LOCK, pdfium.PdfDocument(raw) as document:
        page = document[number - 1]
        try:
            bitmap = page.render(scale=min(3, 1450 / max(page.get_size())))
            try:
                photo = bitmap.to_pil().convert("RGB")
            finally:
                bitmap.close()
        finally:
            page.close()
    buffer = BytesIO()
    photo.save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def analyze_pdf(raw, filename, progress, refiner=None):
    if not pdf_available():
        raise store.Problem("当前服务器的 PDF 解析组件尚未就绪。", 503)
    import pypdfium2 as pdfium

    pages, candidates = [], []
    try:
        with PDF_LOCK:
            document = pdfium.PdfDocument(raw)
            total = len(document)
        try:
            if not 1 <= total <= MAX_PDF_PAGES:
                raise store.Problem(f"每份参考 PDF 最多 {MAX_PDF_PAGES} 页。可先拆成几份再添加。", 422)
            for index in range(total):
                with PDF_LOCK:
                    page = document[index]
                    try:
                        textpage = page.get_textpage()
                        try:
                            text = textpage.get_text_bounded().strip()
                        finally:
                            textpage.close()
                        photo = None
                        if len(text) < 45:
                            scale = min(3, 1900 / max(page.get_size()))
                            bitmap = page.render(scale=scale)
                            try:
                                photo = bitmap.to_pil().convert("RGB")
                            finally:
                                bitmap.close()
                    finally:
                        page.close()
                source = "PDF 文字"
                if photo is not None:
                    scanned = photo_text(photo)
                    if len(scanned) > len(text):
                        text, source = scanned, "扫描页 OCR"
                    if len(candidates) < 3 and not menu_entries(text, filename):
                        photo.thumbnail((1024, 1024))
                        buffer = BytesIO()
                        photo.save(buffer, "JPEG", quality=88)
                        candidates.append((index + 1, buffer.getvalue()))
                pages.append({"page": index + 1, "source": source, "text": text})
                progress(index + 1, total)
        finally:
            with PDF_LOCK:
                document.close()
    except (OSError, ValueError, pdfium.PdfiumError) as error:
        raise store.Problem("PDF 无法读取。请上传可打开且未加密码的文件。", 422) from error

    menu = menu_entries("\n".join(page["text"] for page in pages), filename)
    observations = []
    if not menu:
        for number, photo in candidates:
            try:
                observed = catalog_observation(refiner, photo)
                if observed is None:
                    detected = vision.analyze(photo)
                    observed = catalog_observation(refiner, photo, detected) or detected
                observations.append(dict(observed, page=number))
            except store.Problem as error:
                if error.status == 503 and not any(page["text"] for page in pages):
                    raise
    result = report(menu, vision.combine(observations), pages)
    result["visualPages"] = observations
    return result


def report(menu, observed, pages):
    if menu:
        label = "、".join(item["label"] for item in menu[:4])
        summary = f"识别到 {len(menu)} 条菜单线索，例如{label}。"[:180]
        scene = "菜单"
    elif observed:
        scene, summary = observed["scene"], observed["summary"][:180]
    elif any(page["text"] for page in pages):
        scene, summary = "文字资料", "已提取文字。可以查看解析结果并补充搭配要求。"
    else:
        raise store.Problem("暂未识别到清楚的餐厅、餐具或菜单信息。请换一份清晰文件。", 422)
    formats = []
    for name, pattern in MENU_FORMATS:
        evidence = [item["label"] for item in menu if re.search(pattern, item["label"], re.I)]
        if evidence:
            formats.append({"format": name, "basis": evidence[:3]})
    return {"analysisVersion": vision.OBSERVATION_VERSION, "scene": scene, "summary": summary,
            "observed": observed, "menu": menu, "menuFormat": formats, "pages": pages}


def analyze(raw, media_type, filename, progress, *, refiner=None):
    if media_type == "application/pdf":
        return analyze_pdf(raw, filename, progress, refiner)
    return analyze_image(raw, filename, refiner)


def matching_context(reports, old_observations):
    observations = [report["observed"] for report in reports if report["observed"]] + old_observations
    menu = {}
    sources = []
    for number, report in enumerate(reports, 1):
        saved_menu = report.get("menu", [])
        # Previously uploaded menus retain OCR text, so the improved parser also covers past customer chats.
        reread = menu_entries("\n".join(page.get("text", "") for page in report.get("pages", [])), "menu") if saved_menu else []
        for entry in reread or saved_menu:
            if entry["label"] not in menu:
                role = entry.get("role") or menu_role(entry["label"])
                menu[entry["label"]] = dict(entry, role=role, sources=[])
            menu[entry["label"]]["sources"].append(number)
        observed = report.get("observed") or {}
        sources.append({"number": number, "scene": report.get("scene", ""), "summary": report.get("summary", "")[:140],
                        "palette": observed.get("palette", []), "pieces": observed.get("pieces", []),
                        "room": observed.get("room", {}), "menu_count": len(reread or saved_menu),
                        "catalogReview": observed.get("catalogReview")})
    visual = vision.combine(observations)
    if not visual and not menu:
        return None
    if visual is None:
        visual = {"scene": "菜单", "summary": "从菜单读取菜品与上菜形式。", "palette": [], "pieces": []}
    rooms = [record for record in observations if record["scene"] == "餐厅环境"]
    if rooms:
        colors = Counter(color for record in rooms for color in record["palette"])
        visual["palette"] = list(dict.fromkeys([*(color for color, _ in colors.most_common()), *visual["palette"]]))[:6]
    visual.update(count=len(reports) + len(old_observations), menu=list(menu.values())[:100],
                  menu_roles=list(dict.fromkeys(item["role"] for item in menu.values() if item["role"])),
                  rooms=[room["summary"][:140] for room in rooms[:4]],
                  roomProfiles=[room["room"] for room in rooms[:4] if room.get("room")],
                  menuFormats=[entry for report in reports for entry in report.get("menuFormat", [])][:12],
                  referenceSources=sources)
    return visual
