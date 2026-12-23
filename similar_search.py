"""Find warehouse products from a single reference photo or a selected crop."""

from collections import OrderedDict, defaultdict
from hashlib import sha256
from io import BytesIO
from threading import BoundedSemaphore, Lock

import boards
import catalog_knowledge as knowledge
import catalog_review
import database as store
import product_visual_search as vision
import similar_appearance as appearance
from taxonomy import CATEGORIES
import utp_sourcing
import visual_reference


WHOLE_IMAGE = [0, 0, 1000, 1000]
LIMIT = 18
PER_OBJECT = 6
MIN_SIMILARITY = .57
STRONG_SIMILARITY = .68
REFINEMENT_MIN_SIMILARITY = .48
QUALITY_VERSION = 2
CONCURRENT_SEARCHES = 3
LOCK = BoundedSemaphore(CONCURRENT_SEARCHES)
FEATURE_CACHE = OrderedDict()
FEATURE_CACHE_LOCK = Lock()
FEATURE_CACHE_SIZE = 24


def settings(connection, gallery):
    return {"available": gallery.ready, "maxBytes": visual_reference.MAX_BYTES,
            "objectDetection": visual_reference.localized_available(),
            "warehouses": [row["label"] for row in store.warehouses(connection)],
            "materialGroups": store.MATERIAL_GROUPS, "refinementChoices": {
                field: list(choices) for field, choices in appearance.REFINEMENTS.items()},
            "categories": [{"id": key, "label": value[0]} for key, value in CATEGORIES.items() if key != "review"]}


def reference_crop(raw, box_text):
    from PIL import Image, ImageStat

    try:
        box = [int(part) for part in box_text.split(",")] if box_text else WHOLE_IMAGE
        if not vision.valid_box(box):
            raise ValueError
    except ValueError:
        raise store.Problem("框选区域太小或无效，请重新框选餐具。", 422) from None

    try:
        with Image.open(BytesIO(raw)) as opened:
            if opened.format not in visual_reference.IMAGE_FORMATS or opened.width * opened.height > 48_000_000:
                raise store.Problem("请选择不超过 4800 万像素的 JPG、PNG 或 WebP 图片。", 422)
            opened.thumbnail((2600, 2600))
            image = vision.crop(vision.rgb_image(opened), box)
    except (OSError, Image.DecompressionBombError):
        raise store.Problem("图片无法读取，请重新选择文件。", 422) from None

    if image is None or max(ImageStat.Stat(image.resize((64, 64))).var) < 9:
        raise store.Problem("没有看到清晰的餐具，请扩大框选区域或换一张照片。", 422)
    return image


def product_filter(warehouse, category, material_group):
    omitted = tuple(sorted(boards.SOURCE_ONLY))
    conditions = ["p.visible=1", "p.category!='review'", "coalesce(p.photo,'')!=''",
                  f"p.photo NOT IN ({','.join('?' for _ in omitted)})"]
    values = list(omitted)
    for field, value in (("warehouse", warehouse), ("category", category), ("material_group", material_group)):
        if value:
            conditions.append(f"p.{field}=?")
            values.append(value)
    return " AND ".join(conditions), values


def products(connection, where, values, photos):
    choices = ",".join("?" for _ in photos)
    rows = store.dictionary_rows(connection, f"""SELECT p.id,p.title,p.category,p.subtype,p.series,p.warehouse,p.material_group,p.photo
        FROM products p WHERE {where} AND p.photo IN ({choices}) ORDER BY p.sort_order,p.id""", [*values, *photos])
    by_photo = defaultdict(list)
    for row in rows:
        by_photo[row["photo"]].append(row)
    return by_photo


def reference_features(gallery, raw, box, image):
    """Retain only descriptors so narrowing the same photo does not run the model again."""
    key = (gallery, sha256(raw).digest(), box)
    with FEATURE_CACHE_LOCK:
        if key in FEATURE_CACHE:
            FEATURE_CACHE.move_to_end(key)
            return FEATURE_CACHE[key]
    description = gallery.describe(image)
    with FEATURE_CACHE_LOCK:
        FEATURE_CACHE[key] = description
        FEATURE_CACHE.move_to_end(key)
        if len(FEATURE_CACHE) > FEATURE_CACHE_SIZE:
            FEATURE_CACHE.popitem(last=False)
    return description


