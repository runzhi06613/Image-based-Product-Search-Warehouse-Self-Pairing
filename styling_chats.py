"""Persistent private styling conversations and bounded reference analysis."""

import json
import os
import re
from threading import RLock
from uuid import uuid4

from analysis_workers import AnalysisWorkers
import boards
import assistant_queries
import photo_consultant
import database as store
import reference_documents as documents
import visual_reference


IDENTIFIER = re.compile(r"[0-9a-f]{32}")
WAITING = {"queued", "reading"}
WORKERS = 2


def indented(value):
    return "\n".join("    " + line for line in (value or "（空）").splitlines())


class StylingChats:
    def __init__(self, directory, *, refiner=None):
        self.active = directory / "active"
        self.archive = directory / "archive"
        self.refiner = refiner
        self.lock = RLock()
        self.pool = AnalysisWorkers(WORKERS, "tableware-reference")
        hold_recovery = os.environ.get("CATALOG_HOLD_CHAT_RECOVERY") == "1"
        for area in (self.active, self.archive):
            area.mkdir(parents=True, exist_ok=True)
            for folder in area.iterdir():
                if not IDENTIFIER.fullmatch(folder.name) or not (folder / "conversation.json").is_file():
                    continue
                with self.lock:
                    _, chat = self._load(folder.name, archived=True)
                    interrupted = False
                    for turn in chat["turns"]:
                        if turn["status"] == "matching":
                            turn.update(status="failed", answer="工作台重启，请重新提交这一轮需求。")
                            interrupted = True
                    for entry in chat["files"].values():
                        if entry["status"] in WAITING:
                            if hold_recovery:
                                entry.update(status="failed", error="迁移时附件尚未解析完成，请点重试继续。")
                                entry.pop("progress", None)
                                interrupted = True
                            else:
                                self.pool.submit(folder.name, self._read_file, folder.name, entry["id"])
                    if interrupted:
                        self._save(folder, chat)

    def _load(self, key, archived=False):
        if not isinstance(key, str) or not IDENTIFIER.fullmatch(key):
            raise store.Problem("这个搭配会话已失效。", 404)
        folder = self.active / key
        if archived and not folder.exists():
            folder = self.archive / key
        try:
            data = json.loads((folder / "conversation.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise store.Problem("这个搭配会话已归档或失效。", 404) from None
        return folder, data

    @staticmethod
    def _write(path, text):
        draft = path.with_suffix(path.suffix + ".tmp")
        draft.write_text(text, encoding="utf-8")
        draft.replace(path)

    def _save(self, folder, chat):
        self._write(folder / "conversation.json", json.dumps(chat, ensure_ascii=False, indent=2))
        if folder.parent == self.archive or chat.get("archived_at"):
            self._write(folder / "聊天记录.md", self._markdown(chat))

    @staticmethod
    def _markdown(chat):
        lines = ["# 餐具搭配聊天记录", "", f"创建 {chat['created_at']}", f"归档 {chat['archived_at']}"]
        for number, turn in enumerate(chat["turns"], 1):
            lines.extend(["", f"## 第 {number} 轮", "", "用户需求", "", indented(turn["request"]), "", "工作台答复", "",
                          indented(turn.get("answer") or "仍在处理")])
            for choice in turn.get("choices", []):
                lines.extend(["", indented(choice["name"] + "。" + (choice.get("rationale") or choice["description"]))])
                for role, entry in choice.get("itemReasons", {}).items():
                    lines.append(indented(f"{boards.ROLES[role][0]} · {entry['reason']}"))
                    if entry.get("relation"):
                        lines.append(indented("方案关联 · " + entry["relation"]))
            if decision := turn.get("decision"):
                lines.extend(["", "选品依据", ""])
                lines.extend(indented(f"{row['label']} · {row['detail']}") for row in decision.get("rows", []))
        lines.extend(["", "## 附件和解析文字"])
        for item in chat["files"].values():
            lines.extend(["", indented(item["name"]), f"文件 `files/{item['disk_name']}`"])
            parsed = item.get("report")
            if parsed:
                lines.extend(["", indented(parsed["summary"])])
                details = parsed.get("visualPages") or ([parsed["observed"]] if parsed.get("observed") else [])
                for frame in details:
                    for piece in frame.get("objects", []):
                        lines.append(indented(f"{boards.ROLES[piece['role']][0]} · {piece['evidence']}"))
                    if room := frame.get("room"):
                        lines.append(indented("；".join(value for value in (
                            room.get("observed"), room.get("positioning"), room.get("basis")) if value)))
                for result in parsed.get("menuFormat", []):
                    lines.append(indented(result["format"] + " · " + "、".join(result["basis"])))
                for page in parsed["pages"]:
                    lines.extend(["", f"第 {page['page']} 页 · {page['source']}", "", indented(page["text"])])
            elif item.get("error"):
                lines.extend(["", indented(item["error"])])
            else:
                lines.extend(["", "资料正在分析，完成后更新此处。"])
        legacy = chat.get("legacy", [])
        if legacy:
            lines.extend(["", "## 此前的参考图解析摘要", ""])
            lines.extend(indented(entry["summary"]) for entry in legacy)
        snapshot = chat.get("closing", {})
        if snapshot.get("draft"):
            lines.extend(["", "## 清空时的未提交需求", "", indented(snapshot["draft"])])
        return "\n".join(lines) + "\n"

    def create(self):
        key = uuid4().hex
        with self.lock:
            folder = self.active / key
            (folder / "files").mkdir(parents=True)
            self._save(folder, {"id": key, "created_at": store.utc_now(), "files": {}, "turns": []})
        return {"id": key}

    @staticmethod
    def _file_view(item):
        keys = ("id", "name", "media_type", "status", "error", "progress")
        view = {key: item[key] for key in keys if key in item}
        if parsed := item.get("report"):
            view["scene"], view["summary"] = parsed["scene"], parsed["summary"]
            view["palette"] = (parsed.get("observed") or {}).get("palette", [])
            frames = parsed.get("visualPages") or ([parsed["observed"]] if parsed.get("observed") else [])
            view["objects"] = [
                {key: obj[key] for key in ("role", "color", "shape", "pattern", "form", "evidence", "box") if key in obj}
                for frame in frames for obj in frame.get("objects", [])
            ][:16]
            view["canRefresh"] = (parsed.get("analysisVersion", 0) < visual_reference.OBSERVATION_VERSION
                                  and bool(parsed.get("observed")) and visual_reference.localized_available()
                                  and item["media_type"] in visual_reference.IMAGE_TYPES)
            view["room"] = next((frame["room"] for frame in frames if frame.get("room")), {})
            view["menuFormats"] = parsed.get("menuFormat", [])
            view["menu"] = [entry["label"] for entry in parsed["menu"][:16]]
            view["text"] = "\n\n".join(page["text"] for page in parsed["pages"] if page["text"])[:2500]
        return view

    def view(self, key):
        with self.lock:
            _, chat = self._load(key)
            turns = [{field: turn[field] for field in ("id", "request", "answer", "status", "at", "kind", "lookup", "decision") if field in turn}
                     for turn in chat["turns"]]
            return {"id": key, "turns": turns, "files": [self._file_view(item) for item in chat["files"].values() if item["included"]]}

    def add_file(self, key, attachment, name, media_type, raw):
        if not isinstance(attachment, str) or not IDENTIFIER.fullmatch(attachment):
            raise store.Problem("附件编号无效，请重新添加。", 422)
        name = re.split(r"[/\\]", name)[-1]
        name = "".join(char for char in name if char.isprintable()).strip()[:160] or "参考资料"
        with self.lock:
            folder, chat = self._load(key)
            if item := chat["files"].get(attachment):
                return self._file_view(item)
            if sum(item["included"] for item in chat["files"].values()) >= visual_reference.MAX_COUNT:
                raise store.Problem(f"最多添加 {visual_reference.MAX_COUNT} 份参考资料。", 422)
            disk_name = attachment + "." + documents.TYPES[media_type]
            (folder / "files" / disk_name).write_bytes(raw)
            item = {"id": attachment, "name": name, "media_type": media_type, "disk_name": disk_name,
                    "status": "queued", "included": True, "at": store.utc_now()}
            chat["files"][attachment] = item
            self._save(folder, chat)
            self.pool.submit(key, self._read_file, key, attachment)
            return self._file_view(item)

    def set_file(self, key, attachment, action):
        with self.lock:
            folder, chat = self._load(key)
            item = chat["files"].get(attachment)
            if not item or not item["included"]:
                raise store.Problem("没有找到这份参考资料。", 404)
            if action == "remove":
                item["included"] = False
            elif item["status"] == "failed" or (item["status"] == "ready" and self._file_view(item).get("canRefresh")):
                item.update(status="queued", error="")
                item.pop("progress", None)
                self.pool.submit(key, self._read_file, key, attachment)
            self._save(folder, chat)
            return self._file_view(item)

    def _update_file(self, key, attachment, **changes):
        with self.lock:
            folder, chat = self._load(key, archived=True)
            chat["files"][attachment].update(changes)
            self._save(folder, chat)

    def _read_file(self, key, attachment):
        try:
            with self.lock:
                folder, chat = self._load(key, archived=True)
                item = chat["files"][attachment]
                item["status"] = "reading"
                self._save(folder, chat)
                raw = (folder / "files" / item["disk_name"]).read_bytes()
            def progress(done, total):
                self._update_file(key, attachment, progress={"done": done, "total": total})

            parsed = documents.analyze(raw, item["media_type"], item["name"], progress, refiner=self.refiner)
            self._update_file(key, attachment, status="ready", report=parsed)
        except store.Problem as error:
            self._update_file(key, attachment, status="failed", error=str(error))
        except Exception as error:
            print(f"Reference analysis: {type(error).__name__}: {error}", flush=True)
            self._update_file(key, attachment, status="failed", error="参考资料暂时无法解析，请重试或更换文件。")

    @staticmethod
    def legacy_observations(raw):
        if not isinstance(raw, list) or len(raw) > visual_reference.MAX_COUNT:
            raise store.Problem("参考资料数量无效。", 422)
        return [item for value in raw if (item := visual_reference.normalize(value))]

    def image(self, key, attachment):
        raw, media_type, _ = self.reference_image(key, attachment)
        return raw, media_type

    def reference_image(self, key, attachment):
        with self.lock:
            folder, chat = self._load(key)
            item = chat["files"].get(attachment)
            if not item or not item["included"] or item["media_type"] not in visual_reference.IMAGE_TYPES:
                raise store.Problem("这张参考图暂不可预览。", 404)
            try:
                raw = (folder / "files" / item["disk_name"]).read_bytes()
            except FileNotFoundError:
                raise store.Problem("找不到原始参考图，请重新添加后查询。", 404) from None
            return raw, item["media_type"], item.get("report")

    def source_page(self, key, attachment, page=0):
        """Read an included private reference for a verified sourcing crop."""
        with self.lock:
            folder, chat = self._load(key, archived=True)
            item = chat["files"].get(attachment)
            if not item or not item["included"]:
                raise store.Problem("参考资料已移除。", 404)
            media_type = item["media_type"]
            raw = (folder / "files" / item["disk_name"]).read_bytes()
        if media_type == "application/pdf" and page:
            return documents.pdf_visual_page(raw, page)
        if media_type in visual_reference.IMAGE_TYPES and not page:
            return raw
        raise store.Problem("这份资料无法直接读取餐具图。", 422)

    def begin_turn(self, key, request, file_ids, legacy, options, previous, focus=None, photo_mode=None, policy=None, request_id=None):
        if request_id is not None and (not isinstance(request_id,str) or not IDENTIFIER.fullmatch(request_id)):
            raise store.Problem("搭配请求编号无效，请重新提交。", 422)
        old = self.legacy_observations(legacy)
        if (not isinstance(file_ids, list) or len(file_ids) + len(old) > visual_reference.MAX_COUNT
                or any(not isinstance(entry, str) or not IDENTIFIER.fullmatch(entry) for entry in file_ids)):
            raise store.Problem("参考资料数量或编号无效。", 422)
        if focus and focus["attachment"] not in file_ids:
            raise store.Problem("圈选的图片已移除，请重新选择。", 422)
        with self.lock:
            folder, chat = self._load(key)
            if any(turn["status"] == "matching" for turn in chat["turns"]):
                raise store.Problem("本轮搭配正在筛选，请稍后再提交。", 409)
            sources = []
            for entry in dict.fromkeys(file_ids):
                item = chat["files"].get(entry)
                if not item or not item["included"] or item["status"] != "ready":
                    raise store.Problem("有参考资料还没有识别完成。", 422)
                sources.append((entry, folder / "files" / item["disk_name"], item["media_type"], item["report"]))
            history = [turn["request"] for turn in chat["turns"] if turn["status"] == "ready" and turn["request"]
                       and turn.get("kind") != "lookup" and not assistant_queries.requested(turn["request"])][-10:]
            turn_id = request_id or uuid4().hex
            if any(turn["id"] == turn_id for turn in chat["turns"]):
                raise store.Problem("该轮搭配已提交。", 409)
            chat["turns"].append({"id": turn_id, "request": request, "status": "matching", "at": store.utc_now(),
                                  "files": file_ids, "legacy": old, "options": options, "previous": previous})
            if photo_mode is not None:
                chat["turns"][-1]["consultant"] = {"scope": photo_mode, "focus": focus}
            if policy is not None:
                chat["turns"][-1]["assistant_policy"] = policy
            if old:
                chat["legacy"] = old
            self._save(folder, chat)
        return turn_id, history, sources, old

    def last_choices(self, key):
        with self.lock:
            _, chat = self._load(key)
            return next(([entry["picks"] for entry in turn["choices"]] for turn in reversed(chat["turns"])
                         if turn.get("choices") and not assistant_queries.requested(turn["request"])), [])

    def selection_context(self, key, *, turn_id=None, picks=None, archived=False):
        with self.lock:
            _, chat = self._load(key, archived=archived)
            history = []
            latest = None
            for turn in chat["turns"]:
                if turn.get("status") != "ready" or turn.get("kind") == "lookup":
                    continue
                if (turn.get("choices") and (not turn_id or turn["id"] == turn_id)
                        and (picks is None or any(choice["picks"] == picks for choice in turn["choices"]))):
                    latest = (turn, history[-10:])
                if turn.get("request") and not assistant_queries.requested(turn["request"]):
                    history.append(turn["request"])
            if not latest:
                return None
            turn, history = latest
            if "analysisContext" in turn:
                return {"turn":turn, "history":history, "visual":turn["analysisContext"]}
            reports = [chat["files"][entry]["report"] for entry in turn.get("files", [])
                       if entry in chat["files"] and chat["files"][entry].get("report")
                       and all(field in chat["files"][entry]["report"] for field in ("observed", "menu"))]
            visual = documents.matching_context(reports, turn.get("legacy", []))
            return {"turn": turn, "history": history, "visual": visual}

    def record_lookup(self, key, request, result):
        with self.lock:
            folder, chat = self._load(key)
            facts = []
            for item in result["items"]:
                fields = [item["sku"], item["id"] if "id" in result["fields"] else "",
                          item["facts"] if "dimensions" in result["fields"] else ""]
                facts.append(f"{item['title']}（{item['warehouse']} · {item['series']}）{' · '.join(filter(None, fields))}")
            summary = "\n".join([result["summary"], *facts])
            chat["turns"].append({"id": uuid4().hex, "request": request, "status": "ready", "kind": "lookup",
                                  "at": store.utc_now(), "answer": summary, "lookup": result})
            self._save(folder, chat)

    def references(self, key, sources, legacy, focus=None):
        def needs_detection(parsed):
            return visual_reference.localized_available() and parsed.get("analysisVersion", 0) < visual_reference.OBSERVATION_VERSION

        def needs_catalog_review(parsed):
            return self.refiner and parsed.get("catalogReviewVersion", 0) < documents.CATALOG_REVIEW_VERSION

        def enrich(source):
            attachment, path, media_type, parsed = source
            try:
                raw = path.read_bytes()
                if needs_detection(parsed):
                    new = visual_reference.refresh_observation(raw, parsed["observed"], refine=False)
                    parsed = documents.report(parsed["menu"], new, parsed["pages"])
                if needs_catalog_review(parsed):
                    parsed = documents.review_catalog(parsed, raw, self.refiner)
                self._update_file(key, attachment, report=parsed)
            except (OSError, store.Problem):
                pass
            return attachment, path, media_type, parsed

        pending = {}
        for source in sources:
            attachment, _, media_type, parsed = source
            if (media_type in visual_reference.IMAGE_TYPES and parsed.get("observed") and not parsed.get("menu")
                    and (needs_detection(parsed) or needs_catalog_review(parsed))):
                pending[attachment] = self.pool.submit(key, enrich, source)

        reports, queries, target = [], [], None
        for reference_no, source in enumerate(sources, 1):
            job = pending.get(source[0])
            attachment, path, media_type, parsed = job.result() if job is not None else source
            reports.append(parsed)
            if focus and focus["attachment"] == attachment:
                if media_type not in visual_reference.IMAGE_TYPES:
                    raise store.Problem("请在 JPG、PNG 或 WebP 参考图上圈选。", 422)
                target = path, photo_consultant.focus_query(focus, parsed.get("observed"))
            if media_type == "application/pdf":
                queries.extend((path, frame["page"], [dict(obj,reference_no=reference_no) for obj in frame["objects"]])
                               for frame in parsed.get("visualPages", [])
                               if frame.get("objects"))
            elif (frame := parsed.get("observed")) and frame.get("objects"):
                queries.append((path, 0, [dict(obj,reference_no=reference_no) for obj in frame["objects"]]))
            elif frame and frame["scene"] == "餐具特写" and len(frame["pieces"]) == 1:
                queries.append((path, 0, [{**frame["pieces"][0], "box": [0, 0, 1000, 1000], "reference_no":reference_no}]))
        visual = documents.matching_context(reports, legacy)
        if target and visual:
            path, obj = target
            role = obj["role"]
            visual["focusRole"] = role
            visual["pieces"] = [piece for piece in visual["pieces"] if piece["role"] != role]
            visual["pieces"].insert(0, obj)
            queries = [(path, 0, [obj]), *((p, page, [piece for piece in objs if piece["role"] != role]) for p, page, objs in queries)]
        return visual, queries

    def finish_turn(self, key, turn_id, result=None, error=""):
        with self.lock:
            folder, chat = self._load(key, archived=True)
            turn = next(entry for entry in chat["turns"] if entry["id"] == turn_id)
            if result is None:
                turn.update(status="failed", answer=error)
            else:
                answer = " ".join([result["summary"], f"给出 {len(result['choices'])} 套可选搭配。", *result["notes"]])
                choices = []
                for choice in result["choices"]:
                    entry = {field: choice[field] for field in ("name", "description", "rationale", "picks")}
                    entry.update({field: choice[field] for field in ("pairingSummary", "pairingNotes", "menuCoverage", "designIntent", "designPalette", "shortages") if field in choice})
                    entry["itemReasons"] = {item["role"]: {"id":item["id"], "reason":item["selectionReason"],
                                            "relation":item.get("pairingRelation", ""), "menuDishes":item.get("menuDishes", []),
                                            "matchReview":item.get("matchReview")}
                                            for item in choice["items"] if item.get("selectionReason")}
                    choices.append(entry)
                results = folder / "results"
                results.mkdir(mode=0o700, exist_ok=True)
                public = {field: value for field, value in result.items() if field != "analysisContext"}
                self._write(results / (turn_id + ".json"), json.dumps(public, ensure_ascii=False))
                turn.update(status="ready", answer=answer, choices=choices, engine=result["engine"],
                            decision=result.get("decision"), analysisContext=result.get("analysisContext"),
                            shortages=result.get("shortages", []), sourcing=result.get("sourcing"))
            self._save(folder, chat)

    def turn_result(self, key, turn_id):
        if not isinstance(turn_id,str) or not IDENTIFIER.fullmatch(turn_id):
            raise store.Problem("搭配请求编号无效。", 422)
        with self.lock:
            folder, chat = self._load(key)
            turn = next((entry for entry in chat["turns"] if entry["id"] == turn_id), None)
            if turn is None:
                raise store.Problem("尚未收到本次搭配请求。", 404)
            result = {"turnId":turn_id, "status":turn["status"]}
            if turn["status"] == "ready":
                try:
                    result["result"] = json.loads((folder / "results" / (turn_id+".json")).read_text(encoding="utf-8"))
                except FileNotFoundError:
                    raise store.Problem("请从本次聊天记录查看该轮搭配。", 404) from None
                if turn.get("sourcing"):
                    result["result"]["sourcing"] = turn["sourcing"]
            elif turn["status"] == "failed":
                result["error"] = turn.get("answer") or "本轮搭配未能完成。"
            return result

    def update_sourcing(self, key, turn_id, job):
        with self.lock:
            try:
                folder, chat = self._load(key, archived=True)
            except store.Problem:
                return
            turn = next((entry for entry in chat["turns"] if entry["id"] == turn_id), None)
            if not turn or (turn.get("sourcing") or {}).get("id") != job.get("id"):
                return
            entries=turn["sourcing"]["entries"]
            for name, entry in job["entries"].items():
                if entry.get("status") != "pending" or entries.get(name,{}).get("status") == "pending":
                    entries[name]=entry
            self._save(folder,chat)

    def rationale(self, key, picks):
        with self.lock:
            try:
                _, chat = self._load(key, archived=True)
            except store.Problem:
                return ""
            return next((choice["rationale"] for turn in reversed(chat["turns"]) for choice in turn.get("choices", [])
                         if choice["picks"] == picks and choice.get("rationale")), "")

    def clear(self, key, body):
        with self.lock:
            folder, chat = self._load(key, archived=True)
            if folder.parent == self.archive:
                return {"archived": key}
            legacy = self.legacy_observations(body.get("legacy", []))
            if legacy:
                chat["legacy"] = legacy
            chat["closing"] = {"draft": store.clean(body.get("draft", ""), 600),
                               "options": boards.selection_options(body.get("options", {})),
                               "picks": boards.pick_ids(body.get("picks", {}))}
            chat["archived_at"] = store.utc_now()
            self._save(folder, chat)
            folder.rename(self.archive / key)
            return {"archived": key}
