"""Compare requested point sizes to the verified fields of a warehouse variant."""

import math
import re
import unicodedata


NUMBER = r"\d+(?:\.\d+)?"
UNIT = r"毫米|厘米|公分|英寸|英吋|寸|毫升|升|mm|cm|inches|inch|in\b|ml|l\b|′′|″|\""
SIZE = re.compile(
    rf"(?<![\d.])(?P<first>{NUMBER})"
    rf"(?:(?:\s*(?P<initial_unit>{UNIT}))?\s*[-~～–—至到]\s*(?P<last>{NUMBER})"
    rf"|(?P<dimensions>(?:\s*[×xX*]\s*{NUMBER}){{1,2}}))?\s*(?P<unit>{UNIT})",
    re.I,
)
MINIMUM = r"(?:不能小于|不得小于|不小于|不低于|不少于|至少|最小|大于(?:等于)?|≥|>=)"
MAXIMUM = r"(?:不得超过|不能超过|不超过|不大于|不高于|至多|最大|小于(?:等于)?|≤|<=)"
TARGET_FIELDS = ("target_inches", "target_cm", "target_ml")


def requested_sizes(requirements, role_words):
    """Read explicit values near recognizable product names before model ranking."""
    requests = {}
    previous_role = ""
    role_patterns = {role: re.compile(pattern) for role, pattern in role_words.items()}
    for phrase in re.split(r"[，,。；;、\n]", unicodedata.normalize("NFKC", requirements)):
        roles = [(match.start(), match.end(), role)
                 for role, pattern in role_patterns.items() for match in pattern.finditer(phrase + "。")]
        roles = [row for row in roles if not any(
            other[0] <= row[0] and other[1] >= row[1] and other[1] - other[0] > row[1] - row[0]
            for other in roles)]
        sizes = list(SIZE.finditer(phrase))
        if not sizes:
            previous_role = roles[-1][2] if roles else ""
            continue
        for match in sizes:
            def proximity(role):
                start, end, _ = role
                between = phrase[min(end, match.end()):max(start, match.start())]
                return (bool(re.search(r"和|及|或|另|还|再", between)),
                        max(0, start - match.end(), match.start() - end), start > match.start())

            role = min(roles, key=proximity)[2] if roles else previous_role
            if not role:
                continue
            unit = match["unit"].lower()
            metric = unit in {"mm", "cm", "毫米", "厘米", "公分"}
            capacity = unit in {"ml", "l", "毫升", "升"}
            factor = .1 if unit in {"mm", "毫米"} else 1000 if unit in {"l", "升"} else 1
            value = float(match["first"]) * factor
            if not 0 < value <= (500000 if capacity else 304.8 if metric else 120):
                continue
            result = requests.setdefault(role, {})
            suffix = "ml" if capacity else "inches"
            prefix, tail = phrase[:match.start()], phrase[match.end():]
            lower = re.search(MINIMUM + r"\s*$", prefix) or re.match(r"\s*(?:以上|起码|及以上)", tail)
            upper = re.search(MAXIMUM + r"\s*$", prefix) or re.match(r"\s*(?:以下|以内|及以下)", tail)
            if match["last"] or lower or upper:
                if match["initial_unit"] and match["initial_unit"].lower() != unit:
                    continue
                # Length limits are stored in inches; metric ones compare the catalog dimensions.
                divisor = 2.54 if metric else 1
                if match["last"]:
                    limits = sorted((value / divisor, float(match["last"]) * factor / divisor))
                    result.update({f"min_{suffix}": limits[0], f"max_{suffix}": limits[1]})
                else:
                    result[f"{'min' if lower else 'max'}_{suffix}"] = value / divisor
                if not capacity:
                    result["metric_bounds"] = metric
            elif capacity:
                result["target_ml"] = value
            else:
                dimensions = [float(part) * factor for part in re.findall(NUMBER, match["dimensions"] or "")]
                if dimensions and any(not 0 < part <= (304.8 if metric else 120) for part in dimensions):
                    continue
                if metric or dimensions:
                    result.update(target_cm=([value, *dimensions] if metric else
                                             [part * 2.54 for part in [value, *dimensions]]), target_inches=0)
                else:
                    result.update(target_inches=value, target_cm=[])
            previous_role = role
    return requests


def apply_requested_sizes(rule, sizes):
    for suffix, targets in (("inches", ("target_inches", "target_cm")), ("ml", ("target_ml",))):
        limits = (f"min_{suffix}", f"max_{suffix}")
        if any(field in sizes for field in (*targets, *limits)):
            for limit in limits:
                rule[limit] = sizes.get(limit, 0)
    rule.update(sizes)


def catalog_dimensions(item):
    if not item["actual_ok"] or not item["actual"]:
        return ()
    compact = re.sub(r"\s+", "", item["actual"])
    if not re.fullmatch(rf"{NUMBER}(?:[×x*]{NUMBER}){{0,3}}cm", compact, re.I):
        return ()
    return tuple(float(part) for part in re.findall(NUMBER, compact))


def primary_inches(item, metric=False):
    nominal = item["inches"] if item["inch_ok"] and item["inches"] else None
    dimensions = catalog_dimensions(item) if metric or nominal is None else ()
    return dimensions[0] / 2.54 if dimensions and dimensions[0] else nominal


def has_target(rule):
    return any(rule[field] for field in TARGET_FIELDS)


def compare(item, rule, pinned=False):
    """Return the sortable gap and wording based on the same actual measurements."""
    measures = []
    if rule["target_cm"]:
        target = rule["target_cm"]
        dimensions = catalog_dimensions(item)
        converted = False
        if len(dimensions) < len(target) and len(target) == 1:
            nominal = primary_inches(item)
            dimensions = (nominal * 2.54,) if nominal else ()
            converted = bool(nominal)
        measures.append((target, dimensions[:len(target)] if len(dimensions) >= len(target) else (),
                         "cm", converted))
    elif rule["target_inches"]:
        actual = primary_inches(item)
        measures.append(((rule["target_inches"],), (actual,) if actual else (), "英寸",
                         not (item["inch_ok"] and item["inches"])))
    if rule["target_ml"]:
        volume = item["volume"] if item["volume_ok"] and item["volume"] else None
        measures.append(((rule["target_ml"],), (volume,) if volume else (), "mL", False))

    parts = []
    missing, differences, relative_error = 0, 0, 0.0
    for target, actual, unit, converted in measures:
        target_text = "×".join(f"{value:g}" for value in target) + f" {unit}"
        if not actual:
            missing += 1
            parts.append(f"目标 {target_text}，规格待确认")
            continue
        actual_text = "×".join(f"{value:g}" for value in actual) + f" {unit}"
        if converted:
            actual_text += "（换算值）"
        exact = all(math.isclose(a, b, rel_tol=0, abs_tol=0.00001) for a, b in zip(actual, target))
        if exact:
            parts.append(f"精确匹配 {actual_text}")
        else:
            differences += 1
            relative_error += sum(abs(a - b) / b for a, b in zip(actual, target)) / len(target)
            parts.append(f"目标 {target_text}，{'保留' if pinned else '近似'} {actual_text}")
    return (missing, differences, round(relative_error, 10)), "。".join(parts)