def same_picture(reference, path):
    from PIL import Image, ImageChops

    try:
        with Image.open(path) as opened:
            if opened.size not in (reference.size, reference.size[::-1]):
                return False
            original = vision.rgb_image(opened)
        return original.size == reference.size and ImageChops.difference(original, reference).getbbox() is None
    except OSError:
        return False


def specifications(connection, product_ids):
    marks = ",".join("?" for _ in product_ids)
    rows = connection.execute(f"""SELECT v.product_id,v.sku,v.internal_code,v.inches,v.actual,v.volume,v.inch_ok,v.actual_ok,v.volume_ok,
        (verified.id IS NOT NULL) AS verified, {catalog_review.SKU_CONFLICT} AS sku_conflict
        FROM variants v LEFT JOIN recommendable_catalog_variants verified ON verified.id=v.id
        WHERE v.product_id IN ({marks}) ORDER BY verified DESC,v.position,v.id""", product_ids)
    by_product = defaultdict(list)
    for row in rows:
        sku = row["sku"] if not row["sku_conflict"] and not catalog_review.sku_issue(row["sku"]) else ""
        by_product[row["product_id"]].append({"sku": sku, "internal_code": row["internal_code"],
                                            "dimensions": store.variant_label(row, dimensions_only=True),
                                            "verified": bool(row["verified"])})
    return by_product


def pool_for(obj, rows, selected_category="", *, exact=False):
    role = obj.get("role")
    if not role or exact:
        return [row["photo"] for row in rows]
    if selected_category:
        return [row["photo"] for row in rows if selected_category == boards.ROLES[role][1]
                or (role == "tray" and selected_category in {"plates", "dishes"})
                or (selected_category in {"plates", "dishes", "sauce"}
                    and boards.ROLES[role][1] in {"plates", "dishes", "sauce"})]
    if role in ("plate", "side", "sauce"):
        related = {"plates", "dishes", "sauce"} if role in {"side","sauce"} else {"plates","dishes"}
        return [row["photo"] for row in rows if row["category"] in related]
    if role in ("rice", "soup", "noodle", "bowl"):
        return [row["photo"] for row in rows if row["category"] == "bowls"]
    if role in ("water","cup"):
        return [row["photo"] for row in rows if row["category"] == "cups"]
    if role == "tray":
        return [row["photo"] for row in rows if boards.matches(role, row)
                or (row["category"] in {"plates", "dishes"} and any(
                    term in row["title"] for term in ("托盘", "托碟", "毛巾盘", "长盘", "方盘", "长方")))]
    return [row["photo"] for row in rows if boards.matches(role,row)]


def title_for(obj):
    if not obj.get("role"):
        return "整张图片" if obj["box"] == WHOLE_IMAGE else "手动框选餐具"
    return obj.get("label") or boards.ROLES[obj["role"]][0]


def refinements(request):
    if not isinstance(request, dict):
        raise store.Problem("补充条件格式不正确。", 422)
    criteria = {}
    for field, value in request.items():
        if field not in appearance.REFINEMENTS or not isinstance(value, str):
            raise store.Problem("请选择有效的颜色、器型或纹路。", 422)
        if value:
            if value not in appearance.REFINEMENTS[field]:
                raise store.Problem("请选择有效的颜色、器型或纹路。", 422)
            criteria[field] = value
    return criteria


