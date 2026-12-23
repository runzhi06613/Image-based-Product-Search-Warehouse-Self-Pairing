"""Read-only 1688 sourcing through the official UTP shopping client."""

import asyncio
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import product_visual_search as vision
import similar_appearance as appearance
import utp_images
from analysis_workers import AnalysisWorkers


HOST = os.environ.get("TABLEWARE_UTP_HOST", "").strip()
ITEM_ID = re.compile(r"[0-9]{6,18}")
MATERIALS = {"陶瓷": r"陶|(?<![搪仿])瓷|炻", "密胺": r"密胺|仿瓷|美耐皿|三聚氰胺", "铁制品": r"铁|钢"}
ROLES = {"plate": "盘|碟", "share": "盘|碟", "side": "盘|碟|小碗", "sauce": "味碟|蘸|酱|料碟|料碗|小碟",
         "tray": "托盘|毛巾碟|毛巾盘|长[方条]?盘|长方|长盘", "rice": "碗", "soup": "汤[碗盅盆]|面碗", "noodle": "碗",
         "bowl": "碗|盅", "cup": "杯|盏", "water": "杯", "spoon": "勺|匙", "sticks": "筷",
         "rest": "筷[枕架托]|筷子[枕架托]|筷勺架|筷匙架|餐具托|餐具架|勺托", "fork": "叉", "knife": "刀"}
ACCESSORIES = re.compile(r"(?:杯|碗|盘|锅)盖专用|专用(?:杯|碗|盘|锅)盖|仅(?:盖子|手柄)|替换配件")
CUP_BOWL_MISMATCH = re.compile(r"宝宝辅食|保鲜盒|密封保鲜|量杯|蒸盘|蒸屉")
COLOR_NAMES = "红橙黄绿青蓝紫粉棕白黑灰米金银"
TTL = 600
CATALOG_HISTORY = Path(__file__).resolve().parent / "data" / "utp-catalog-history.json"


@dataclass(frozen=True)
class Search:
    role: str = ""
    terms: tuple = ()
    material: str = ""
    image: bytes = b""
    look: appearance.Appearance = appearance.Appearance()
    focused: bool = False
    divided: bool = False
    refinement: tuple = ()
    precision: bool = False

    @property
    def keyword(self):
        separator = " " if self.precision else "，"
        return separator.join(dict.fromkeys(term for term in (*self.terms, self.material) if term))

    @property
    def search_link(self):
        return "https://s.1688.com/selloffer/offer_search.htm?" + urlencode({"keywords": self.keyword}) if self.keyword else ""

    def photo_keywords(self):
        shape = "圆盘" if self.look.shape in appearance.ROUND and self.role in appearance.PLATES else self.look.shape
        if not shape and self.role in {"plate", "share"}:
            shape = "西餐盘"
        color = self.look.color + "色" if self.look.color else ""
        terms = [term for term in self.terms if term not in self.look.labels and term not in {"主餐盘", "餐盘"}]
        main = " ".join(dict.fromkeys(term for term in (color, self.look.pattern, shape, *terms, self.material) if term))
        fallback = ""
        if self.look.pattern == "放射纹":
            fallback = " ".join(filter(None, ("放射纹", "浮雕西餐盘", self.material)))
        elif self.look.color in appearance.DARK and self.look.shape in appearance.ROUND:
            fallback = " ".join(filter(None, ("深灰 芝麻盘", self.material)))
        if self.precision and self.look.pattern == "放射纹":
            strong = " ".join(filter(None,(color,"放射纹","圆形 宽边 西餐盘",self.material)))
            alternative = " ".join(filter(None,("法式复古 浮雕 浅盘 餐盘",self.material)))
            champagne = " ".join(filter(None,("香槟金 太阳纹 圆盘",self.material)))
            return list(dict.fromkeys(term for term in (strong,alternative,champagne,main,fallback) if term))
        if self.precision and self.role == "fork":
            return [" ".join(filter(None, (color, "不锈钢 西餐叉"))), "西餐叉 牛排叉", "酒店商用 餐叉"]
        return list(dict.fromkeys(term for term in (main or self.keyword, fallback) if term))


