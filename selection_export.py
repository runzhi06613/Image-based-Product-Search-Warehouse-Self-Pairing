"""Export a customer-facing selection with specification, quantity and product photos."""
from collections import Counter
from io import BytesIO

from PIL import Image as PILImage, ImageOps
from openpyxl import Workbook
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Font, PatternFill

import database as store
import image_jobs


def normalized_photo(path, title):
    try:
        with PILImage.open(path) as source:
            photo = ImageOps.exif_transpose(source).convert("RGBA")
            photo.thumbnail((372, 288), PILImage.Resampling.LANCZOS)
            canvas = PILImage.new("RGB", (372, 288), "white")
            position = ((canvas.width - photo.width) // 2, (canvas.height - photo.height) // 2)
            canvas.paste(photo, position, photo.getchannel("A"))
            buffer = BytesIO()
            canvas.save(buffer, "PNG")
            buffer.seek(0)
            return buffer
    except (OSError, PILImage.DecompressionBombError) as error:
        raise store.Problem(f"「{title}」的图片无法读取，请核对仓库图片。", 422) from error


def text_cell(sheet, row, column, value):
    cell = sheet.cell(row, column, str(value or ""))
    # Treat catalog/customer text literally, including text beginning with "=".
    cell.data_type = "s"
    cell.alignment = Alignment(vertical="center", wrap_text=True)
    return cell


def workbook(items, cover=None, reason="", item_reasons=None):
    paths = image_jobs.references(items)
    book = Workbook()
    sheet = book.active
    sheet.title = "餐具搭配汇总"
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells("A1:G1")
    title = text_cell(sheet, 1, 1, "餐具搭配汇总")
    title.font = Font(size=19, bold=True, color="FFFFFF")
    title.fill = PatternFill("solid", fgColor="23433D")
    sheet.row_dimensions[1].height = 34
    for column, width in zip("ABCDEFG", (27, 15, 26, 27, 10, 10, 53)):
        sheet.column_dimensions[column].width = width
    row = 2
    if cover is not None:
        try:
            with PILImage.open(BytesIO(cover), formats=("PNG",)) as image:
                image.verify()
            cover_image = Image(BytesIO(cover))
        except (OSError, SyntaxError, PILImage.DecompressionBombError) as error:
            raise store.Problem("展开图无法读取，请重新生成。", 422) from error
        scale = min(1, 680 / cover_image.width, 510 / cover_image.height)
        cover_image.width = round(cover_image.width * scale)
        cover_image.height = round(cover_image.height * scale)
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
        text_cell(sheet, row, 1, "搭配展开图").font = Font(bold=True)
        row += 1
        sheet.row_dimensions[row].height = (cover_image.height + 12) * .75
        sheet.add_image(cover_image, f"A{row}")
        row += 1
    if reason:
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
        text_cell(sheet, row, 1, "搭配理由　" + reason)
        sheet.row_dimensions[row].height = max(48, 18 * (len(reason) // 55 + 1))
        row += 1
    units = Counter("双" if item["subtype"] == "筷子" else "件" for item in items)
    sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=7)
    text_cell(sheet, row, 1, "单套用量　" + "　".join(f"{count} {unit}" for unit, count in units.items()))
    row += 1
    headings = ["产品图片", "用途", "产品名称", "规格", "用量", "单位", "选款理由与配套关系"]
    for column, label in enumerate(headings, 1):
        cell = text_cell(sheet, row, column, label)
        cell.fill = PatternFill("solid", fgColor="DCE9E1")
        cell.font = Font(bold=True, color="23433D")
    sheet.freeze_panes = f"A{row + 1}"
    for index, (item, path) in enumerate(zip(items, paths), row + 1):
        unit = "双" if item["subtype"] == "筷子" else "件"
        entry = (item_reasons or {}).get(item["role"], {})
        explanation = "\n".join(filter(None, (entry.get("reason", ""), entry.get("relation", "")))) if entry.get("id") == item["id"] else ""
        for column, value in ((2, item["role_label"]), (3, item["title"]), (4, item["facts"]), (6, unit), (7, explanation)):
            text_cell(sheet, index, column, value)
        sheet.cell(index, 5, 1).alignment = Alignment(horizontal="center", vertical="center")
        image = Image(normalized_photo(path, item["title"]))
        image.width, image.height = 186, 144
        sheet.add_image(image, f"A{index}")
        sheet.row_dimensions[index].height = max(114, min(280, 16 * (len(explanation) // 27 + 2)))
    output = BytesIO()
    book.save(output)
    return output.getvalue()