def refine_group(database, gallery, web, query, raw, image, group, criteria):
    """Search the stored crop of one result, with explicit attributes applied to the catalog."""
    if not gallery.ready:
        raise store.Problem("仓库图片索引暂时不可用，请稍后重试。", 503)
    where, values = product_filter(*filters(query))
    category = query.get("category", "")
    region = vision.crop(image, group["box"])
    if region is None:
        raise store.Problem("这件餐具的框选区域已失效。", 422)
    if not criteria:
        with LOCK:
            with store.db(database) as connection:
                rows = list(connection.execute(f"SELECT p.photo,p.category,p.subtype,p.title FROM products p WHERE {where}", values))
            result = ranked_groups(database, gallery, web, raw, image, [group], rows, where, values, category, PER_OBJECT)
        return result["groups"][0]["items"]

    tagged = []
    arguments = []
    for field, value in criteria.items():
        compatible = appearance.refinement_values(field, value)
        choices = ",".join("?" for _ in compatible)
        tagged.append(f"EXISTS (SELECT 1 FROM product_tags t WHERE t.product_id=p.id AND t.facet=? AND t.label IN ({choices}))")
        arguments.extend((appearance.facet_for(field, value), *compatible))
    with LOCK:
        with store.db(database) as connection:
            rows = list(connection.execute(f"SELECT p.photo,p.category,p.subtype,p.title FROM products p WHERE {where}", values))
            tagged_photos = {row["photo"] for row in connection.execute(
                f"SELECT p.photo FROM products p WHERE {where} AND {' AND '.join(tagged)}", [*values, *arguments])}
        pool = set(pool_for(group, rows, category))
        if not pool:
            return []
        vector, color = reference_features(gallery, raw, ",".join(map(str, group["box"])), region)
        # Retain strong attribute matches even when the original photo led the broad search elsewhere.
        tagged_hits = gallery.rank(vector, color, pool & tagged_photos, limit=42)
        image_hits = gallery.rank(vector, color, pool, limit=48)
        distances = {hit["photo"]: hit["similarity"] for hit in tagged_hits + image_hits
                     if hit["similarity"] >= REFINEMENT_MIN_SIMILARITY}
        if not distances:
            return []
        with store.db(database) as connection:
            by_photo = products(connection, where, values, distances)
            tags = knowledge.index(connection, [item["id"] for items in by_photo.values() for item in items])
            matches = []
            role = group.get("role", "")
            for name, items in by_photo.items():
                path = vision.photo_path(web, name)
                if not path:
                    continue
                observed = (appearance.catalog_plate(path, path.stat().st_mtime_ns, role)
                            if role in appearance.PLATES else appearance.Appearance())
                similarity = distances[name]
                for item in items:
                    attrs = tags.get(item["id"], {})
                    explicit = f'{item["title"]} {item["series"]}'
                    if not appearance.refinement_matches(criteria, attrs, explicit, observed):
                        continue
                    strong = similarity >= (MIN_SIMILARITY if role else STRONG_SIMILARITY)
                    matches.append((similarity, {**item, "match": "similar" if strong else "approximate",
                                    "strongMatch": strong, "categoryLabel": CATEGORIES[item["category"]][0],
                                    "matchedDetails": list(appearance.refinement_labels(criteria)), "differences": []}))
            matches.sort(key=lambda item: -item[0])
            items = [item for _, item in matches[:PER_OBJECT]]
            if items:
                variant_rows = specifications(connection, [item["id"] for item in items])
                for item in items:
                    item["variants"] = variant_rows.get(item["id"], [])
            return items