def plan_sourcing(result, sourcing, reference_crop=None):
    targets = {}
    choices = result.get("choices",[])
    issues = [*result.get("shortages", []),
              *(issue for choice in choices for issue in choice.get("shortages",[])),
              *(item["sourcingIssue"] for choice in choices for item in choice["items"] if item.get("sourcingIssue"))]
    for issue in issues:
        target = issue.get("target")
        if target is None:
            continue
        look = appearance.Appearance(**target.get("look",{}))
        image = reference_crop(target) if reference_crop and target.get("reference") else b""
        query = Search(target["role"], tuple(target["terms"]), target["material"] or "",
                       image=image, look=look, focused=bool(image),
                       precision=bool(target.get("precision")))
        issue["sourcingKey"] = targets.setdefault(query, str(len(targets)))
    if job := sourcing.start({key: query for query, key in targets.items()}, queue=True, fresh=True):
        result["sourcing"] = job
    return result


def crop_file(image):
    if image is None:
        return b""
    thumbnail = image.copy()
    thumbnail.thumbnail((768, 768))
    data = BytesIO()
    thumbnail.convert("RGB").save(data, "JPEG", quality=86)
    return data.getvalue()


def business_result(result):
    if not isinstance(result, dict) or result.get("isError"):
        raise RuntimeError("UTP request failed")
    data = result.get("structuredContent") or {}
    if "body" not in data:
        for content in result.get("content", []):
            for block in re.findall(r"```json\s*(\{.*?)\s*```", content.get("text", ""), re.S):
                candidate = json.loads(block)
                if isinstance(candidate, dict) and ("body" in candidate or "session_id" in candidate):
                    data = {**data, **candidate}
                    break
    status = data.get("status_code", 200)
    if not data or not isinstance(status, int) or status >= 400:
        raise RuntimeError("UTP business rejected the request")
    return data


