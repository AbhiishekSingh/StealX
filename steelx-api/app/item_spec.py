"""Item master: specification templates, grades and weights (ITEM_MASTER_ENQUIRY_RATES v1.7, CLIENT_FEEDBACK v1.8).

An item is a sellable product at one size (e.g. "TMT Bar 12 mm Fe 550D"); stock lines and quotes refer to it.
Each item's master data carries:

    spec:   fields the buyer fills on an enquiry line, in order. Each field:
            {"key", "label", "type": "number" | "choice" | "text", "unit", "options", "min", "max",
             "required": "always" | "pcs" | "optional"}   ("pcs" = needed only when the quantity is in pieces)
    grades: standards & grades the buyer may ask for (optional on the line)
    weight: how pieces become tonnes:
            {"method": "per_m", "kg_per_m": 0.889, "mill_length_m": 12}     bars, sections, pipes (× length)
            {"method": "plate", "thickness_mm": 10}                          plates, sheets (× width × length × 7.85)
            {"method": "coil"}                                               pieces × coil weight entered
            {"method": "none"}                                               no conversion: pieces stay "weight pending"

Quantity is always the last row, mandatory, in MT, kg or pieces, with tonnes shown beside it. A line whose
weight can't be worked out is "weight pending": it can be saved in a draft but blocks submit. Nothing is guessed.
"""
from __future__ import annotations

DENSITY = 7.85  # g/cm³ = t/m³, mild steel
UNITS = ("MT", "KG", "PCS")
METHODS = ("per_m", "plate", "coil", "none")
REQUIRED = ("always", "pcs", "optional")
TYPES = ("number", "choice", "text")


def _num(key, label, unit, required="optional", lo=None, hi=None):
    return {"key": key, "label": label, "type": "number", "unit": unit, "required": required, "min": lo, "max": hi}


LENGTH_M = _num("length_m", "Length", "m", "pcs", 1, 18)
WIDTH_MM = _num("width_mm", "Width", "mm", "pcs", 100, 4000)
PLATE_LEN_MM = _num("length_mm", "Length", "mm", "pcs", 500, 15000)
COIL_WT = _num("coil_mt", "Coil weight", "MT", "pcs", 0.5, 40)

# Defaults per category; individual items add their own numbers (kg/m, thickness, mill length).
CATEGORY_DEFAULTS: dict[str, dict] = {
    "hr_coil": {"spec": [dict(WIDTH_MM, required="optional"), COIL_WT], "grades": ["IS 2062 E250", "IS 2062 E350", "IS 10748"],
                "weight": {"method": "coil"}},
    "cr": {"spec": [dict(WIDTH_MM, required="optional"), COIL_WT], "grades": ["IS 513 CR1", "IS 513 CR2", "IS 513 CR4"],
           "weight": {"method": "coil"}},
    "plate": {"spec": [WIDTH_MM, PLATE_LEN_MM], "grades": ["IS 2062 E250", "IS 2062 E350", "IS 2062 E410"], "weight": {"method": "plate"}},
    "tmt": {"spec": [{"key": "length_m", "label": "Length", "type": "choice", "unit": "m", "options": ["12", "6"], "required": "pcs"}],
            "grades": ["Fe 500", "Fe 500D", "Fe 550D", "Fe 600"], "weight": {"method": "per_m", "mill_length_m": 12}},
    "structural": {"spec": [LENGTH_M], "grades": ["E250", "E350"], "weight": {"method": "per_m"}},
    "pipes": {"spec": [LENGTH_M], "grades": ["IS 1239", "IS 3589", "IS 4923"], "weight": {"method": "per_m"}},
    "merchant": {"spec": [LENGTH_M], "grades": ["IS 2062 E250"], "weight": {"method": "per_m"}},
    "bright": {"spec": [LENGTH_M], "grades": ["EN 8", "EN 1A", "C45"], "weight": {"method": "per_m"}},
}

# Per item: numbers that make the weight work. Section weights are sample values from IS 808 / IS 1239 and
# must be verified before go-live (ITEM_MASTER v1.7, "To verify").
ITEM_WEIGHTS: dict[str, dict] = {
    "tmt_8": {"kg_per_m": 0.395}, "tmt_12": {"kg_per_m": 0.889}, "tmt_16": {"kg_per_m": 1.58},
    "angle_50": {"kg_per_m": 3.8}, "ismb_200": {"kg_per_m": 25.4}, "channel_100": {"kg_per_m": 9.56}, "erw_2in": {"kg_per_m": 5.44},
    "plate_10": {"thickness_mm": 10}, "plate_20": {"thickness_mm": 20}, "hr_sheet_5": {"thickness_mm": 5},
    "flat_50x6": {"kg_per_m": 2.36}, "round_20": {"kg_per_m": 2.47}, "square_25": {"kg_per_m": 4.91}, "bright_round_20": {"kg_per_m": 2.47},
}


def defaults_for(category: str | None, code: str | None) -> dict:
    """Template for a new item: the category defaults plus the item's own weight numbers."""
    base = CATEGORY_DEFAULTS.get(category or "", {"spec": [], "grades": [], "weight": {"method": "none"}})
    weight = {**base["weight"], **ITEM_WEIGHTS.get(code or "", {})}
    if code in ("hr_sheet_5",):  # a sheet is cut to size: width × length, like a plate
        return {"spec": [WIDTH_MM, PLATE_LEN_MM], "grades": list(base["grades"]), "weight": {"method": "plate", **ITEM_WEIGHTS[code]}}
    return {"spec": [dict(f) for f in base["spec"]], "grades": list(base["grades"]), "weight": weight}