def ranked_groups(database, gallery, web, raw, image, objects, rows, where, params, selected_category, limit):
    pending, all_names = [], set()
    for obj in appearance.focus_order(objects):
        region = vision.crop(image,obj["box"])
        look = appearance.Appearance(obj.get("color", ""), obj.get("shape", ""))
        if region is not None and obj.get("role") in appearance.PLATES:
            inferred, _ = appearance.plate_profile(region, obj.get("shape", ""), role=obj["role"])
            look = appearance.Appearance(inferred.color, inferred.shape, inferred.pattern)
            obj.update(color=look.color, shape=look.shape, appearance=list(look.labels))
            if look.labels:
                obj["evidence"] = " · ".join(look.labels)
        photo_pool = pool_for(obj, rows, selected_category, exact=obj["box"] == WHOLE_IMAGE)
        if region is None or not photo_pool:
            pending.append((obj, [], None, look))
            continue
        vector,color = reference_features(gallery, raw, ",".join(map(str,obj["box"])), region)
        nearby = gallery.rank(vector, color, photo_pool, limit=48 if obj["primary"] else 24)
        if nearby:
            # Strong appearance evidence can rescue a clean catalog photo taken from another angle.
            floor = max(.48 if look.labels and obj.get("role") in appearance.PLATES else MIN_SIMILARITY,
                        nearby[0]["similarity"] - (.22 if obj["primary"] else .17))
            nearby = [hit for hit in nearby if hit["similarity"] >= floor and vision.photo_path(web,hit["photo"])]
        pending.append((obj, nearby, region, look))
        all_names.update(hit["photo"] for hit in nearby)

    groups, flattened = [], {}
    with store.db(database) as connection:
        by_photo = products(connection,where,params,sorted(all_names)) if all_names else {}
        tags = knowledge.index(connection, [row["id"] for group in by_photo.values() for row in group]) if by_photo else {}
        for obj, nearby, region, look in pending:
            scored = []
            role = obj.get("role", "")
            for hit in nearby:
                name = hit["photo"]
                path = vision.photo_path(web, name)
                if not path:
                    continue
                identical = hit["similarity"] >= .86 and same_picture(region, path)
                plate = role in appearance.PLATES and look.labels
                if plate:
                    comparison = appearance.catalog_plate(path, path.stat().st_mtime_ns, role)
                    if not identical and appearance.conflicts(look, comparison):
                        continue
                    if look.color in appearance.WARM and comparison.color not in appearance.WARM:
                        continue
                    if look.pattern == "放射纹" and comparison.pattern != look.pattern:
                        continue
                    cues = [feature for feature in ("shape", "pattern") if getattr(look, feature)
                            and getattr(look, feature) == getattr(comparison, feature)]
                    visual_color = look.color and comparison.color and appearance.compatible_color(look.color, comparison.color)
                    if visual_color:
                        cues.append("color")
                    if hit["similarity"] < MIN_SIMILARITY and len(cues) < 2:
                        continue
                for item in by_photo.get(name,[]):
                    if not identical and plate and appearance.text_conflict(item["title"], role, look, catalog=True):
                        continue
                    attrs = tags.get(item["id"], {})
                    details = [getattr(look, field) for field in cues] if plate else []
                    details.extend(obj[field] for field in ("shape", "color") if obj.get(field) in attrs.get(field, []))
                    for facet in ("pattern","form"):
                        details.extend(term for term in obj.get(facet,[]) if term in attrs.get(facet,[]))
                    conflicts = [field for field in ("shape", "color") if obj.get(field) and attrs.get(field)
                                 and obj[field] not in attrs[field] and not (plate and field in cues)]
                    details = list(dict.fromkeys(details))
                    score = hit["similarity"] + .035*len(details) - .052*len(conflicts)
                    if role and boards.matches(role, item):
                        score += .028
                    strong = hit["similarity"] >= STRONG_SIMILARITY and not conflicts
                    if plate:
                        strong = strong and bool(visual_color) and (not look.pattern or "pattern" in cues)
                    scored.append((identical,score,{**item,
                        "match": "original" if identical else "similar" if hit["similarity"]>=MIN_SIMILARITY else "approximate",
                        "strongMatch": identical or strong,
                        "categoryLabel":CATEGORIES[item["category"]][0], "matchedDetails":details,
                        "differences": [{"shape": "器型", "color": "色调"}[field] for field in conflicts]}))
            scored.sort(key=lambda record:(not record[0],-record[1]))
            matches = [row for _,_,row in scored[:limit]]
            groups.append({**obj,"label":title_for(obj),"items":matches})
            for match in matches:
                flattened.setdefault(match["id"],match)
        if flattened:
            variants = specifications(connection,list(flattened))
            for group in groups:
                for item in group["items"]:
                    item["variants"] = variants.get(item["id"],[])
    return {"groups":groups, "items":list(flattened.values())[:LIMIT], "candidateCount":len(flattened),
            "qualityVersion": QUALITY_VERSION}


def sourcing_targets(result, image, category, material, only=None):
    targets = {}
    for index, group in enumerate(result["groups"]):
        key = group.get("sourcingKey", str(index))
        refined = "refinement" in group
        criteria = group.get("refinement", {})
        if only is not None and key not in only:
            continue
        target_category = category or next((item["category"] for item in group["items"]
                                            if item.get("match") == "original"), "")
        role = group.get("role") or {"plates": "plate", "bowls": "bowl", "cups": "cup", "dishes": "side",
                                     "sauce": "sauce"}.get(target_category, "")
        terms = [boards.ROLES[role][0]] if role in boards.ROLES else [CATEGORIES[target_category][0]] if target_category else []
        crop = vision.crop(image, group["box"])
        if crop is None:
            continue
        if role in appearance.PLATES:
            look, _ = appearance.plate_profile(crop, group.get("shape", ""), role=role)
        else:
            look = appearance.Appearance(group.get("color", ""), group.get("shape", ""))
        if criteria:
            shape = criteria.get("shape", look.shape)
            look = appearance.Appearance(criteria.get("color", look.color), look.shape if shape in appearance.FORM_CHOICES else shape,
                                         criteria.get("pattern", look.pattern))
        terms.extend(look.labels)
        terms.extend(appearance.refinement_labels(criteria))
        terms.extend(group.get("form", []))
        divided = "分格" in group.get("form", [])
        targets[key] = utp_sourcing.Search(role, tuple(terms), material, utp_sourcing.crop_file(crop),
                                            look=look, focused=refined or bool(group.get("primary")), divided=divided,
                                            refinement=tuple(criteria.items()))
        group["sourcingKey"] = key
    return targets


