#!/usr/bin/env python3
"""Run the internal tableware workbench and warehouse on one local port."""

import argparse
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, quote, unquote, urlsplit

import appearance_cache
import boards
import database as store
import image_jobs
import product_visual_search
import recommendations
import restaurant_references
import photo_consultant
import assistant_policy
import assistant_queries
import catalog_review
import catalog_matching
import reference_documents
import selection_export
import similar_batches
import similar_search
import styling_chats
import utp_sourcing
import visual_reference


WEB = store.ROOT / "web"
FILES = {
    "/": "workbench.html", "/warehouse": "admin.html", "/warehouse/": "admin.html",
    "/similar": "similar.html", "/similar/": "similar.html", "/similar.css": "similar.css", "/similar.js": "similar.js",
    "/workbench.css": "workbench.css", "/workbench.js": "workbench.js",
    "/workspace.js": "workspace.js",
    "/shared.css": "shared.css", "/shared.js": "shared.js", "/admin.css": "admin.css", "/admin.js": "admin.js",
}
MEDIA = re.compile(r"/(media|photo)/((?:item|spec)-[0-9a-f]{24}\.(?:jpe?g|png|webp))")
RENDER = re.compile(r"/(renders|samples)/([a-z0-9-]{1,55}\.png)")
CHAT = re.compile(r"/api/workbench/chat/([0-9a-f]{32})(?:/(archive|reference)(?:/([0-9a-f]{32})/(retry|remove))?)?")
REFERENCE_IMAGE = re.compile(r"/api/workbench/chat/([0-9a-f]{32})/reference/([0-9a-f]{32})/image")
SOURCING = re.compile(r"/api/workbench/sourcing/([0-9a-f]{32})")
SIMILAR_BATCH = re.compile(r"/api/workbench/similar/batches(?:/([0-9a-f]{32})(?:/([0-5])(/image)?)?)?")
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def workspace_assets():
    files = {name: (WEB / name).read_bytes() for name in sorted(set(FILES.values()))
             if name.endswith((".html", ".css", ".js"))}
    digest = hashlib.sha256()
    for name, contents in files.items():
        digest.update(name.encode("ascii"))
        digest.update(contents)
    version = digest.hexdigest()[:14]
    marker = version.encode("ascii")
    for name, contents in files.items():
        if name.endswith(".html"):
            files[name] = contents.replace(b"__WORKSPACE_VERSION__", marker)
        elif name.endswith(".js"):
            link = b'"/shared.js?v=' + marker + b'"'
            files[name] = contents.replace(b'"/shared.js"', link).replace(b'"./shared.js"', link)
    return version, files


class Workbench(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, port, database):
        public_url = os.environ.get("CATALOG_PUBLIC_URL", "").strip()
        self.public_host = None
        self.access_user = os.environ.get("CATALOG_ACCESS_USER", "catalog").encode()
        self.access_hash = os.environ.get("CATALOG_ACCESS_SHA256", "").strip().lower()
        if public_url:
            origin = urlsplit(public_url)
            if origin.scheme != "https" or not origin.hostname or origin.netloc != origin.hostname or origin.path not in ("", "/") or origin.query or origin.fragment:
                raise ValueError("CATALOG_PUBLIC_URL must be an HTTPS origin without a path")
            if not re.fullmatch(r"[0-9a-f]{64}", self.access_hash) or not self.access_user or b":" in self.access_user:
                raise ValueError("Public access requires CATALOG_ACCESS_USER and CATALOG_ACCESS_SHA256")
            self.public_host = origin.hostname
        super().__init__(("127.0.0.1", port), Handler)
        self.asset_version, self.frontend = workspace_assets()
        self.database = database
        appearance_cache.configure(database.resolve().parent)
        self.images = image_jobs.Images(database)
        self.gallery = product_visual_search.Gallery()
        self.sourcing = utp_sourcing.Sourcing(gallery=self.gallery,
                                              history_path=database.resolve().parent / "utp-supplier-recall.json")
        samples = store.ROOT / "data/ai-samples.json"
        self.samples = json.loads(samples.read_text(encoding="utf-8")) if samples.is_file() else {}
        metadata = store.ROOT / "data/restored-images.json"
        if not metadata.is_file():
            metadata = store.ROOT / "data/image-index.json"
        self.image_summary = json.loads(metadata.read_text(encoding="utf-8")) if metadata.is_file() else {}
        self.appearances = self.image_summary.pop("images", {})
        for name in ("supplier-images.json", "ceramic-images.json"):
            metadata = store.ROOT / "data" / name
            if metadata.is_file():
                items = json.loads(metadata.read_text(encoding="utf-8"))
                self.appearances.update(items.get("images", items))
        self.chats = styling_chats.StylingChats(database.resolve().parent / (database.stem + "-styling-chats"),
                                               refiner=self.refine_reference if self.gallery.ready else None)
        self.similar_batches = similar_batches.Batches(
            self, database.resolve().parent / (database.stem + "-similar-history"), WEB)

    def refine_reference(self, raw, observed):
        with store.db(self.database) as connection:
            return catalog_matching.refine_single_product(connection, raw, observed, self.gallery, self.appearances)


