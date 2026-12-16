"""Buyer delivery addresses: add from GST (own PAN) or as a site, switch off/on, rights, cross-company."""
import pytest

from tests.test_buyer import OTHER_BUYER, OWNER, PM, company, post
from tests.test_jobs import inbox

pytestmark = pytest.mark.usefixtures("demo")


def _gstin(c):
    """A GSTIN in another state under the caller's own PAN (from an existing address)."""
    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import User
    from app.security import decrypt

    with SessionLocal() as db:
        u = db.execute(select(User).where(User.phone == OWNER)).scalar()
        pan = decrypt(u.org.pan_enc)
    return f"27{pan}1Z5"


def test_owner_adds_site_and_gst_addresses_and_they_appear_in_deliver_to():
    o = company(OWNER)
    lst = o.get("/api/v1/buyer/addresses").json()
    assert lst["can_manage"] and lst["states"]
    r = post(o, "/api/v1/buyer/addresses", {"kind": "site", "name": "Bopal tower site", "address": "Near Bopal circle, Ahmedabad",
                                            "city": "Ahmedabad", "state": "Gujarat", "pin": "380058"})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "site" and "380058" in r.json()["address"]
    assert post(o, "/api/v1/buyer/addresses", {"kind": "site", "name": "bopal tower site", "address": "x x x x x", "city": "Ahmedabad",
                                               "state": "Gujarat", "pin": "380058"}).json()["detail"]["code"] == "duplicate_name"
    assert post(o, "/api/v1/buyer/addresses", {"kind": "site", "name": "Bad pin", "address": "Somewhere 12", "city": "Pune",
                                               "state": "Maharashtra", "pin": "0123"}).json()["detail"]["code"] == "bad_pin"
    g = _gstin(o)
    look = post(o, "/api/v1/buyer/addresses/lookup", {"gstin": g}).json()
    assert look["places"]
    assert post(o, "/api/v1/buyer/addresses/lookup", {"gstin": "27AABCZ9999Q1Z5"}).json()["detail"]["code"] == "gstin_other_pan"
    assert post(o, "/api/v1/buyer/addresses", {"kind": "gst", "gstin": g, "name": "Pune yard", "address": "Made up place 1",
                                               "city": "Pune"}).json()["detail"]["code"] == "not_registered_place"
    r = post(o, "/api/v1/buyer/addresses", {"kind": "gst", "gstin": g, "name": "Pune yard", "address": look["places"][0], "city": "Pune"})
    assert r.status_code == 200 and r.json()["gstin"].endswith(g[-4:]) and r.json()["state"]
    names = [a["name"] for a in o.get("/api/v1/buyer/masters").json()["addresses"]]
    assert "Bopal tower site" in names and "Pune yard" in names


def test_switch_off_hides_it_and_pm_addition_tells_owner():
    pm = company(PM)
    r = post(pm, "/api/v1/buyer/addresses", {"kind": "site", "name": "Kalol plant", "address": "GIDC Kalol, Gandhinagar", "city": "Kalol",
                                             "state": "Gujarat", "pin": "382721"})
    assert r.status_code == 200, r.text
    assert inbox(OWNER, "address_added") and not inbox(PM, "address_added")
    aid = r.json()["id"]
    assert post(pm, f"/api/v1/buyer/addresses/{aid}/deactivate").json()["status"] == "inactive"
    assert "Kalol plant" not in [a["name"] for a in pm.get("/api/v1/buyer/masters").json()["addresses"]]
    assert post(pm, f"/api/v1/buyer/addresses/{aid}/activate").json()["status"] == "active"
    other = company(OTHER_BUYER)
    assert post(other, f"/api/v1/buyer/addresses/{aid}/deactivate").status_code == 404


def test_last_address_cant_be_switched_off():
    o = company("+919800000021")  # Konkan has one delivery address
    rows = [a for a in o.get("/api/v1/buyer/addresses").json()["rows"] if a["status"] == "active"]
    assert len(rows) == 1
    assert post(o, f"/api/v1/buyer/addresses/{rows[0]['id']}/deactivate").json()["detail"]["code"] == "last_address"


def test_stockists_cant_use_it():
    st = company("+919800000001")
    assert st.get("/api/v1/buyer/addresses").status_code == 403