def attach_sourcing(result, image, sourcing, category, material):
    if sourcing is not None:
        if job := sourcing.start(sourcing_targets(result, image, category, material), fresh=True, queue=True):
            result["sourcing"] = job
    return result


def filters(query):
    warehouse = store.clean(query.get("warehouse", ""), 100)
    category = store.clean(query.get("category", ""), 30)
    material_group = store.clean(query.get("material_group", ""), 10)
    if material_group and material_group not in store.MATERIAL_GROUPS:
        raise store.Problem("请选择有效的材质分类。", 422)
    if category and (category not in CATEGORIES or category == "review"):
        raise store.Problem("请选择有效的餐具品类。", 422)
    return warehouse, category, material_group


def search(database, gallery, web, query, raw, report=None, *, sourcing=None, detail=False, image=None):
    if not gallery.ready:
        raise store.Problem("仓库图片索引暂时不可用，请稍后重试。", 503)
    warehouse, category, material_group = filters(query)
    if not LOCK.acquire(blocking=detail):
        raise store.Problem("其他图片正在查询，请稍后重试。", 429)
    try:
        box = query.get("box", "")
        # Decode the original once, with the same EXIF orientation used in the preview.
        if image is None:
            image = reference_crop(raw, "")
        where, values = product_filter(warehouse, category, material_group)
        with store.db(database) as connection:
            rows = list(connection.execute(f"SELECT p.photo,p.category,p.subtype,p.title FROM products p WHERE {where}", values))
        if box:
            try:
                selected = [int(value) for value in box.split(",")]
            except ValueError:
                selected = []
            if not vision.valid_box(selected) or vision.crop(image,selected) is None:
                raise store.Problem("框选区域太小或无效，请重新框选餐具。", 422)
            result = ranked_groups(database,gallery,web,raw,image,[{"box":selected}],rows,where,values,category,LIMIT)
            return attach_sourcing(result, image, sourcing, category, material_group)

        complete = {"box":WHOLE_IMAGE}
        best = []
        if rows:
            vector,color = reference_features(gallery, raw, "0,0,1000,1000",image)
            best = gallery.rank(vector,color,{row["photo"] for row in rows},limit=4)
        for hit in best:
            if hit["similarity"] >= .93 and (file := vision.photo_path(web,hit["photo"])) and same_picture(image,file):
                result = ranked_groups(database,gallery,web,raw,image,[complete],rows,where,values,category,LIMIT)
                return attach_sourcing(result, image, sourcing, category, material_group)

        observed = (report or {}).get("observed")
        if (report or {}).get("scene") == "菜单":
            return {"groups":[], "items":[], "message":"这是一份菜单，请上传餐具或摆台照片查询同款。"}
        objects = [obj for obj in visual_reference.localized_objects(
            raw, observed, image=image, refine="small_items" if detail else True) if obj["box"]]
        if not objects:
            if not visual_reference.localized_available():
                result = ranked_groups(database,gallery,web,raw,image,[complete],rows,where,values,category,LIMIT)
                result["message"] = "当前使用整图查询。照片有多件餐具时，可框选其中一件。"
            else:
                whole = {**complete, "primary": True, "label": title_for(complete), "items": []}
                result = {"groups": [whole], "items": [], "qualityVersion": QUALITY_VERSION,
                          "message": "没定位到清楚的单件餐具，1688 使用整图查询。你也可以在原图上框选要查的一件。"}
            return attach_sourcing(result, image, sourcing, category, material_group)
        result = ranked_groups(database,gallery,web,raw,image,objects,rows,where,values,category,PER_OBJECT)
        return attach_sourcing(result, image, sourcing, category, material_group)
    finally:
        LOCK.release()
