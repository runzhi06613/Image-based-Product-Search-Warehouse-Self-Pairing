# Image-based Product Search · Warehouse Self-Pairing

一个可本地运行的餐具目录、餐厅选款和视觉搜品工作台。根据菜单、客户需求和参考照片，从自己的商品目录里查找餐具，比较器型、颜色、纹路与尺寸，安排配套，保留选择依据并导出客户版 Excel。

开源版采用 Python、SQLite 和原生 Web 界面。默认使用本地规则和图像特征，无需 API 密钥。高级模型和外部采购服务可以按需自行配置。

## 功能

- **仓库目录** — 多仓库、多系列、材质、品类、器型、颜色、纹路标签与规格核对。
- **餐具搭配** — 需求解析、餐厅方法、跨系列或单系列选款、尺寸近似匹配、三套备选、锁定和更换、逐件选款理由。缺项单独显示待补采。
- **同款查询** — 单品实拍或框选区域的图像检索、颜色与轮廓重排，最多六张照片的批次、单件重搜和历史记录。安装定位模型后可按图中多个物件查询。
- **交付资料** — 客户版 Excel 含产品图、品名、规格、单套用量、搭配理由及可用的 AI 展开图。
- **可选 AI** — 接入自有需求解析、视觉识别、生图与逐件质检服务。所有外部模型服务必须显式配置。

## 快速开始

推荐 Python 3.11 或 3.12。无需前端构建工具和独立数据库服务。

```bash
git clone https://github.com/runzhi06613/Image-based-Product-Search-Warehouse-Self-Pairing.git
cd Image-based-Product-Search-Warehouse-Self-Pairing
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

python tools/create_demo_catalog.py
python server.py
```

Windows PowerShell 的虚拟环境激活命令为 `.venv\Scripts\Activate.ps1`。

