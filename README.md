# Image-based Product Search · Warehouse Self-Pairing

[中文快速开始](#chinese) · [English quick start](#english) · [演示截图 / Screenshots](#screenshots) · [MIT](LICENSE)

**客户发来一张餐盘照片，仓库里有没有同款？找到主盘后，哪只碗、哪只杯子能配成一套？**

多乐羊餐具工作台把这两件事放在一起。用参考图检索自己的商品目录，再根据餐厅需求、菜单和规格挑选配套器皿，最后导出带图片和选款理由的 Excel。

**Find a plate from a photo, then build a complete place setting from your own catalog.** Compare similar products, choose a set for the menu, lock the pieces your customer likes, and export an illustrated Excel workbook.

Python · SQLite · 原生 Web 界面 / Vanilla JavaScript · 本地演示无需密钥 / No API key required for the demo

<a name="screenshots"></a>

## 以图搜款 · Image-based Product Search

**先看实物，再核对规格。** 打开「同款查询」，拖入、粘贴或选择最多 6 张图片，支持 JPG、PNG 和 WebP，每张不超过 10 MB。按仓库、材质和餐具品类缩小范围，点击任意缩略图切换到该照片的结果。

**Start with the photo, then check the specs.** Upload up to six JPG, PNG or WebP images in **同款查询** (10 MB per image). Filter by warehouse, material or category, and select a thumbnail to view the matches for that photo.

下面的例子把搜索范围限定为餐盘。蓝色圆形主餐盘 **DEMO-B-01** 排在第一位，规格为 **28 × 28 × 2.4 cm**。另外两款是相似候选。原图相同也需要核对货号和尺寸才能确认具体规格。

The plate search ranks **DEMO-B-01** first because its catalog image matches the query. The two rectangular pieces are alternatives. A shared photo alone cannot confirm a specific size or SKU.

<p align="center">
  <a href="docs/screenshots/image-search.png"><img src="docs/screenshots/image-search.png" width="660" alt="三张演示图片批量查询，蓝色主餐盘同图排在首位，下方展示两件近似款 / Three-photo search with the blue plate ranked first and two alternatives"></a>
</p>

### 单件重搜 · Refine one item

盘子颜色对了，纹路却不对？点「单件重搜」，补充颜色、器型或纹路，其他餐具的结果会保留。遇到摆台照，可以手动框选想找的那件餐具。

If the shape matches but the pattern is off, select **单件重搜**. Refine just that item by color, shape or pattern while keeping the other results. For a busy table photo, draw a box around the piece you want.

![单件重搜选择蓝色、圆形和斑点纹 / Refining one item by blue color, round shape and speckled pattern](docs/screenshots/refine-one-item.png)

## 仓库自动搭配 · Warehouse Self-Pairing

在「搭配方案」中选择「按需求配三套」，输入下方示例。工作台会从目录里挑选主件和配套器皿，逐件列出尺寸、选款理由以及它和整套方案的关系。

In **搭配方案**, choose **按需求配三套** to compare three sets. The example below returns green, gray and blue options. Each card shows the dimensions, what the piece is for and why it fits the rest of the set.

> 现代中餐厅，仅配主餐盘、小碗、蘸料碟和茶杯。
>
> For a modern Chinese restaurant, select only a dinner plate, a small bowl, a dipping dish and a teacup.

![同一需求生成绿、灰、蓝三套方案，每套包含四件餐具和选款理由 / Three four-piece sets with item-level recommendations and pairing explanations](docs/screenshots/compare-sets.png)

### 锁定客户选款，再调整配套 · Keep the customer's picks

客户认可了蓝色主餐盘，就在该件上点「锁定」。重新筛选时保留已选规格，其他餐具可以更换、添加或移除。仓库里没有合适的款式时，方案会标出待补采项。

Once the customer approves the blue plate, lock that exact variant. Rerun the selection for the remaining pieces, or swap, add and remove them individually. Gaps stay visible when the catalog has no suitable match.

选定后可导出客户版 Excel，包含产品图、品名、规格、单套用量和搭配理由。已有展开图时，工作台会把它放在表格顶部。

Export the selected set to Excel with catalog pictures, product names, dimensions, quantities per set and selection notes. If a layout image is available, it appears above the item list.

![蓝色方案的主盘已锁定，另外三件可更换，可直接导出 Excel / A locked blue main plate with editable companion pieces and Excel export](docs/screenshots/lock-and-export.png)

*以上截图来自本地开源版的中文界面，使用虚构的示例仓库和合成商品示意图。截图中的 1688 采购与 AI 生图入口需要单独配置。*

*These screenshots show the Chinese UI running locally with fictional warehouses and synthetic illustrations. The 1688 and AI rendering controls shown here require separate configuration.*

<a name="chinese"></a>

## 中文使用指南

### 快速开始

推荐 Python 3.11 或 3.12。无需前端构建工具和独立数据库服务。以下命令适用于 macOS 和 Linux。

```bash
git clone https://github.com/runzhi06613/Image-based-Product-Search-Warehouse-Self-Pairing.git
cd Image-based-Product-Search-Warehouse-Self-Pairing
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python tools/create_demo_catalog.py
python server.py
```

Windows PowerShell 可用 `py -3.12 -m venv .venv` 创建虚拟环境，用 `.venv\Scripts\Activate.ps1` 激活，然后从安装依赖那一行继续。

打开 [搭配方案](http://127.0.0.1:8870/)、[同款查询](http://127.0.0.1:8870/similar) 或 [仓库产品](http://127.0.0.1:8870/warehouse)。若端口被占用，可用 `python server.py --port 8871` 指定其他端口。

**试跑演示**时，脚本会在新目录生成 39 款虚构餐具与本地图像索引。运行一次即可。

1. 在「仓库产品」搜索 `DEMO-B-01`，保存蓝色主餐盘示意图。进入「同款查询」上传图片，品类选「餐盘」，点击「查找同款」。
2. 在「搭配方案」选择「按需求配三套」，粘贴上面的中文示例，点击「开始配套」。
3. 选用蓝色方案，锁定主餐盘，重新筛选或导出 Excel。商品规格可以在仓库页逐件核对。

### 用自己的仓库数据

在一份全新的副本中准备自有目录。首次启动时，程序会将种子目录导入空数据库。演示脚本检测到已有目录或数据库会停止。可参考 [演示生成脚本](tools/create_demo_catalog.py) 和 [数据库导入逻辑](database.py) 了解字段。

| 文件 | 用途 |
| --- | --- |
| `data/catalog.json.gz` | Gzip 压缩的 JSON。顶层 `products` 数组，每个产品的规格保存在 `variants` 列表中 |
| `web/media/item-<24位十六进制标识>.<jpg/png/webp>` | 商品图，文件名与 `photo` 字段一致 |
| `data/image-index.json` | 可选的图像颜色信息，以照片文件名为键，放在 `images` 对象内 |
| `data/catalog.sqlite3` | 服务启动时创建的本地数据库 |
| `data/restaurant-references.json` | 可选的业态案例，格式见[示例](examples/restaurant-references.json) |
| `data/styling-experts/` | 可选搭配方法，格式见[通用规则示例](examples/styling-experts) |

产品 ID 形如 `p00001`，规格 ID 形如 `p00001-01`。保持 ID 唯一，仅对核实过的规格设置确认字段。新增商品或更换照片后，运行 `python tools/build_visual_index.py` 重建索引并重新启动本地服务。

### 选款规则与可选能力

- **本地搜款**使用轮廓、空间颜色分布和边缘纹理。查询时可限定品类、材质和仓库。同图匹配与外观近似会分别标注。
- **自动搭配**可选择单一系列或跨系列，结合菜单用途、器型、色调、花纹和尺寸。明确尺寸优先匹配，采用近似尺寸时应核对实际规格。预算、锁定款和指定货号可进一步限定候选。
- **参考资料**支持菜单 PDF 文本提取。扫描件 OCR、照片语义理解、自动定位多个物件需要相应运行库或模型。可以为不同场景配置通用的餐厅参考和选款规则。
- **外部补采**需要自行安装并授权商品查询客户端。开启后可在同款查询中同时查看 1688 候选。配套缺项另行查询，采购前请核对商品图、具体规格和供货状态。

### 模型、配置与数据保护

基础演示可离线运行。可选模型的安装和服务配置见下方[视觉与服务配置](#configuration)。[.env.example](.env.example) 提供空白配置项目。请自行选择有权使用的服务，确认允许向相应服务发送需求、图片或菜单，再开启对应功能。

默认服务只监听本机回环地址。使用自有 HTTPS 反向代理时，须同时配置访问保护。SQLite 数据、上传原件、查询记录和对话归档保存在本地。建议将真实目录和运行数据留在自己的私有环境中，提交前检查 Git 暂存文件。

<a name="english"></a>

## English guide

### Quick start

Use Python 3.11 or 3.12. The workbench runs with SQLite and a browser. No separate database server, frontend build or API key is needed for the demo.

```bash
git clone https://github.com/runzhi06613/Image-based-Product-Search-Warehouse-Self-Pairing.git
cd Image-based-Product-Search-Warehouse-Self-Pairing
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python tools/create_demo_catalog.py
python server.py
```

On Windows PowerShell, use `py -3.12 -m venv .venv` and `.venv\Scripts\Activate.ps1`, then continue with the dependency installation. For another port, use `python server.py --port 8871`.

The demo script creates **39 fictional products**, original illustrations and a local search index. Run it once in a fresh checkout. The UI is in Simplified Chinese. Follow these steps to reproduce the [screenshots](#screenshots).

1. Open [Warehouse products (仓库产品)](http://127.0.0.1:8870/warehouse), search for `DEMO-B-01`, and save its blue plate illustration. In [Image search (同款查询)](http://127.0.0.1:8870/similar), upload it, select **餐盘** (plates) and click **查找同款** (search).
2. Open [Pairing (搭配方案)](http://127.0.0.1:8870/), select **按需求配三套** (three alternatives) and paste the Chinese sample below. Click **开始配套**. The offline rules use Chinese dish and product terms.
3. Choose the blue set, click **锁定** (lock) on the main plate, and use **重新筛选** (rerun) or **导出餐具 Excel** (export).

```text
现代中餐厅，仅配主餐盘、小碗、蘸料碟和茶杯。
```

### Bring your own catalog

Use a separate checkout with an empty database for your own data. The [demo generator](tools/create_demo_catalog.py) shows the input fields and refuses to replace an existing catalog. The [database loader](database.py) reads the base catalog when the product table is empty.

| Path | Purpose |
| --- | --- |
| `data/catalog.json.gz` | Gzipped JSON with a top-level `products` array and a `variants` list per product |
| `web/media/item-<24 hex characters>.<jpg/png/webp>` | Product image matching the record's `photo` filename |
| `data/image-index.json` | Optional color metadata keyed by filename within the `images` object |
| `data/catalog.sqlite3` | Local SQLite database created at startup |
| `data/restaurant-references.json` | Optional restaurant examples following the [sample format](examples/restaurant-references.json) |
| `data/styling-experts/` | Optional pairing guides following the [included examples](examples/styling-experts) |

Keep product IDs such as `p00001` and variant IDs such as `p00001-01` unique. Only mark confirmed specifications as verified. After adding products or changing photos, run `python tools/build_visual_index.py` and restart the local service.

### Matching and optional capabilities

- **Local search** compares silhouettes, spatial color distribution and edge texture. Filter by warehouse, material or category. The UI distinguishes an identical image from a visually similar candidate.
- **Set building** can stay within a series or mix series. It considers the intended dish, vessel type, color, pattern and size. Check actual dimensions when a close size is proposed. A budget, locked variants or an SKU shortlist can narrow the search.
- **Reference files** can include menus with embedded PDF text. OCR, semantic photo analysis and automatic multi-object localization depend on additional libraries or models.
- **External sourcing** requires a separately installed and authorized client. Once enabled, image searches can include 1688 candidates alongside warehouse results. Set recommendations can request sourcing for gaps. Verify the specific listing, size and availability before ordering.

By default the server listens on loopback only. Use access controls when deploying behind your own HTTPS reverse proxy. Catalog data, original uploads, history and chat archives are stored locally. Keep private assets and runtime files out of your commits. Enable external services only when you have permission to send them the relevant text, images or menus.

<a name="configuration"></a>

## 视觉与服务配置 · Optional models and services

基础版可直接运行。需要 ONNX 或 OCR 时，再安装视觉依赖。

The basic edition works out of the box. Install the additional packages for ONNX inference or OCR.

```bash
python -m pip install -r requirements-vision.txt
```

| 功能 / Feature | 配置 / Setup |
| --- | --- |
| 精细检索 · Visual embeddings | 将自备的 DINOv2 Small 模型放入 `data/dinov2-small.onnx`，重建索引。Place a compatible model there and rerun `python tools/build_visual_index.py`. |
| 多件定位 · Multi-object detection | 按[定位模块](tableware_detection.py)准备兼容的 Grounding DINO 或 YOLOX 模型及所需提示词。Supply compatible local weights and any required prompts. |
| 菜单 · Menu reading | PDF 文字使用 pypdfium2，扫描页 OCR 使用 RapidOCR。Embedded text uses pypdfium2. Scanned pages require RapidOCR. |
| 本机视觉模型 · Local vision | 通过 `CATALOG_VISION_PORT` 和 `CATALOG_VISION_MODEL` 连接本机 Ollama。Point these variables at your own local vision model. |

DINOv2 输入为 `pixel_values`，形状为 `N × 3 × 224 × 224`。第一输出为 `N × tokens × 384`。更换模型后需重建索引，程序会核对模型文件的 SHA-256。

The DINOv2 adapter expects the input and first output shapes above. Rebuild the index after replacing the model, as the workbench checks its SHA-256 fingerprint.

### 外部服务 · External services

复制 [`.env.example`](.env.example) 为 `.env`，仅填写要启用的配置组。每个模型服务都需要完整的端点地址、用户自己的密钥和模型名。

Copy [`.env.example`](.env.example) to `.env` and fill in only the groups you need. Each model service requires its own full endpoint URL, key and model name.

| 环境变量 / Environment variables | 用途 / Purpose |
| --- | --- |
| `CATALOG_MATCH_API_URL`, `CATALOG_MATCH_API_KEY`, `CATALOG_MATCH_MODEL` | 需求解析 · Chat Completions-compatible JSON |
| `CATALOG_VISION_API_URL`, `CATALOG_VISION_API_KEY`, `CATALOG_VISION_MODEL` | 参考图识别 · Responses-compatible visual analysis |
| `CATALOG_IMAGE_API_URL`, `CATALOG_IMAGE_API_KEY`, `CATALOG_IMAGE_MODEL` | 展开图 · Multipart image edits |
| `CATALOG_REVIEW_API_URL`, `CATALOG_REVIEW_API_KEY`, `CATALOG_REVIEW_MODEL` | 逐件实拍核验 · Responses-compatible image review |
| `TABLEWARE_UTP_EXECUTABLE`, `TABLEWARE_UTP_HOST` | 已授权的 1688 查询客户端路径及 HTTPS 服务地址 · Authorized sourcing client path and HTTPS host |
| `CATALOG_PUBLIC_URL`, `CATALOG_ACCESS_USER`, `CATALOG_ACCESS_SHA256` | 可选的 HTTPS 反向代理访问保护 · Access protection for an independent HTTPS reverse proxy |

AI 展开图需要同时配置生成和质检服务。使用 Bash 或 Zsh 时，在启动前加载自己的环境文件。Windows 用户可通过系统环境变量配置。

AI layout rendering requires both generation and review services. For Bash or Zsh, load your own configuration before launching. On Windows, use process or system environment variables.

```bash
set -a
source .env
set +a
python server.py
```

## 参考与许可 · References and license

- [DINOv2](https://github.com/facebookresearch/dinov2) · [Visual product retrieval example](https://github.com/kouroshkarimi/visual_product_recognition_using_DINOv2) — 图像表示与候选重排 / Visual representations and candidate ranking.
- [Grounding DINO](https://github.com/IDEA-Research/GroundingDINO) · [YOLOX](https://github.com/Megvii-BaseDetection/YOLOX) — 可选的本地器物定位 / Optional local object detection.
- [Distilly](https://github.com/titanwings/distilly) — 可复用搭配方法的组织参考 / Organizing reusable pairing methods.
- [Gitleaks](https://github.com/gitleaks/gitleaks) — 凭据扫描 / Secret scanning.

原创源码和示例采用 [MIT 许可证](LICENSE)。模型、第三方依赖与商品素材按各自授权使用。开源仓库不含私有图册、客户记录、真实货源列表、部署凭据或模型权重。

Original code and examples are available under the [MIT License](LICENSE). Third-party dependencies, models and catalog assets retain their own licenses. This repository excludes private catalogs, customer records, supplier history, deployment credentials and model weights.