# ---------------------------------------------------------------- checks

def check_item_data(data: dict) -> list[str]:
    """Problems with an item's spec/weight block (shown to the admin; an empty list means it can be saved)."""
    out = []
    keys = set()
    for i, f in enumerate(data.get("spec") or []):
        n = f"Field {i + 1}"
        if not str(f.get("key", "")).strip() or not str(f.get("label", "")).strip():
            out.append(f"{n}: needs a name.")
        if f.get("key") in keys:
            out.append(f"{n}: \"{f.get('label')}\" appears twice.")
        keys.add(f.get("key"))
        if f.get("type", "number") not in TYPES:
            out.append(f"{n}: type must be number, choice or text.")
        if f.get("required", "optional") not in REQUIRED:
            out.append(f"{n}: required must be always, for pieces or optional.")
        if f.get("type") == "choice" and not f.get("options"):
            out.append(f"{n}: a choice needs options.")
        lo, hi = f.get("min"), f.get("max")
        if lo is not None and hi is not None and float(lo) > float(hi):
            out.append(f"{n}: minimum is above maximum.")
    w = data.get("weight") or {"method": "none"}
    m = w.get("method", "none")
    if m not in METHODS:
        out.append("Weight: choose per metre, plate, coil or none.")
    if m == "per_m" and not (_pos(w.get("kg_per_m"))):
        out.append("Weight per metre: enter kg per metre.")
    if m == "plate" and not _pos(w.get("thickness_mm")):
        out.append("Plate weight: enter the thickness in mm.")
    if m == "per_m" and "length_m" not in keys and not _pos(w.get("mill_length_m")):
        out.append("Weight per metre needs a Length field or a mill length.")
    if m == "plate" and not {"width_mm", "length_mm"} <= keys:
        out.append("Plate weight needs Width and Length fields.")
    if m == "coil" and "coil_mt" not in keys:
        out.append("Coil weight needs a Coil weight field.")
    return out


def _pos(v) -> bool:
    try:
        return float(v) > 0
    except (TypeError, ValueError):
        return False


def clean_values(item_data: dict, values: dict | None) -> tuple[dict, list[str]]:
    """Keep only the template's fields; return (values, problems for submit). Unknown keys are dropped."""
    values = values or {}
    out, problems = {}, []
    for f in item_data.get("spec") or []:
        v = values.get(f["key"])
        if v in (None, ""):
            continue
        if f.get("type", "number") == "number":
            try:
                v = float(v)
            except (TypeError, ValueError):
                problems.append(f"{f['label']}: enter a number.")
                continue
            if f.get("min") is not None and v < float(f["min"]) or f.get("max") is not None and v > float(f["max"]):
                problems.append(f"{f['label']}: between {f.get('min')} and {f.get('max')} {f.get('unit') or ''}".strip() + ".")
                continue
        elif f.get("type") == "choice":
            v = str(v)
            if v not in [str(o) for o in f.get("options") or []]:
                problems.append(f"{f['label']}: choose one of {', '.join(map(str, f.get('options') or []))}.")
                continue
        else:
            v = str(v).strip()[:80]
        out[f["key"]] = v
    return out, problems


def missing_required(item_data: dict, values: dict, unit: str) -> list[str]:
    need = []
    for f in item_data.get("spec") or []:
        r = f.get("required", "optional")
        if (r == "always" or (r == "pcs" and unit == "PCS")) and values.get(f["key"]) in (None, ""):
            need.append(f["label"])
    return need


def to_mt(item_data: dict, qty: float, unit: str, values: dict) -> tuple[float | None, str | None]:
    """Quantity in tonnes, or (None, why) when the weight can't be worked out ("weight pending")."""
    unit = (unit or "MT").upper()
    if unit == "MT":
        return round(qty, 3), None
    if unit == "KG":
        return round(qty / 1000, 3), None
    if unit != "PCS":
        return None, "Unknown unit."
    w = item_data.get("weight") or {}
    m = w.get("method", "none")
    try:
        if m == "per_m":
            length = values.get("length_m") or w.get("mill_length_m")
            if not _pos(length) or not _pos(w.get("kg_per_m")):
                return None, "Enter the length to work out the weight."
            return round(qty * float(length) * float(w["kg_per_m"]) / 1000, 3), None
        if m == "plate":
            t, wd, ln = w.get("thickness_mm"), values.get("width_mm"), values.get("length_mm")
            if not (_pos(t) and _pos(wd) and _pos(ln)):
                return None, "Enter width and length to work out the weight."
            return round(qty * float(t) / 1000 * float(wd) / 1000 * float(ln) / 1000 * DENSITY, 3), None
        if m == "coil":
            if not _pos(values.get("coil_mt")):
                return None, "Enter the coil weight to work out the tonnes."
            return round(qty * float(values["coil_mt"]), 3), None
    except (TypeError, ValueError):
        return None, "Weight pending."
    return None, "This item has no weight rule yet. Order in MT or kg."
