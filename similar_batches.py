"""Persistent photo batches for the warehouse-only visual search page."""

from datetime import datetime, timezone
import json
import re
from threading import Lock
from uuid import uuid4

from analysis_workers import AnalysisWorkers
import database as store
import product_visual_search as vision
import reference_documents
import similar_appearance as appearance
import similar_search
import visual_reference


LIMIT = 6
HISTORY_PAGE = 20
KEY = re.compile(r"[0-9a-f]{32}")
FILTERS = ("warehouse", "category", "material_group")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_file(path, data):
    staging = path.with_suffix(path.suffix + ".pending")
    staging.write_bytes(data)
    staging.replace(path)


def write_json(path, value):
    write_file(path, json.dumps(value, ensure_ascii=False, allow_nan=False).encode())


def refinements_pending(photo):
    return any(job["status"] == "pending" for job in photo.get("refinements", {}).values())


def sourcing_entry(lookup):
    return {"status": "pending", "searchUrl": lookup.search_link, "visual": True}


class Batches:
    def __init__(self, server, folder, web):
        self.server = server
        self.folder = folder
        self.web = web
        self.lock = Lock()
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.workers = AnalysisWorkers(similar_search.CONCURRENT_SEARCHES, "similar-search")
        for path in self.folder.iterdir():
            if not KEY.fullmatch(path.name) or not (path / "batch.json").is_file():
                continue
            batch = read_json(path / "batch.json")
            key = batch["id"]
            for index, photo in enumerate(batch["photos"]):
                if photo["status"] in {"queued", "searching", "sourcing"}:
                    self.workers.submit(key, self.run_match, key, index, photo["status"] == "sourcing")
                for group, job in photo.get("refinements", {}).items():
                    if job["status"] == "pending":
                        self.workers.submit(key, self.run_refinement, key, index, int(group), job["id"], priority=-1)

    def create(self, request):
        files = request.get("photos")
        if not isinstance(files, list) or not 1 <= len(files) <= LIMIT:
            raise store.Problem(f"每批请选择 1 至 {LIMIT} 张照片。", 422)
        filters = dict(zip(FILTERS, similar_search.filters(request)))
        photos = []
        for file in files:
            if not isinstance(file, dict):
                raise store.Problem("照片信息无效，请重新选择。", 422)
            box = file.get("box")
            if box is not None and (not isinstance(box, list) or not vision.valid_box(box)):
                raise store.Problem("框选区域无效，请重新框选餐具。", 422)
            photos.append({"name": store.clean(file.get("name", ""), 160) or f"照片 {len(photos) + 1}",
                           "box": box, "status": "waiting", "uploaded": False, "groupCount": 0, "revision": 0})
        key = uuid4().hex
        batch = {"id": key, "createdAt": datetime.now(timezone.utc).isoformat(), "filters": filters, "photos": photos}
        with self.lock:
            folder = self.folder / key
            folder.mkdir(mode=0o700)
            write_json(folder / "batch.json", batch)
        return batch

    def load(self, key, slot=None):
        if not KEY.fullmatch(key):
            raise store.Problem("找不到这批照片。", 404)
        folder = self.folder / key
        try:
            batch = read_json(folder / "batch.json")
        except FileNotFoundError:
            raise store.Problem("找不到这批照片。", 404) from None
        if slot is not None and not 0 <= slot < len(batch["photos"]):
            raise store.Problem("找不到这张照片。", 404)
        return folder, batch

    def view(self, key):
        return self.load(key)[1]

    def history(self, before):
        records = []
        for path in self.folder.iterdir():
            if not KEY.fullmatch(path.name):
                continue
            try:
                batch = read_json(path / "batch.json")
            except FileNotFoundError:
                continue
            if before and batch["createdAt"] >= before:
                continue
            photos = batch["photos"]
            if not any(photo["uploaded"] for photo in photos):
                continue
            records.append({"id": batch["id"], "createdAt": batch["createdAt"], "photoCount": len(photos),
                            "cover": next(index for index, photo in enumerate(photos) if photo["uploaded"]),
                            "name": photos[0]["name"], "groupCount": sum(photo["groupCount"] for photo in photos),
                            "pending": any(photo["status"] in {"queued", "searching", "sourcing"} or refinements_pending(photo)
                                           for photo in photos)})
        records.sort(key=lambda batch: batch["createdAt"], reverse=True)
        return {"batches": records[:HISTORY_PAGE], "next": records[HISTORY_PAGE - 1]["createdAt"]
                if len(records) > HISTORY_PAGE else None}

    def image(self, key, slot, variant):
        folder, batch = self.load(key, slot)
        if not batch["photos"][slot]["uploaded"]:
            raise store.Problem("这张照片尚未上传。", 404)
        return (folder / f"{slot}.{variant}").read_bytes()

    def upload(self, key, slot, raw, report=None):
        if len(raw) > visual_reference.MAX_BYTES:
            raise store.Problem("每张照片须在 10 MB 以内。", 413)
        # Idempotent if the upload reached the server before a network timeout.
        _, batch = self.load(key, slot)
        if batch["photos"][slot]["uploaded"]:
            return batch
        view = reference_documents.browser_preview(raw, 1600)
        thumb = reference_documents.browser_preview(view, 180)
        with self.lock:
            folder, batch = self.load(key, slot)
            photo = batch["photos"][slot]
            if photo["uploaded"]:
                return batch
            for ext, contents in (("original", raw), ("webp", view), ("thumb", thumb)):
                write_file(folder / f"{slot}.{ext}", contents)
            photo.update(status="queued", uploaded=True)
            if report and report.get("scene") == "菜单":
                photo["menu"] = True
            write_json(folder / "batch.json", batch)
            self.workers.submit(key, self.run_match, key, slot, False)
            return batch

    def retry(self, key, slot, *, refresh=False):
        with self.lock:
            folder, batch = self.load(key, slot)
            photo = batch["photos"][slot]
            if refinements_pending(photo):
                raise store.Problem("这张照片还有单件重搜在处理。", 409)
            if photo["status"] != "failed" and not (refresh and photo["status"] == "ready"):
                return batch
            photo.update(status="queued", groupCount=0, sourcingPending=0)
            photo.pop("error", None)
            photo.pop("refinements", None)
            write_json(folder / "batch.json", batch)
            self.workers.submit(key, self.run_match, key, slot, False)
            return batch

    def start_refinement(self, key, slot, request):
        if not isinstance(request, dict) or type(request.get("group")) is not int or not vision.valid_box(request.get("box")):
            raise store.Problem("请选择要重搜的一件餐具。", 422)
        index = request["group"]
        criteria = similar_search.refinements(request.get("criteria"))
        with self.lock:
            folder, batch = self.load(key, slot)
            photo = batch["photos"][slot]
            if photo["status"] not in {"ready", "sourcing"}:
                raise store.Problem("请等这张照片出结果后再单件重搜。", 409)
            result = read_json(folder / f"{slot}.json")
            if not 0 <= index < len(result["groups"]) or result["groups"][index]["box"] != request["box"]:
                raise store.Problem("餐具位置已更新，请重新点选。", 409)
            jobs = photo.setdefault("refinements", {})
            previous = jobs.get(str(index))
            if previous and previous["status"] == "pending":
                if previous["criteria"] != criteria:
                    raise store.Problem("这件餐具正在重搜，请稍后再修改。", 409)
                return {"revision": photo["revision"], "job": previous}
            job = {"id": uuid4().hex, "criteria": criteria, "status": "pending"}
            jobs[str(index)] = job
            photo["revision"] += 1
            write_json(folder / "batch.json", batch)
            self.workers.submit(key, self.run_refinement, key, slot, index, job["id"], priority=-1)
            return {"revision": photo["revision"], "job": job}

    def result(self, key, slot):
        with self.lock:
            folder, batch = self.load(key, slot)
            photo = batch["photos"][slot]
            if photo["status"] not in {"ready", "sourcing"}:
                raise store.Problem("这张照片还没有查询结果。", 404)
            result = read_json(folder / f"{slot}.json")
            for index, group in enumerate(result["groups"]):
                group["groupIndex"] = index
            entries = result.get("sourcing", {}).get("entries", {})
            if result.get("qualityVersion") != similar_search.QUALITY_VERSION:
                result["groups"] = appearance.focus_order(result["groups"])
                for group in result["groups"]:
                    if "refinement" not in group:
                        entries.pop(group.pop("sourcingKey", None), None)
                result["message"] = "这条记录来自旧版。可用「复查这张」重新核对仓库实拍和 1688 商品图。"
            for group in result["groups"]:
                entry = entries.get(group.get("sourcingKey"))
                if not entry or entry["status"] != "ready":
                    continue
                pattern = next((label for label in group.get("appearance", []) if label.endswith("纹")), "")
                criteria = group.get("refinement", {})
                look = appearance.Appearance(criteria.get("color", group.get("color", "")),
                                             criteria.get("shape", group.get("shape", "")), criteria.get("pattern", pattern))
                divided = "分格" in group.get("form", [])
                entry["items"] = [item for item in entry.get("items", []) if not appearance.text_conflict(
                    item["title"], group.get("role"), look, divided)]
                if not entry["items"]:
                    entry["status"] = "empty"
            return {"revision": photo["revision"], "result": result}

    def set_result(self, folder, batch, slot, result):
        pending = sum(entry["status"] == "pending" for entry in result.get("sourcing", {}).get("entries", {}).values())
        photo = batch["photos"][slot]
        photo.update(status="sourcing" if pending else "ready", sourcingPending=pending,
                     groupCount=len(result["groups"]), revision=photo["revision"] + 1,
                     qualityVersion=result.get("qualityVersion", similar_search.QUALITY_VERSION))
        write_json(folder / f"{slot}.json", result)
        write_json(folder / "batch.json", batch)

    def sourced(self, key, slot, target, entry):
        with self.lock:
            folder, batch = self.load(key, slot)
            if batch["photos"][slot]["status"] != "sourcing":
                return
            result = read_json(folder / f"{slot}.json")
            current = result.get("sourcing", {}).get("entries", {}).get(target)
            if not current or current["status"] != "pending":
                return
            current.update(entry)
            self.set_result(folder, batch, slot, result)

    def refine(self, key, slot, index, token):
        with self.lock:
            folder, batch = self.load(key, slot)
            photo = batch["photos"][slot]
            job = photo.get("refinements", {}).get(str(index))
            if not job or job["id"] != token or job["status"] != "pending":
                return
            result = read_json(folder / f"{slot}.json")
            group = result["groups"][index]
        raw = (folder / f"{slot}.original").read_bytes()
        image = similar_search.reference_crop(raw, "")
        criteria = job["criteria"]
        updated = {**group, "refinement": criteria, "refinementVersion": token, "sourcingKey": f"{index}-{token}"}
        updated["items"] = similar_search.refine_group(self.server.database, self.server.gallery, self.web, batch["filters"],
                                                       raw, image, group, criteria)
        targets = similar_search.sourcing_targets({"groups": [updated]}, image,
                                                  batch["filters"]["category"], batch["filters"]["material_group"])
        if not targets:
            updated.pop("sourcingKey", None)
        with self.lock:
            folder, batch = self.load(key, slot)
            photo = batch["photos"][slot]
            current_job = photo.get("refinements", {}).get(str(index))
            if not current_job or current_job["id"] != token:
                return
            result = read_json(folder / f"{slot}.json")
            old = result["groups"][index]
            entries = result.setdefault("sourcing", {}).setdefault("entries", {})
            entries.pop(old.get("sourcingKey"), None)
            entries.update({target: sourcing_entry(lookup) for target, lookup in targets.items()})
            result["groups"][index] = updated
            result["candidateCount"] = len({item["id"] for piece in result["groups"] for item in piece["items"]})
            del photo["refinements"][str(index)]
            self.set_result(folder, batch, slot, result)
        self.server.sourcing.watch(targets, lambda target, entry: self.sourced(key, slot, target, entry),
                                   scope=key, fresh=True)

    def run_refinement(self, key, slot, index, token):
        try:
            self.refine(key, slot, index, token)
        except Exception as error:
            print(f"Single tableware search: {type(error).__name__}", flush=True)
            with self.lock:
                folder, batch = self.load(key, slot)
                photo = batch["photos"][slot]
                job = photo.get("refinements", {}).get(str(index))
                if job and job["id"] == token:
                    job.update(status="failed", error=str(error) if isinstance(error, store.Problem)
                               else "这件餐具暂时无法重搜，可以再试一次。")
                    photo["revision"] += 1
                    write_json(folder / "batch.json", batch)

    def match(self, key, slot, resume):
        with self.lock:
            folder, batch = self.load(key, slot)
            photo = batch["photos"][slot]
            if resume:
                result = read_json(folder / f"{slot}.json")
                resume = (result.get("qualityVersion") == similar_search.QUALITY_VERSION or
                          any("refinement" in group for group in result["groups"]) or refinements_pending(photo))
            if not resume:
                photo["status"] = "searching"
                write_json(folder / "batch.json", batch)
        raw = (folder / f"{slot}.original").read_bytes()
        image = similar_search.reference_crop(raw, "")
        query = dict(batch["filters"])
        if photo["box"]:
            query["box"] = ",".join(map(str, photo["box"]))
        category, material = query["category"], query["material_group"]
        if resume:
            only = {target for target, entry in result["sourcing"]["entries"].items() if entry["status"] == "pending"}
            targets = similar_search.sourcing_targets(result, image, category, material, only=only)
            if not only:
                with self.lock:
                    folder, batch = self.load(key, slot)
                    self.set_result(folder, batch, slot, read_json(folder / f"{slot}.json"))
        else:
            report = {"scene": "菜单"} if photo.get("menu") else None
            result = similar_search.search(self.server.database, self.server.gallery, self.web,
                                           query, raw, report, detail=True, image=image)
            result["qualityVersion"] = similar_search.QUALITY_VERSION
            result.pop("items", None)
            targets = similar_search.sourcing_targets(result, image, category, material)
            if targets:
                result["sourcing"] = {"entries": {target: sourcing_entry(lookup)
                                                  for target, lookup in targets.items()}}
            with self.lock:
                folder, batch = self.load(key, slot)
                self.set_result(folder, batch, slot, result)
        self.server.sourcing.watch(targets, lambda target, entry: self.sourced(key, slot, target, entry),
                                   scope=key, fresh=not resume)

    def run_match(self, key, slot, resume):
        try:
            self.match(key, slot, resume)
        except Exception as error:
            print(f"Photo search: {type(error).__name__}", flush=True)
            with self.lock:
                folder, batch = self.load(key, slot)
                batch["photos"][slot].update(status="failed", sourcingPending=0, error=str(error)
                                            if isinstance(error, store.Problem) else "这张照片查询失败，可重试。")
                write_json(folder / "batch.json", batch)