class Client:
    def __init__(self, executable, gallery=None, previous=()):
        self.executable = executable
        self.gallery = gallery or vision.Gallery()
        self.previous = previous
        self.serial = 0

    def recalled(self, query):
        if not query.precision:
            return []
        eligible = candidates({"body":{"products":list(self.previous)}},query)
        return sorted(eligible,key=lambda product:-catalog_relevance(product,query))[:5]

    async def send(self, method, params, *, notify=False):
        self.serial += 1
        packet = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            packet["id"] = self.serial
        self.process.stdin.write(json.dumps(packet, ensure_ascii=False).encode() + b"\n")
        await self.process.stdin.drain()
        while not notify:
            line = await self.process.stdout.readline()
            if not line:
                raise RuntimeError("UTP client disconnected")
            response = json.loads(line)
            if response.get("id") == self.serial:
                if "error" in response:
                    raise RuntimeError("UTP client rejected the request")
                return response.get("result")

    async def call(self, name, arguments):
        return business_result(await asyncio.wait_for(self.send("tools/call", {"name": name, "arguments": arguments}), 18))

    async def photo_search(self, query, session):
        common = {"session_id": session, "limit": 18 if query.focused else 10}
        proposals, successful = {}, False
        deadline=monotonic()+(81 if query.precision else 56)
        matcher = await asyncio.to_thread(utp_images.Matcher, query, self.gallery)

        async def collect(params, boost):
            nonlocal successful
            try:
                data = await self.call("utp_catalog_search", {**common, **params})
            except (RuntimeError, TimeoutError, ValueError):
                return
            successful = True
            for position, product in enumerate(candidates(data, query)):
                key = str(product["id"])
                prior, _ = proposals.get(key, (0, None))
                proposals[key] = prior + boost / (position + 3), product

        with TemporaryDirectory(prefix="tableware-utp-") as directory:
            file = Path(directory) / "piece.jpg"
            file.write_bytes(query.image)
            await collect({"image_path": str(file)}, 1)
        keywords = query.photo_keywords()
        if keywords and (query.focused or not proposals):
            await collect({"keyword": keywords[0]}, 1.35 if query.focused else .84)
        if query.precision and len(keywords)>1:
            await collect({"keyword": keywords[1]}, 1.1)

        # Prior real marketplace hits are additional retrieval candidates. They
        # must pass a new detail request and the same independent image checks.
        for position, product in enumerate(self.recalled(query)):
            key = str(product["id"])
            prior, current = proposals.get(key, (0, product))
            proposals[key] = prior + .72/(1 + position*.45), current

        results, checked = [], set()

        async def verify(limit):
            nonlocal successful
            eligible = [(key, item) for key, (_, item) in sorted(proposals.items(), key=lambda row: -row[1][0])
                        if key not in checked]
            for key, product in eligible[:limit]:
                if monotonic()>deadline-13:
                    break
                checked.add(key)
                try:
                    data = await self.call("utp_catalog_product", {"session_id": session, "product_id": key})
                    detail = data.get("body", {}).get("product") or {}
                    title = text(detail.get("title"), 160)
                    if (str(detail.get("id")) != key or appearance.text_conflict(title, query.role, query.look, query.divided)
                            or (query.precision and not utp_images.supplier_category(title,query.role))):
                        continue
                    successful = True
                    confirmed = await asyncio.to_thread(matcher.verify, detail)
                except (OSError, RuntimeError, TimeoutError, ValueError, TypeError, AttributeError):
                    continue
                if confirmed:
                    score, matched_photo = confirmed
                    results.append((score, {**listing(product, detail, query), **matched_photo}))

        await verify(8 if query.precision else 7 if query.focused else 3)
        if not results and keywords and monotonic()<deadline-18:
            if not query.focused and proposals:
                await collect({"keyword": keywords[0]}, 1)
            elif len(keywords) > (2 if query.precision else 1):
                await collect({"keyword": keywords[2 if query.precision else 1]}, 1)
            await verify(4 if query.focused else 3)
        if not successful:
            raise RuntimeError("UTP photo query did not complete")
        return [item for _, item in sorted(results, key=lambda row: -row[0])[:3 if query.focused else 2]]

    async def search(self, query):
        # Never give the marketplace client the workbench's provider credentials.
        environment = {key: os.environ[key] for key in ("HOME", "PATH", "USER", "LOGNAME", "LANG", "LC_ALL") if key in os.environ}
        self.process = await asyncio.create_subprocess_exec(
            self.executable, "--no-update-check", "mcp", "serve", stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=environment, limit=8_000_000,
        )
        try:
            await asyncio.wait_for(self.send("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "tableware-workbench", "version": "1"}}), 6)
            await self.send("notifications/initialized", {}, notify=True)
            discovery = await self.call("utp_discover", {"host": HOST})
            session = discovery.get("session_id")
            if not isinstance(session, str) or not session:
                raise RuntimeError("UTP session is unavailable")
            if query.image:
                return await self.photo_search(query, session)
            keywords = query.photo_keywords() if query.precision else [query.keyword]
            products = {}
            successful = False
            for keyword in keywords[:2]:
                try:
                    data = await self.call("utp_catalog_search", {"session_id": session, "limit": 18 if query.precision else 12, "keyword": keyword})
                except (RuntimeError, TimeoutError, ValueError):
                    continue
                successful = True
                for product in candidates(data, query):
                    products.setdefault(str(product["id"]),product)
            recalled = self.recalled(query)
            for product in recalled:
                products.setdefault(str(product["id"]),product)
            results = []
            ranked = sorted(products.values(),key=lambda row:-catalog_relevance(row,query))
            # Give a few prior plausible hits a chance even when fresh text search
            # produces many broadly worded listings.
            if recalled:
                first = {str(row["id"]):row for row in recalled[:3]}
                ranked = list(first.values())+[row for row in ranked if str(row["id"]) not in first]
            for product in ranked[:8 if query.precision else 5]:
                try:
                    detail = await self.call("utp_catalog_product", {"session_id": session, "product_id": str(product["id"])})
                except (RuntimeError, TimeoutError, ValueError):
                    continue
                verified = detail.get("body", {}).get("product") or {}
                if str(verified.get("id")) != str(product["id"]) or not matches_color(verified, query):
                    continue
                successful = True
                if query.precision:
                    checked = await asyncio.to_thread(utp_images.verify_attributes, query, verified)
                    if not checked:
                        continue
                    results.append({**listing(product,verified,query),**checked})
                else:
                    results.append(listing(product, verified, query))
                if len(results) == 3:
                    break
            if not successful:
                raise RuntimeError("UTP keyword query did not complete")
            return results
        finally:
            if self.process.returncode is None:
                try:
                    self.process.kill()
                except ProcessLookupError:
                    pass
            await self.process.wait()


def text(value, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def candidates(data, query):
    pattern = ROLES.get(query.role, "餐具|碗|盘|碟|杯|勺|匙|筷|叉|蒸笼|茶壶")
    material = MATERIALS.get(query.material)
    products = {}
    body = data.get("body")
    if not isinstance(body, dict) or not isinstance(body.get("products"), list):
        return []
    for entry in body["products"]:
        if not isinstance(entry, dict) or not ITEM_ID.fullmatch(key := str(entry.get("id", ""))):
            continue
        title = text(entry.get("title"), 130)
        if not title or not re.search(pattern, title) or (material and not re.search(material, title)):
            continue
        if ACCESSORIES.search(title) or query.role in {"soup", "bowl", "rice", "noodle", "cup", "water"} and CUP_BOWL_MISMATCH.search(title):
            continue
        if query.precision and not utp_images.supplier_category(title,query.role):
            continue
        if (query.image or query.precision) and appearance.text_conflict(title, query.role, query.look, query.divided):
            continue
        products.setdefault(key, entry)
    return sorted(products.values(), key=lambda item: -relevance(item["title"], query))


def relevance(title, query):
    size_and_shape = sum(len(part) for term in query.terms for part in re.findall(r"[\u4e00-\u9fa5]{1,6}|\d+(?:\.\d+)?", term)
                         if part in title and part not in ("商用", "餐具"))
    pattern_bonus = 22 if query.precision and query.look.pattern == "放射纹" and re.search(r"放射|太阳纹|浮雕|刻纹", title) else 0
    return size_and_shape + 8 * len(expected_colors(query).intersection(title)) + pattern_bonus


def catalog_relevance(product, query):
    labels = [text(product.get("title"),160)]
    labels.extend(text(value,100) for value in (product.get("variants") or []) if isinstance(value,str))
    # Prior titles may omit the pattern which is recorded in the variant.
    return relevance(" ".join(labels), query)


def history_record(offer, keyword=""):
    link = offer.get("url","")
    match = re.fullmatch(r"https://detail\.1688\.com/offer/(\d{6,18})\.html",link)
    title = text(offer.get("title"),160)
    if not match or not title:
        return None
    return {"id":match[1],"title":title,"variants":[text(value,100) for value in (offer.get("variants") or []) if isinstance(value,str)][:6],
            "keywords":[keyword] if keyword else []}


class OfferHistory:
    """A bounded index of prior actual 1688 listings; never a source of final matches."""

    def __init__(self, path=None):
        self.path = path
        self.lock = Lock()
        self.records = OrderedDict()
        for source in (CATALOG_HISTORY,path):
            if source is None:
                continue
            try:
                entries = json.loads(source.read_text(encoding="utf-8"))
            except (OSError,ValueError):
                continue
            for entry in entries if isinstance(entries,list) else []:
                if isinstance(entry,dict) and ITEM_ID.fullmatch(str(entry.get("id",""))) and text(entry.get("title"),160):
                    self.records[str(entry["id"])] = entry

    def candidates(self):
        with self.lock:
            return tuple(self.records.values())

    def remember(self, items, query):
        with self.lock:
            for item in items:
                if record := history_record(item,query.keyword):
                    key=record["id"]
                    old=self.records.pop(key,{})
                    record["variants"]=list(dict.fromkeys([*record["variants"],*old.get("variants",[])]))[:6]
                    record["keywords"]=list(dict.fromkeys([*record["keywords"],*old.get("keywords",[])]))[:6]
                    self.records[key]=record
            while len(self.records)>1200:
                self.records.popitem(last=False)
            if self.path and items:
                draft=self.path.with_suffix(".tmp")
                try:
                    draft.write_text(json.dumps(list(self.records.values()),ensure_ascii=False,separators=(",",":")),encoding="utf-8")
                    draft.replace(self.path)
                except OSError:
                    pass


def expected_colors(query):
    return {color for term in query.terms if term.endswith("色") for color in term if color in COLOR_NAMES}


def matches_color(detail, query):
    expected = expected_colors(query)
    if not expected:
        return True
    variants = detail.get("variants") or []
    declared = text(detail.get("title"), 130) + " ".join(text(row.get("title"), 70) for row in variants if isinstance(row, dict))
    listed = set(re.findall(rf"([{COLOR_NAMES}])(?:色|釉|花|边)", declared))
    return not listed or bool(expected.intersection(declared))


def listing(product, detail, query):
    key = str(product["id"])
    variants = [row for row in detail.get("variants") or [] if isinstance(row, dict) and text(row.get("title"), 70)]
    variants.sort(key=lambda row: -relevance(row["title"], query))
    supplier = detail.get("supplier") or product.get("supplier") or {}
    return {"title": text(detail.get("title") or product.get("title"), 110),
            "url": f"https://detail.1688.com/offer/{key}.html", "supplier": text(supplier.get("name"), 68),
            "variants": list(dict.fromkeys(text(row["title"], 70) for row in variants[:2]))}


class Sourcing:
    def __init__(self, executable=None, gallery=None, history_path=None):
        self.executable = executable or os.environ.get("TABLEWARE_UTP_EXECUTABLE", "").strip()
        self.gallery = gallery or vision.Gallery()
        self.history = OfferHistory(history_path)
        self.workers = AnalysisWorkers(2, "utp-sourcing")
        self.lock = Lock()
        self.jobs = OrderedDict()
        self.queries = OrderedDict()

    @property
    def available(self):
        try:
            host = urlsplit(HOST)
            return bool(self.executable and host.scheme == "https" and host.hostname and not host.username and not host.password and os.access(self.executable, os.X_OK))
        except ValueError:
            return False

    def retrieve(self, query):
        async def search():
            return await asyncio.wait_for(Client(self.executable,self.gallery,self.history.candidates()).search(query),
                                          96 if query.precision else 68 if query.focused else 50)

        try:
            items = asyncio.run(search())
        except (OSError, RuntimeError, TimeoutError, ValueError, TypeError, AttributeError):
            return {"status": "unavailable", "items": []}
        if items:
            self.history.remember(items,query)
        return {"status": "ready" if items else "empty", "items": items}

    def work(self, query, future):
        try:
            result = self.retrieve(query)
        except Exception:
            result = {"status": "unavailable", "items": []}
        future.set_result(result)

    def start(self, targets, *, fresh=False, queue=False):
        if not targets:
            return None
        if not self.available:
            return {"id": "", "entries": {key: {"status": "unavailable", "searchUrl": query.search_link,
                                                   "visual": bool(query.image), "allowManual": query.precision}
                                           for key, query in targets.items()}}
        with self.lock:
            now = monotonic()
            self.jobs = OrderedDict((key, job) for key, job in self.jobs.items() if job[0] > now - TTL)
            key = uuid4().hex
            futures = self.submit(targets, now, scope=key, queue=queue, fresh=fresh)
            links = {name: {"searchUrl":query.search_link,"visual":bool(query.image),"allowManual":query.precision}
                     for name, query in targets.items()}
            self.jobs[key] = (now, futures, links)
            if len(self.jobs) > 32:
                self.jobs.popitem(last=False)
            return self.snapshot(key, futures, links)

    def submit(self, targets, now, *, scope, queue, fresh=False):
        self.queries = OrderedDict((key, request) for key, request in self.queries.items()
                                   if request[0] > now - TTL or not request[1].done())
        futures = {}
        for key, query in targets.items():
            old = self.queries.get(query)
            if old and not old[1].done():
                futures[key] = old[1]
            elif old and not fresh and (old[1].result()["status"] != "unavailable" or old[0] > now - 30):
                futures[key] = old[1]
            elif queue or sum(not future.done() for _, future in self.queries.values()) < 20:
                futures[key] = Future()
                self.queries[query] = (now, futures[key])
                self.workers.submit(scope, self.work, query, futures[key], priority=0 if query.focused else 1)
            else:
                futures[key] = None
        while len(self.queries) > 48:
            finished = next((item for item, (_, value) in self.queries.items() if value.done()), None)
            if finished is None:
                break
            del self.queries[finished]
        return futures

    def watch(self, targets, on_result, *, scope, fresh=False):
        """Queue persisted work and report each completion even after its browser closes."""
        if not targets:
            return
        if not self.available:
            for key in targets:
                on_result(key, {"status": "unavailable", "items": []})
            return
        with self.lock:
            futures = self.submit(targets, monotonic(), scope=scope, queue=True, fresh=fresh)
        for key, future in futures.items():
            future.add_done_callback(lambda done, key=key: on_result(key, done.result()))

    @staticmethod
    def snapshot(key, futures, links):
        entries = {}
        for name, future in futures.items():
            entry = {"status": "busy"} if future is None else future.result() if future.done() else {"status": "pending"}
            entries[name] = {**entry, **links[name]}
        return {"id": key, "entries": entries}

    def subscribe(self, key, callback):
        """Persist completed lookup entries without keeping a browser open."""
        if not key:
            return
        with self.lock:
            job=self.jobs.get(key)
            futures=list(job[1].values()) if job else []
        for future in futures:
            if future is not None:
                def finished(_):
                    result=self.status(key)
                    if result is not None:
                        callback(result)
                future.add_done_callback(finished)

    def status(self, key):
        with self.lock:
            job = self.jobs.get(key)
            return self.snapshot(key, job[1], job[2]) if job and job[0] > monotonic() - TTL else None
