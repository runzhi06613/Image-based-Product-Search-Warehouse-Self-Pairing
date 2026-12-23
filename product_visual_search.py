"""Compare reference crops with the actual photos in the warehouse."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
import os
import hashlib


MODEL_NAME = "dinov2-small.onnx"
LOCAL_MODEL = "local-appearance-v1"
INDEX_NAME = "warehouse-visual-v1.npz"
DATA = Path(__file__).resolve().parent / "data"
EDGE = 224
DIMENSIONS = 384
ENCODER_LOCK = Lock()


def photo_path(web, name):
    if not name or Path(name).name != name:
        return None
    modern = Path(name).with_suffix(".webp")
    for directory, filename in (("optimized", modern), ("photos", modern), ("media", name)):
        if (path := web / directory / filename).is_file():
            return path
    return None


def encoder(model, threads=2):
    with ENCODER_LOCK:
        return _load_encoder(model, threads)


@lru_cache(maxsize=2)
def _load_encoder(model, threads):
    import onnxruntime

    settings = onnxruntime.SessionOptions()
    settings.intra_op_num_threads = threads
    settings.inter_op_num_threads = 1
    settings.enable_cpu_mem_arena = False
    return onnxruntime.InferenceSession(str(model), sess_options=settings, providers=["CPUExecutionProvider"])


def rgb_image(image):
    from PIL import Image, ImageOps

    source = ImageOps.exif_transpose(image).convert("RGBA")
    flat = Image.new("RGB", source.size, "white")
    flat.paste(source, mask=source.getchannel("A"))
    return flat


def trim(image):
    """Trim plain catalog margins while keeping object geometry and pattern intact."""
    import numpy as np

    thumb = image.copy()
    thumb.thumbnail((240, 240))
    pixels = np.asarray(thumb).astype("int16")
    if min(pixels.shape[:2]) < 5:
        return image
    border = np.concatenate((pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]))
    if np.median(border.min(axis=1)) < 239:
        return image
    y, x = np.where(pixels.min(axis=2) < 235)
    if len(x) < 8:
        return image
    dx, dy = image.width / thumb.width, image.height / thumb.height
    x0, x1 = int(x.min() * dx), round((x.max() + 1) * dx)
    y0, y1 = int(y.min() * dy), round((y.max() + 1) * dy)
    padding = round(.06 * max(x1 - x0, y1 - y0))
    return image.crop((max(0, x0 - padding), max(0, y0 - padding),
                       min(image.width, x1 + padding), min(image.height, y1 + padding)))


def model_fingerprint(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local_features(photos):
    """Low-cost silhouette, spatial color and edge descriptors for an offline demo."""
    import cv2
    import numpy as np
    from PIL import Image, ImageOps

    descriptors = []
    for photo in photos:
        tile = ImageOps.pad(trim(photo), (128, 128), Image.Resampling.LANCZOS, color="white")
        pixels = np.asarray(tile.convert("RGB"), dtype=np.uint8)
        gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
        mask = (pixels.min(axis=2) < 235).astype(np.float32)
        edges = cv2.Canny(gray, 40, 100).astype(np.float32) / 255
        shape = np.concatenate((cv2.resize(mask,(16,16)).ravel(), cv2.resize(edges,(16,8)).ravel()))
        spatial_color = (255.0 - cv2.resize(pixels,(8,8)).astype(np.float32)) / 255
        texture = cv2.resize(edges,(16,12)).ravel()
        surface = np.concatenate((spatial_color.ravel(), texture))
        heads = np.stack((shape, surface))
        heads /= np.maximum(np.linalg.norm(heads, axis=1, keepdims=True), 1e-8)
        descriptors.append(heads.ravel())
    return np.asarray(descriptors, dtype=np.float32)


def features(session, photos):
    if session is None:
        return local_features(photos)
    import numpy as np
    from PIL import Image, ImageOps

    tiles = [ImageOps.pad(trim(photo), (EDGE, EDGE), Image.Resampling.BICUBIC, color="white") for photo in photos]
    data = np.asarray(tiles, dtype="float32") / 255
    data -= np.array([.485, .456, .406], dtype="float32")
    data /= np.array([.229, .224, .225], dtype="float32")
    values = session.run(None, {"pixel_values": data.transpose(0, 3, 1, 2).copy()})[0]
    # Global appearance and mean patch features capture different aspects of ornament.
    out = np.concatenate((values[:, 0], values[:, 1:].mean(axis=1)), axis=1)
    parts = out.reshape(len(tiles), 2, DIMENSIONS)
    parts /= np.maximum(np.linalg.norm(parts, axis=2, keepdims=True), 1e-8)
    return out


def color_distribution(photo):
    """Measure colors across the item, retaining small contrasting rims and prints."""
    import numpy as np
    from PIL import Image

    preview = trim(photo)
    if preview is photo:
        preview = photo.copy()
    preview.thumbnail((96, 96), Image.Resampling.LANCZOS)
    hsv = np.asarray(preview.convert("HSV"))
    hue, saturation, value = (hsv[:, :, index] for index in range(3))
    paint = (saturation >= 34) & (value >= 48)
    colors = ((hue.astype("int32") + 12) % 256 * 12 // 256)[paint]
    visible_neutrals = (~paint) & (value < 243)
    neutrals = np.digitize(value[visible_neutrals], [95, 153, 203]) + 12
    counts = np.bincount(np.concatenate((colors, neutrals)), minlength=16).astype("float32")
    total = counts.sum()
    density = float(counts[:12].sum() / total) if total else 0
    # Square roots prevent the white body of a plate from drowning out a colored rim.
    if total:
        counts = np.sqrt(counts / total)
    return counts, density


def valid_box(box):
    return (isinstance(box, (tuple, list)) and len(box) == 4
            and all(type(x) is int and 0 <= x <= 1000 for x in box)
            and box[2] - box[0] >= 14 and box[3] - box[1] >= 14
            and max(box[2] - box[0], box[3] - box[1]) >= 38)


def crop(photo, box):
    if not valid_box(box):
        return None
    bounds = tuple(round(value * photo.size[i % 2] / 1000) for i, value in enumerate(box))
    return photo.crop(bounds) if min(bounds[2] - bounds[0], bounds[3] - bounds[1]) >= 12 else None


class Gallery:
    def __init__(self, directory=DATA):
        self.directory = directory
        self._load_lock = Lock()

    @property
    def ready(self):
        return (self.directory / INDEX_NAME).is_file()

    def load(self):
        with self._load_lock:
            return self._load()

    @lru_cache(maxsize=2)
    def _load(self):
        import numpy as np

        with np.load(self.directory / INDEX_NAME, allow_pickle=False) as content:
            model = str(content["model"])
            if model != LOCAL_MODEL:
                path = self.directory / MODEL_NAME
                if not path.is_file() or model != model_fingerprint(path):
                    raise ValueError("The warehouse vectors use a different vision model. Rebuild the index.")
            names = content["photos"].tolist()
            vectors = content["features"].astype("float32")
            colors = content["colors"].astype("float32")
        if (len(names) != len(set(names)) or vectors.shape != (len(names), 2 * DIMENSIONS)
                or colors.shape != (len(names), 16) or not names
                or not np.isfinite(vectors).all() or not np.isfinite(colors).all()):
            raise ValueError("The warehouse visual index is incomplete.")
        return dict(zip(names, range(len(names)))), vectors, colors, None if model == LOCAL_MODEL else encoder(self.directory / MODEL_NAME)

    def search(self, raw, objects, pools=None, limit=14):
        """Return independent ranked photo candidates for detected pieces."""
        if not self.ready or not objects:
            return []
        from PIL import Image

        with Image.open(BytesIO(raw)) as opened:
            if opened.width * opened.height > 48_000_000:
                return []
            photo = rgb_image(opened)
        return self.search_image(photo, objects, pools, limit)

    def search_image(self, photo, objects, pools=None, limit=14):
        if not self.ready or not objects:
            return []
        crops = [(obj, tile) for obj in objects[:16] if (tile := crop(photo, obj.get("box"))) is not None]
        if not crops:
            return []
        _, _, _, session = self.load()
        vectors = features(session, [tile for _, tile in crops])
        hits = []
        for (obj, tile), vector in zip(crops, vectors):
            pool = pools.get(obj["role"], ()) if pools is not None else None
            matches = self.rank(vector, color_distribution(tile), pool, limit)
            if matches:
                hits.append({**obj, "matches": matches})
        return hits

    def describe(self, photo):
        _, _, _, session = self.load()
        return features(session, [photo])[0], color_distribution(photo)

    def rank(self, vector, color, pool=None, limit=14):
        """Use exact dot products and keep the index order for tied scores."""
        import numpy as np

        indices, data, colors, _ = self.load()
        names = list(indices)
        if pool is None:
            available = np.arange(len(data), dtype=np.intp)
        else:
            available = np.array(sorted({indices[name] for name in pool if name in indices}), dtype=np.intp)
        if not available.size:
            return []
        vector = vector.copy()
        vector[:DIMENSIONS] *= .7
        vector[DIMENSIONS:] *= .3
        appearance, chroma = color
        color_weight = .11 + min(.14, 1.5 * chroma)
        if available.size * 2 >= len(data):
            # A broad query can multiply the stored matrix directly, without a copy of most warehouse vectors.
            visual_scores = (data @ vector)[available]
            color_scores = (colors @ appearance)[available]
        else:
            visual_scores = data[available] @ vector
            color_scores = colors[available] @ appearance
        scores = (1 - color_weight) * visual_scores + color_weight * color_scores
        top = np.argsort(-scores, kind="stable")[:limit]
        return [{"photo": names[available[i]], "similarity": round(float(scores[i]), 5)} for i in top]


def build(web, directory, names, batch_size=24, threads=6):
    """Build aligned vectors once from existing warehouse photography."""
    import tempfile
    import numpy as np
    from PIL import Image

    directory.mkdir(parents=True, exist_ok=True)
    model = directory / MODEL_NAME
    model_id = model_fingerprint(model) if model.is_file() else LOCAL_MODEL
    session = encoder(model, threads) if model.is_file() else None
    paths = [(name, path) for name in sorted(set(names)) if (path := photo_path(web, name))]
    rows, vectors, colors = [], [], []
    for start in range(0, len(paths), batch_size):
        batch = []
        for name, path in paths[start:start + batch_size]:
            try:
                with Image.open(path) as source:
                    batch.append(rgb_image(source))
                rows.append(name)
            except OSError:
                continue
        if batch:
            vectors.append(features(session, batch).astype("float16"))
            colors.extend(color_distribution(photo)[0] for photo in batch)
        if start % (batch_size * 25) == 0:
            print(f"Embedded {len(rows)} / {len(paths)} warehouse images", flush=True)
    if not rows:
        raise ValueError("No warehouse photos could be indexed.")
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".npz", delete=False) as tmp:
        temporary = Path(tmp.name)
        np.savez_compressed(tmp, photos=np.asarray(rows), model=model_id, features=np.concatenate(vectors),
                            colors=np.asarray(colors, dtype="float16"))
    os.replace(temporary, directory / INDEX_NAME)
    return len(rows)
