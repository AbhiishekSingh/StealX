"""GSTIN / PAN validation and look-up.

The real verification provider is decision N7. Until then TestProvider returns realistic,
clearly-marked test data derived from the number itself, so the onboarding flow and the
automatic checks can be built and tested end to end. Swap in a real provider with set_provider().
"""
import re
from typing import Protocol

GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
PIN_RE = re.compile(r"^[1-9]\d{5}$")

STATE_CODES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura",
    "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha",
    "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "36": "Telangana", "37": "Andhra Pradesh",
}
PAN_TYPES = {"P": "Individual / Proprietor", "C": "Company", "F": "Firm / LLP", "H": "HUF", "A": "AOP",
             "T": "Trust", "B": "BOI", "L": "Local authority", "J": "Artificial juridical person", "G": "Government"}


def clean(v: str | None) -> str:
    return re.sub(r"\s", "", (v or "")).upper()


def gstin_problems(gstin: str) -> list[str]:
    g = clean(gstin)
    if not GSTIN_RE.match(g):
        return ["GSTIN must be 15 characters, like 27ABCDE1234F1Z5."]
    if g[:2] not in STATE_CODES:
        return ["The first two digits of the GSTIN aren't a valid state code."]
    return []


def pan_problems(pan: str) -> list[str]:
    return [] if PAN_RE.match(clean(pan)) else ["PAN must be 10 characters, like ABCDE1234F."]


def pan_matches_gstin(pan: str, gstin: str) -> bool:
    return clean(gstin)[2:12] == clean(pan)


class Provider(Protocol):
    name: str

    def gst(self, gstin: str) -> dict: ...
    def pan(self, pan: str) -> dict: ...


class TestProvider:
    name = "test"

    def gst(self, gstin: str) -> dict:
        g = clean(gstin)
        state = STATE_CODES.get(g[:2], "Unknown")
        seed = sum(ord(c) for c in g)
        active = not g.endswith("X")  # GSTINs ending in X behave as cancelled in test mode
        city = {"Maharashtra": "Mumbai", "Gujarat": "Ahmedabad", "Karnataka": "Bengaluru", "Delhi": "New Delhi",
                "Tamil Nadu": "Chennai", "Telangana": "Hyderabad", "West Bengal": "Kolkata"}.get(state, "Pune")
        return {
            "source": "test",
            "gstin": g,
            "status": "Active" if active else "Cancelled",
            "legal_name": None,  # filled by the caller from the entered name in test mode
            "trade_name": None,
            "registration_date": f"20{10 + seed % 14:02d}-{1 + seed % 12:02d}-{1 + seed % 27:02d}",
            "constitution": PAN_TYPES.get(g[5], "Company"),
            "state": state,
            "principal_place": f"Plot {seed % 90 + 10}, Industrial Area, {city}, {state}",
            "additional_places": [f"Godown {seed % 9 + 1}, Steel Market, {city}, {state}"],
            "filing_regular": seed % 7 != 0,
        }

    def pan(self, pan: str) -> dict:
        p = clean(pan)
        return {"source": "test", "pan": p, "type": PAN_TYPES.get(p[3], "Company"), "status": "Valid",
                "name": None, "people": []}


_provider: Provider = TestProvider()


def get_provider() -> Provider:
    return _provider


def set_provider(p: Provider) -> None:
    global _provider
    _provider = p


def _norm_name(s: str | None) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    for w in ("private limited", "pvt ltd", "pvt", "ltd", "limited", "llp", "m s", "the"):
        s = s.replace(w, " ")
    return " ".join(s.split())


def names_match(a: str | None, b: str | None) -> bool:
    return bool(a and b) and _norm_name(a) == _norm_name(b)