打开 [http://127.0.0.1:8870/](http://127.0.0.1:8870/) 即可使用工作台。仓库页面是 `/warehouse`，同款查询页面是 `/similar`。可以用 `python server.py --port 8871` 指定其他本地端口。

演示脚本生成 **39 款虚构餐具**和原创的合成示意图。演示货号、尺寸、颜色和库存资料均为示例，不对应真实商品。可直接试用下面的需求。

> 现代中餐厅，仅配主餐盘、小碗、蘸料碟，喜欢灰色、蓝色或绿色。

## 导入自己的目录

运行演示脚本后可以查看生成的 `data/catalog.json.gz` 了解完整导入格式。使用自己的目录时，在全新的数据库中导入自有数据。

| 路径 | 用途 |
| --- | --- |
| `data/catalog.json.gz` | 压缩 JSON，顶层 `products` 数组。产品含品名、系列、品类、仓库、材质、图片和 `variants` 规格列表 |
| `web/media/item-<24位十六进制标识>.<jpg/png/webp>` | 商品图，文件名与产品的 `photo` 一致 |
| `data/image-index.json` | 可选的图像颜色元数据，顶层 `images` 对象，按图片文件名索引 |
| `data/catalog.sqlite3` | 服务启动时初始化的本地数据库 |
| `data/restaurant-references.json` | 可选自定义餐桌案例，格式参考 `examples/restaurant-references.json` |
| `data/styling-experts/` | 可选自定义搭配方法，示例目录含原创通用指引 |

商品内部 ID 采用 `p00001` 的格式，规格 ID 采用 `p00001-01` 的格式。核实过的货号、尺寸和容量才应设置相应确认字段。请保持产品 ID 唯一，使用自己有权使用的图册和商品图。修改产品图片或新增目录后执行：

```bash
python tools/build_visual_index.py
```

启动时默认读取 `examples/` 中的通用餐桌规则。本地目录、上传资料、数据库、商品图片、模型和查询记录均由 `.gitignore` 排除。

## 可选视觉能力

无需模型的基础检索使用图像轮廓、空间颜色和边缘纹理特征，适合单品或手动框选的初步查找。

若需要基于 DINOv2 的精细语义检索，请自行取得授权的 DINOv2 Small ONNX 模型，将其放到 `data/dinov2-small.onnx`，再重新构建索引。模型应接收 `pixel_values`（N×3×224×224），第一输出为 N×tokens×384 的 token embeddings。索引记录实际模型文件的 SHA-256；更换模型后须重建。可使用本项目已有的本地定位接口接入兼容的 Grounding DINO / YOLOX 模型与提示词数据，启用图中多个物品的定位。模型文件需要自行准备，详见各自项目的文档和许可。

```bash
pip install -r requirements-vision.txt
python tools/build_visual_index.py
```

PDF 文本解析使用 pypdfium2。扫描件 OCR 需要可用的 RapidOCR 运行库。参考照片的语义分析可使用自行运行的 Ollama 视觉模型，通过 `CATALOG_VISION_PORT` 和 `CATALOG_VISION_MODEL` 指定本地服务。没有配置定位模型时，仍可上传单品照片或手动框选来查款。

## 可选外部服务

`.env.example` 仅列出空白的配置项。用户需要自行获取合法授权和选择模型，按需填入完整端点、模型名和自己的密钥。应用没有预设的远程模型地址。

| 配置组 | 用途 |
| --- | --- |
| `CATALOG_MATCH_API_URL / _KEY / CATALOG_MATCH_MODEL` | Chat Completions 兼容 JSON 接口，用来提取搭配需求 |
| `CATALOG_VISION_API_URL / _KEY / CATALOG_VISION_MODEL` | Responses 兼容的图像结构化识别接口 |
| `CATALOG_IMAGE_API_URL / _KEY / CATALOG_IMAGE_MODEL` | 兼容 multipart image edits 的展开图生成接口 |
| `CATALOG_REVIEW_API_URL / _KEY / CATALOG_REVIEW_MODEL` | Responses 兼容的实拍一致性复核接口 |
| `TABLEWARE_UTP_EXECUTABLE / TABLEWARE_UTP_HOST` | 自行安装并授权的官方商品查询客户端和 HTTPS 服务地址 |

生图和质检两组服务都配置后，才会启用生成展开图。供应商查询客户端必须自行安装并完成授权。工作台内部的仓库检索可独立使用。

使用 Bash 或 Zsh 时，可复制 `.env.example` 为忽略的 `.env`，填写所需值，然后通过 `set -a; source .env; set +a` 加载到当前终端，再启动服务。Windows 用户可使用对应的环境变量设置方式。请勿提交自己的配置文件和运行数据。

## 部署与数据

服务默认只绑定本机回环地址。多用户使用时，可以自行设置 HTTPS 反向代理，并通过 `CATALOG_PUBLIC_URL`、`CATALOG_ACCESS_USER` 和 `CATALOG_ACCESS_SHA256` 配置访问保护。系统使用 SQLite 保存目录和运行状态，按会话分目录保存聊天与参考文件。生产部署与多租户权限需要由使用者自行评估。

本仓库提供通用算法、界面和虚构示例。私有目录数据、实拍图、客户会话、真实采购记录、私有部署配置和账户资料均应由实际使用方在自己的环境中管理。

## 参考项目与许可

- [DINOv2](https://github.com/facebookresearch/dinov2) 和 [视觉商品检索示例](https://github.com/kouroshkarimi/visual_product_recognition_using_DINOv2) — 图像表示与逐步精细匹配的参考。
- [Grounding DINO](https://github.com/IDEA-Research/GroundingDINO)、[YOLOX](https://github.com/Megvii-BaseDetection/YOLOX) — 可选本地目标定位模型。
- [Distilly](https://github.com/titanwings/distilly) — 可复用方法知识组织的参考。
- [Gitleaks](https://github.com/gitleaks/gitleaks) — 发布前的密钥泄漏扫描。

本项目原创源码与示例以 [MIT 许可证](LICENSE) 发布。第三方依赖、模型、厂商图册和图片适用各自的许可证及权利条件。仓库未分发第三方模型权重、真实图册或供应商商品图片。
