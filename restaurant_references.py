"""Curated restaurant observations and the catalog rules they inform."""

from functools import cache
from dataclasses import dataclass
import json
import re

import database as store


@cache
def dataset():
    path = store.ROOT / "data/restaurant-references.json"
    if not path.is_file():
        path = store.ROOT / "examples/restaurant-references.json"
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def library():
    return {case["id"]: case for case in dataset()["cases"]}


def validate(case_id):
    if case_id and case_id not in library():
        raise store.Problem("这个餐厅案例已更新，请重新选择。", 422)


@dataclass(frozen=True)
class ReferenceMatch:
    case: dict
    relevance: int
    basis: tuple[str, ...]

    def explain(self):
        return {"id": self.case["id"], "name": self.case["name"], "place": self.case["place"], "basis": self.basis}


EXCLUDED_PHRASE = re.compile(r"不(?:要|用|喜欢|考虑|选|想要|需要|做)|排除|去掉|禁用|避免|\b(?:no|without|avoid)\b", re.I)
GENERAL_CASES = ("sharing-table", "dim-sum-table", "western-bistro")
CUISINES = {"cantonese", "jiangnan", "sichuan", "japanese", "korean", "thai", "western"}


def affirmative_brief(text):
    return "，".join(EXCLUDED_PHRASE.split(part, 1)[0] for part in re.split(r"[，,。！？!；;\n]", text))


def contains(text, term):
    word = term.casefold()
    if word.isascii():
        return bool(re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", text))
    return word in text


def for_brief(requirements, case_id, colors=(), roles=()):
    cases = library()
    if case_id:
        return [ReferenceMatch(cases[case_id], 0, ("指定案例",))]
    brief = affirmative_brief(requirements).casefold()
    signals = {key: value for key, value in dataset()["signals"].items()
               if any(contains(brief, term) for term in value["terms"])}
    cuisines = CUISINES & signals.keys()
    colors, roles = set(colors), set(roles)
    ranked = []
    for case in cases.values():
        hits = []
        for term in sorted(case["matches"], key=len, reverse=True):
            if contains(brief, term) and not any(term.casefold() in hit.casefold() for hit in hits):
                hits.append(term)
        matched = [signals[key] for key in case["signals"] if key in signals]
        matched.sort(key=lambda signal: signal["weight"], reverse=True)
        user_colors = [color for color in case["palette"] if color in colors]
        relevance = sum(case["matches"][term] for term in sorted(hits, key=case["matches"].get, reverse=True)[:3])
        relevance += sum(signal["weight"] for signal in matched[:3])
        relevance += 3 * len(user_colors) + min(3, len(roles & case["shapes"].keys()))
        basis = [signal["label"] for signal in matched[:3]] + hits[:2]
        if user_colors:
            basis.append("、".join(user_colors) + "配色")
        ranked.append(ReferenceMatch(case, relevance, tuple(dict.fromkeys(basis)) or ("通用餐桌参考",)))
    same_cuisine = {match.case["id"] for match in ranked if cuisines & set(match.case["signals"])}
    if same_cuisine:
        selected_names = {match.case["id"] for match in ranked if contains(brief, match.case["name"].split("（", 1)[0])}
        ranked = [match for match in ranked if match.case["id"] in same_cuisine | selected_names]
    ranked.sort(key=lambda match: (match.relevance, match.case["id"] in GENERAL_CASES), reverse=True)
    if not ranked or ranked[0].relevance < 3:
        return [ReferenceMatch(cases[key], 0, ("通用餐桌参考",)) for key in GENERAL_CASES if key in cases]
    cutoff = max(3, int(ranked[0].relevance * .44))
    return [match for match in ranked if match.relevance >= cutoff][:7]


def prompt_notes(matches):
    return [{"name": match.case["name"], "matched": match.basis, "guide": match.case["selection"],
             "palette": match.case["palette"], "shapes": match.case["shapes"]} for match in matches]


def spreadsheet():
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    book = Workbook()
    sheet = book.active
    sheet.title = "搭配参考"
    sheet.append(["案例", "业态", "观察", "选品要点", "来源"])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for case in library().values():
        values = [case["name"], case["scene"], case["observation"], case["selection"], case["source"].get("label","")]
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            cell.data_type = "s"
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.row_dimensions[sheet.max_row].height = 64
    for column, size in zip("ABCDE", (28, 24, 52, 62, 28)):
        sheet.column_dimensions[column].width = size
    sheet.freeze_panes = "A2"
    output = BytesIO()
    book.save(output)
    return output.getvalue()