class Handler(BaseHTTPRequestHandler):
    server_version = "TablewareWorkbench/2"

    def setup(self):
        super().setup()
        self.connection.settimeout(25)

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        self.dispatch("GET")

    def do_HEAD(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PATCH(self):
        self.dispatch("PATCH")

    def send(self, status, data, mime, cache="no-store", extra=None):
        self.send_response(status)
        headers = {
            "Content-Type": mime, "Content-Length": str(len(data)), "Cache-Control": cache,
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        }
        headers.update(extra or {})
        if status == 304:
            headers.pop("Content-Length", None)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def json(self, value, status=200):
        self.send(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode(), "application/json; charset=utf-8")

    def check_origin(self, method):
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origins = {f"http://{name}" for name in allowed}
        if self.server.public_host:
            allowed.update((self.server.public_host, f"{self.server.public_host}:443"))
            origins.add(f"https://{self.server.public_host}")
        if self.headers.get("Host", "").lower() not in allowed:
            raise store.Problem("请使用工作台地址。", 403)
        if method == "GET":
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin not in origins:
            raise store.Problem("请在工作台页面操作。", 403)
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            raise store.Problem("请在工作台页面操作。", 403)

    def check_access(self):
        if not self.server.public_host:
            return True
        authorization = self.headers.get("Authorization", "")
        scheme, _, credentials = authorization.partition(" ")
        if scheme.lower() == "basic" and len(credentials) < 1024:
            try:
                user, separator, password = base64.b64decode(credentials, validate=True).partition(b":")
                exact_user = hmac.compare_digest(user, self.server.access_user)
                exact_password = hmac.compare_digest(hashlib.sha256(password).hexdigest(), self.server.access_hash)
                if separator and exact_user and exact_password:
                    return True
            except ValueError:
                pass
        self.send(401, "此工作台需要公司访问凭据。".encode(), "text/plain; charset=utf-8",
                  extra={"WWW-Authenticate": 'Basic realm="Tableware Workbench", charset="UTF-8"'})
        return False

    def body(self, max_bytes=16000):
        if self.headers.get_content_type() != "application/json":
            raise store.Problem("请求格式须为 JSON。", 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= max_bytes:
                raise store.Problem("提交内容太长或为空。", 413)
            body = json.loads(self.rfile.read(length))
        except (UnicodeError, ValueError) as exc:
            raise store.Problem("请求中的 JSON 无法解析。") from exc
        if not isinstance(body, dict):
            raise store.Problem("请求格式有误。")
        return body

    def uploaded_reference(self, types):
        if self.headers.get_content_type() not in types:
            supported = "JPG、PNG、WebP 或 PDF" if "application/pdf" in types else "JPG、PNG 或 WebP"
            raise store.Problem(f"请选择 {supported} 文件。", 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise store.Problem("附件上传不完整，请重新选择。", 400) from None
        if not 0 < length <= visual_reference.MAX_BYTES:
            raise store.Problem("参考资料须在 10 MB 以内。", 413)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise store.Problem("附件上传不完整，请重新选择。", 400)
        return raw

    def chat_api(self, method, chat, operation, attachment, action, *, query=None):
        chats = self.server.chats
        if method == "GET" and not operation:
            if (query or {}).get("result"):
                return self.json(chats.turn_result(chat, query["result"]))
            result = chats.view(chat)
            if (query or {}).get("selection") == "1":
                if context := chats.selection_context(chat):
                    with store.db(self.server.database) as connection:
                        result["selection"] = recommendations.review_saved_selection(
                            connection, context, self.server.appearances)
            self.json(result)
        elif method == "POST" and operation == "archive" and not attachment:
            self.json(chats.clear(chat, self.body()))
        elif method == "POST" and operation == "reference" and attachment:
            self.body()
            self.json(chats.set_file(chat, attachment, action))
        elif method == "POST" and operation == "reference":
            types = reference_documents.TYPES if reference_documents.pdf_available() else visual_reference.IMAGE_TYPES
            raw = self.uploaded_reference(types)
            name = unquote(self.headers.get("X-Reference-Name", ""))
            self.json(chats.add_file(chat, self.headers.get("X-Reference-Id"), name, self.headers.get_content_type(), raw), 202)
        else:
            raise store.Problem("这里没有这个操作。", 404)

    def similar_batch_api(self, method, query, key, position, preview):
        batches = self.server.similar_batches
        if not key:
            if method == "GET":
                return self.json(batches.history(query.get("before", "")))
            if method == "POST":
                return self.json(batches.create(self.body()), 201)
        elif position is None and method == "GET":
            return self.json(batches.view(key))
        elif position is not None:
            slot = int(position)
            if method == "GET":
                if preview:
                    variant = "thumb" if query.get("size") == "thumb" else "webp"
                    return self.send(200, batches.image(key, slot, variant), "image/webp", cache="private, max-age=3600")
                return self.json(batches.result(key, slot))
            if method == "POST" and not preview:
                report = None
                if self.headers.get_content_type() == "application/json":
                    source = self.body()
                    if source.get("retry") is True:
                        return self.json(batches.retry(key, slot, refresh=source.get("refresh") is True), 202)
                    if "refine" in source:
                        return self.json(batches.start_refinement(key, slot, source["refine"]), 202)
                    if (isinstance(source.get("batch"), str) and similar_batches.KEY.fullmatch(source["batch"])
                            and type(source.get("slot")) is int):
                        raw = batches.image(source["batch"], source["slot"], "original")
                    elif all(isinstance(source.get(field), str) and similar_batches.KEY.fullmatch(source[field])
                             for field in ("conversation", "photo")):
                        raw, _, report = self.server.chats.reference_image(source["conversation"], source["photo"])
                    else:
                        raise store.Problem("参考图链接无效，请重新选择。", 422)
                else:
                    raw = self.uploaded_reference(visual_reference.IMAGE_TYPES)
                return self.json(batches.upload(key, slot, raw, report), 202)
        raise store.Problem("这里没有这个操作。", 404)

    def recommend(self, body):
        requirements = store.clean(body.get("requirements", ""), 600)
        options = boards.selection_options(body.get("options", {}))
        previous = boards.pick_ids(body.get("previous", {}))
        session = body.get("conversation")
        chats = self.server.chats
        intent = body.get("intent", "")
        if intent == "lookup" or (intent != "pair" and assistant_queries.requested(requirements)):
            if not requirements:
                raise store.Problem("请输入要查询的款式、货号或产品编号。", 422)
            recent = chats.last_choices(session) if session else []
            with store.db(self.server.database) as connection:
                result = assistant_queries.answer(connection, requirements, previous or (options["locked"] | options["added"]),
                                                  recent, recommendations.recognized_roles, options)
            if session:
                chats.record_lookup(session, requirements, result)
            return result
        with store.db(self.server.database) as connection:
            policy = assistant_policy.read(connection)
        consultant = body.get("consultant")
        focus = photo_consultant.read_focus(body.get("focus"))
        if focus and (consultant is None or "conversation" not in body):
            raise store.Problem("请在本轮搭配的参考图中圈选餐具。", 422)
        photo_consultant.read_options(consultant, "")
        if "conversation" not in body:
            visual = visual_reference.combine(body.get("visual_references", body.get("visual_reference")))
            return recommendations.recommend(self.server.database, requirements, self.server.appearances, options, previous, visual,
                                             raw_consultant=consultant, policy=policy)
        turn, history, sources, legacy = chats.begin_turn(session, requirements, body.get("references", []),
                                                        body.get("visual_references", []), options, previous, focus, consultant, policy,
                                                        request_id=body.get("requestId"))

        def complete():
            try:
                result = self.match_conversation(session, requirements, options, previous, body, consultant,
                                                 focus, policy, turn, history, sources, legacy)
                chats.finish_turn(session, turn, result=result)
                if job := result.get("sourcing"):
                    self.server.sourcing.subscribe(job.get("id"), lambda update: chats.update_sourcing(session, turn, update))
                return result
            except store.Problem as error:
                chats.finish_turn(session, turn, error=str(error))
                raise
            except Exception:
                chats.finish_turn(session, turn, error="这轮搭配没有完成，请稍后重试。")
                raise

        if body.get("deferred") is True:
            def background():
                try:
                    complete()
                except Exception:
                    logging.exception("Tableware pairing failed")
            worker = Thread(target=background, name="tableware-pairing-"+turn[:8], daemon=True)
            try:
                worker.start()
            except RuntimeError:
                chats.finish_turn(session, turn, error="暂时无法启动搭配任务，请稍后重试。")
                raise
            return {"kind":"matching", "turnId":turn}
        return complete()

    def match_conversation(self, session, requirements, options, previous, body, consultant,
                           focus, policy, turn, history, sources, legacy):
        chats = self.server.chats
        visual, queries = chats.references(session, sources, legacy, focus)
        result = recommendations.recommend(self.server.database, requirements, self.server.appearances,
                                           options, previous, visual, history=history,
                                           gallery=self.server.gallery, image_queries=queries,
                                           pdf_image=reference_documents.pdf_visual_page, raw_consultant=consultant, policy=policy)

        def reference_crop(target):
            from io import BytesIO
            from PIL import Image
            requested = body.get("references", [])
            number = target.get("reference", 0)
            if not isinstance(number, int) or not 1 <= number <= len(requested):
                return b""
            try:
                raw = chats.source_page(session, requested[number-1], target.get("page",0))
                with Image.open(BytesIO(raw)) as opened:
                    image = product_visual_search.rgb_image(opened)
                image.thumbnail((1440,1440))
                return utp_sourcing.crop_file(product_visual_search.crop(image,target.get("box")))
            except (OSError, ValueError, TypeError, store.Problem):
                return b""
        result = utp_sourcing.plan_sourcing(result, self.server.sourcing, reference_crop)
        result["turnId"] = turn
        for choice in result["choices"]:
            choice["contextTurn"] = turn
            choice["contextChat"] = session
        return result

    def selection_explanation(self, connection, picks, body):
        """Use the original analysis for exact selections, and review edited combinations from the same brief."""
        session, turn_id = body.get("conversation"), body.get("turnId")
        context = None
        if scheme_id := body.get("schemeId"):
            if isinstance(scheme_id, str) and re.fullmatch(r"[a-z0-9-]{1,55}", scheme_id):
                try:
                    scheme = boards.scheme(connection, scheme_id)
                    if {item["role"]: item["id"] for item in scheme["items"]} == picks and scheme.get("itemReasons"):
                        return {field: scheme[field] for field in ("picks", "rationale", "pairingSummary", "pairingNotes", "itemReasons", "menuCoverage", "contextChat", "contextTurn") if field in scheme}
                except store.Problem:
                    pass
        if session:
            try:
                context = self.server.chats.selection_context(session, turn_id=turn_id or None,
                                                               picks=None if turn_id else picks, archived=True)
            except store.Problem:
                pass
        if context:
            turn = context["turn"]
            if (turn.get("decision") or {}).get("version", 0) >= 2:
                saved = next((choice for choice in turn["choices"] if choice["picks"] == picks), None)
                if saved:
                    return {**saved, "contextChat": session, "contextTurn": turn["id"]}
            requirements = recommendations.dialogue_brief(context["history"], turn["request"])
            visual = context["visual"]
            options = turn.get("options", {})
        else:
            requirements, visual, options = store.clean(body.get("requirements", ""), 600), None, {}
        if isinstance(body.get("options"), dict):
            options = boards.selection_options(body["options"])
        review = recommendations.review_combination(connection, picks, self.server.appearances, requirements, visual, options)
        if context:
            review.update(contextChat=session, contextTurn=context["turn"]["id"])
        return review

    def dispatch(self, method):
        try:
            self.check_origin(method)
            if not self.check_access():
                return
            if len(self.path) > 4000:
                raise store.Problem("查询条件太长。", 414)
            address = urlsplit(self.path)
            if address.path.startswith("/api/"):
                query = {key: items[-1] for key, items in parse_qs(address.query, max_num_fields=24).items()}
                if method == "POST" and address.path == "/api/workbench/render":
                    body = self.body()
                    with store.db(self.server.database) as connection:
                        profile, items = image_jobs.prepare(connection, body)
                    if body.get("lookup") is True:
                        self.json(self.server.images.lookup(profile, items))
                    else:
                        self.json(self.server.images.start(profile, items, refresh=body.get("refresh") is True), 202)
                elif method in ("GET", "HEAD") and (match := REFERENCE_IMAGE.fullmatch(address.path)):
                    raw, media_type = self.server.chats.image(*match.groups())
                    size = {"thumb":240, "view":1440}.get(query.get("preview"))
                    if size:
                        self.send(200, reference_documents.browser_preview(raw,size), "image/webp",
                                  cache="private, max-age=120")
                    else:
                        self.send(200, raw, media_type)
                elif method == "POST" and address.path == "/api/workbench/recommend":
                    recommendation = self.recommend(self.body(max_bytes=32000))
                    recommendation.pop("analysisContext", None)
                    self.json(utp_sourcing.plan_sourcing(recommendation, self.server.sourcing)
                              if "choices" in recommendation and not recommendation.get("sourcing") else recommendation,
                              202 if recommendation.get("kind") == "matching" else 200)
                elif method == "POST" and address.path == "/api/workbench/reference-image":
                    self.json(visual_reference.analyze(self.uploaded_reference(visual_reference.IMAGE_TYPES)))
                elif match := SIMILAR_BATCH.fullmatch(address.path):
                    self.similar_batch_api(method, query, *match.groups())
                elif method == "POST" and address.path == "/api/workbench/similar":
                    report = None
                    if query.get("conversation") or query.get("photo"):
                        if not all(re.fullmatch(r"[0-9a-f]{32}", query.get(field, "")) for field in ("conversation", "photo")):
                            raise store.Problem("参考图链接无效，请从搭配方案重新打开。", 422)
                        self.body()
                        raw, _, report = self.server.chats.reference_image(query["conversation"], query["photo"])
                    else:
                        raw = self.uploaded_reference(visual_reference.IMAGE_TYPES)
                    self.json(similar_search.search(self.server.database, self.server.gallery, WEB, query,
                                                    raw, report, sourcing=self.server.sourcing))
                elif method == "GET" and (match := SOURCING.fullmatch(address.path)):
                    status = self.server.sourcing.status(match[1])
                    if status is None:
                        raise store.Problem("本次外部搜品已过期，请重新查询。", 404)
                    self.json(status)
                elif method == "POST" and address.path == "/api/workbench/chat":
                    self.body()
                    self.json(self.server.chats.create(), 201)
                elif chat := CHAT.fullmatch(address.path):
                    self.chat_api(method, *chat.groups(), query=query)
                elif method == "POST" and address.path == "/api/workbench/explain":
                    body = self.body(max_bytes=32000)
                    with store.db(self.server.database) as connection:
                        picks, _ = boards.checked_picks(connection, body.get("picks"))
                        self.json(self.selection_explanation(connection, picks, body))
                elif method == "POST" and address.path == "/api/workbench/export":
                    body = self.body()
                    with store.db(self.server.database) as connection:
                        picks, items = boards.checked_picks(connection, body.get("picks"))
                        profile = image_jobs.request_profile(connection, body) if body.get("profile") else None
                        explanation = self.selection_explanation(connection, picks, body)
                    cover = self.server.images.read_render(profile, items) if profile else None
                    reason = explanation["rationale"]
                    filename = "餐具搭配汇总.xlsx"
                    attachment = "attachment; filename=\"tableware-selection.xlsx\"; filename*=UTF-8''" + quote(filename, safe="")
                    self.send(200, selection_export.workbook(items, cover, reason, explanation.get("itemReasons")), MIME[".xlsx"],
                              extra={"Content-Disposition": attachment})
                elif method == "GET":
                    with store.db(self.server.database) as connection:
                        self.json(self.read_api(connection, address.path, query))
                else:
                    body = self.body()
                    with store.db(self.server.database, write=True) as connection:
                        result = self.write_api(connection, method, address.path, body)
                    self.json(result, 201 if method == "POST" else 200)
            elif method == "GET":
                self.static(address.path, address.query)
            else:
                raise store.Problem("这里没有这个操作。", 404)
        except store.Problem as error:
            self.json({"error": str(error)}, error.status)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except ValueError:
            self.json({"error": "查询条件无法解析。"}, 400)
        except Exception as error:
            print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
            self.json({"error": "工作台暂时无法处理，请稍后重试。"}, 500)

    def static(self, path, query=""):
        cache = "no-cache"
        extra = None
        if path == "/restaurant-references.xlsx":
            return self.send(200, restaurant_references.spreadsheet(), MIME[".xlsx"],
                             extra={"Content-Disposition": 'attachment; filename="restaurant-tableware-references.xlsx"'})
        elif path in FILES:
            name = FILES[path]
            if name in self.server.frontend:
                data = self.server.frontend[name]
                version = self.server.asset_version
                suffix = Path(name).suffix
                cache = "private, no-cache"
                if suffix in (".css", ".js") and query == f"v={version}":
                    cache = "private, max-age=31536000, immutable"
                tag = f'W/"{version}-{name}"'
                candidate = [value.strip() for value in self.headers.get("If-None-Match", "").split(",")]
                unchanged = tag in candidate or "*" in candidate
                self.send(304 if unchanged else 200, b"" if unchanged else data, MIME[suffix], cache, {"ETag": tag})
                return
            target = WEB / name
            if path.startswith("/theme/"):
                cache = "private, max-age=31536000, immutable"
        elif (rendered := RENDER.fullmatch(path)):
            folder = self.server.images.destination if rendered[1] == "renders" else WEB / "samples"
            target = folder / rendered[2]
        elif (match := MEDIA.fullmatch(path)):
            target = WEB / "media" / match[2]
            if match[1] == "photo" and match[2].startswith("item-"):
                target = image_jobs.display_photo(match[2])
            else:
                cache = "public, max-age=31536000, immutable"
        else:
            raise store.Problem("没有找到此页面。", 404)
        if not target.is_file():
            raise store.Problem("没有找到该资源。", 404)
        self.send(200, target.read_bytes(), MIME[target.suffix.lower()], cache, extra)

    def read_api(self, connection, path, query):
        if path == "/api/workbench/similar":
            return similar_search.settings(connection, self.server.gallery)
        if path == "/api/workbench/config":
            picture = {"maxCount": visual_reference.MAX_COUNT, "maxBytes": visual_reference.MAX_BYTES,
                       "types": sorted(visual_reference.IMAGE_TYPES)} if visual_reference.available() else None
            types = sorted(reference_documents.TYPES if reference_documents.pdf_available() else visual_reference.IMAGE_TYPES)
            attachments = {"maxCount": visual_reference.MAX_COUNT, "maxBytes": visual_reference.MAX_BYTES, "types": types,
                           "parallel": styling_chats.WORKERS, "pdfPages": reference_documents.MAX_PDF_PAGES,
                           "ocr": reference_documents.ocr_available()} if visual_reference.available() or reference_documents.ocr_available() else None
            return dict(boards.index(connection), images=self.server.image_summary, engine=self.server.images.engine,
                        renderLookup=True, renderSlots=self.server.images.slots, visualReference=picture,
                        referenceFiles=attachments, stylingChat=True, selectionExport=True,
                        visualMatch=self.server.gallery.ready, photoConsultant=True, assistantRules=True,
                        assistantScope=assistant_policy.read(connection))
        if path == "/api/workbench/assistant-rules":
            return {"scope": assistant_policy.read(connection), "limits": assistant_policy.RULES,
                    "prompts": {"搭配意图": recommendations.INTENT_PROMPT, "参考图识别": visual_reference.POSITION_PROMPT},
                    "skills": assistant_policy.methods(), "warehouses": store.warehouses(connection, True),
                    "categories": [item for item in store.config(connection, True)["categories"] if item["id"] != "review"]}
        if path == "/api/workbench/replacements":
            return boards.search(connection, query, assistant_policy.read(connection))
        if match := re.fullmatch(r"/api/workbench/scheme/([a-z0-9-]{1,55})", path):
            scheme = boards.scheme(connection, match[1])
            if not scheme.get("itemReasons"):
                picks = {item["role"]:item["id"] for item in scheme["items"]}
                try:
                    explanation = recommendations.review_combination(connection, picks, self.server.appearances,
                                                                       scheme.get("requirements", ""), options=scheme["options"])
                    boards.apply_explanation(scheme, explanation)
                except store.Problem:
                    scheme["rationale"] = "原方案含有需要重新确认的仓库款式。可先查看已存规格，再重新筛选。"
            profile = dict(store.require_row(connection, "styling_profiles", scheme["profile"]), requirements=scheme["requirements"])
            key = image_jobs.digest(profile, scheme["items"])
            try:
                rendered = self.server.images.lookup(profile, scheme["items"])
            except store.Problem:
                rendered = {}
            if rendered.get("status") == "ready":
                scheme["art"] = {"image": rendered["image"], "source": "ai"}
            elif rendered.get("status") != "needs_review" and key in self.server.samples:
                scheme["art"] = {"image": f"/samples/{self.server.samples[key]}", "source": "sample"}
            return scheme
        if match := re.fullmatch(r"/api/workbench/render/([0-9a-f]{32})", path):
            return self.server.images.status(match[1])
        if path == "/api/admin/config":
            return dict(store.config(connection, True), reviewLabels=catalog_review.LABELS)
        if path == "/api/admin/catalog":
            return store.catalog(connection, query, True)
        if path == "/api/admin/summary":
            return store.summary(connection, query.get("warehouse", ""))
        if match := re.fullmatch(r"/api/admin/item/(p\d{5})", path):
            return store.product(connection, match[1], True)
        raise store.Problem("这个入口不存在。", 404)

    def write_api(self, connection, method, path, body):
        if method == "POST" and path == "/api/workbench/scheme":
            picks, _ = boards.checked_picks(connection, body.get("picks"))
            explanation = self.selection_explanation(connection, picks, body)
            return boards.save_scheme(connection, body, explanation=explanation)
        if method == "POST" and path == "/api/workbench/profile":
            return boards.save_profile(connection, body)
        if method == "PATCH":
            if path == "/api/workbench/assistant-rules":
                return assistant_policy.update(connection, body)
            if match := re.fullmatch(r"/api/workbench/profile/([a-z0-9-]{1,55})", path):
                return boards.save_profile(connection, body, match[1])
            if match := re.fullmatch(r"/api/admin/item/(p\d{5})", path):
                return store.update_product(connection, match[1], body)
            if match := re.fullmatch(r"/api/admin/variant/(p\d{5}-\d{2})", path):
                return store.update_variant(connection, match[1], body)
        raise store.Problem("这个入口不存在。", 404)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8870)
    parser.add_argument("--database", type=Path, default=store.ROOT / "data/catalog.sqlite3")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Use a port between 1024 and 65535.")
    store.initialize(args.database)
    boards.initialize(args.database)
    with Workbench(args.port, args.database) as site:
        print(f"{store.utc_now()} Internal workbench: http://127.0.0.1:{args.port}/ (PID {os.getpid()})", flush=True)
        try:
            site.serve_forever()
        except KeyboardInterrupt:
            print(f"{store.utc_now()} Workbench interrupted (PID {os.getpid()})", flush=True)
        finally:
            print(f"{store.utc_now()} Workbench listener closed (PID {os.getpid()})", flush=True)


if __name__ == "__main__":
    main()
