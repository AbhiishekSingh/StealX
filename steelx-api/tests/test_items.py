"""Item master specification templates and weights (v1.7/v1.8): admin edits, buyer lines in pieces, weight pending."""
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.item_spec import check_item_data, defaults_for, to_mt
from app.models_admin import MasterRecord, Requirement
from tests.test_admin import post as apost, staff
from tests.test_buyer import PM, _enq_body, addr, company, master, post, put

pytestmark = pytest.mark.usefixtures("demo")


def test_weights():
    tmt = {**defaults_for("tmt", "tmt_12")}
    assert to_mt(tmt, 100, "PCS", {}) == (round(100 * 12 * 0.889 / 1000, 3), None)  # mill length used
    assert to_mt(tmt, 100, "PCS", {"length_m": "6"})[0] == round(100 * 6 * 0.889 / 1000, 3)
    plate = defaults_for("plate", "plate_10")
    assert to_mt(plate, 5, "PCS", {})[0] is None
    assert to_mt(plate, 5, "PCS", {"width_mm": 1500, "length_mm": 6000})[0] == pytest.approx(5 * 0.010 * 1.5 * 6 * 7.85, abs=0.001)
    assert to_mt(defaults_for("hr_coil", "hr_coil_2"), 3, "PCS", {"coil_mt": 22})[0] == 66
    assert to_mt({"weight": {"method": "none"}}, 3, "PCS", {})[0] is None
    assert to_mt({}, 2500, "KG", {}) == (2.5, None)
    assert check_item_data(plate) == []
    assert check_item_data({"spec": [], "weight": {"method": "per_m"}})  # needs kg/m and length


def test_buyer_gets_templates_and_pieces_convert(pm=None):
    pm = company(PM)
    m = pm.get("/api/v1/buyer/masters").json()
    tmt = next(i for i in m["items"] if i["name"].startswith("TMT Bar 12"))
    assert tmt["spec"][0]["key"] == "length_m" and "Fe 550D" in tmt["grades"] and tmt["weight"]["kg_per_m"] == 0.889
    assert any(i["category_code"] == "bright" for i in m["items"])  # the full catalogue: 8 categories
    plate = master("item", "plate_10")
    lines = [{"item_id": tmt["id"], "qty": 200, "unit": "PCS", "spec": {"length_m": "12"}, "grade": "Fe 550D"},
             {"item_id": str(plate.id), "qty": 4, "unit": "PCS", "spec": {"width_mm": 2000, "length_mm": 6300, "junk": "x"}}]
    d = post(pm, "/api/v1/buyer/enquiries", _enq_body(lines=lines)).json()
    r = post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit")
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        reqs = db.execute(select(Requirement).where(Requirement.enquiry_no == d["enquiry_no"]).order_by(Requirement.line_no)).scalars().all()
    assert float(reqs[0].qty_mt) == round(200 * 12 * 0.889 / 1000, 3) and reqs[0].qty_unit == "PCS"
    assert reqs[0].spec["values"] == {"length_m": "12"} and reqs[0].spec["grade"] == "Fe 550D"
    assert float(reqs[1].qty_mt) == pytest.approx(4 * 0.01 * 2 * 6.3 * 7.85, abs=0.001) and "junk" not in reqs[1].spec["values"]


def test_submit_blocks_missing_sizes_bad_grade_and_weight_pending():
    pm = company(PM)
    plate = master("item", "plate_10")
    cases = [
        ([{"item_id": str(plate.id), "qty": 4, "unit": "PCS"}], "spec_needed"),
        ([{"item_id": str(plate.id), "qty": 4, "unit": "PCS", "spec": {"width_mm": 50, "length_mm": 6000}}], "bad_spec"),  # below min
        ([{"item_id": str(plate.id), "qty": 4, "grade": "Fe 500"}], "bad_grade"),
    ]
    for lines, code in cases:
        d = post(pm, "/api/v1/buyer/enquiries", _enq_body(lines=lines)).json()
        assert d.get("id"), d
        assert post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit").json()["detail"]["code"] == code
    with SessionLocal() as db:  # an item without a weight rule: pieces can be saved in a draft but not sent
        it = db.execute(select(MasterRecord).where(MasterRecord.code == "erw_2in")).scalar()
        it.data = {**it.data, "weight": {"method": "none"}}
        db.commit()
    d = post(pm, "/api/v1/buyer/enquiries", _enq_body(lines=[{"item_id": str(it.id), "qty": 10, "unit": "PCS", "spec": {"length_m": 6}}])).json()
    assert put(pm, f"/api/v1/buyer/enquiries/{d['id']}", {**_enq_body(lines=[{"item_id": str(it.id), "qty": 12, "unit": "PCS", "spec": {"length_m": 6}}]), "version": d["version"]}).status_code == 200
    r = post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit").json()
    assert r["detail"]["code"] == "weight_pending"
    assert addr()


def test_admin_template_is_checked_and_versioned():
    sa = staff("admin@steelx.dev", "super_admin")
    tmt = master("item", "tmt_8")
    bad = {**tmt.data, "weight": {"method": "per_m"}}  # kg per metre missing
    r = sa.put(f"/api/v1/admin/masters/{tmt.id}", json={"name": tmt.name, "data": bad, "status": "active", "reason": "Test"},
               headers={"X-CSRF-Token": sa.cookies.get("sx_csrf")})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_item_spec"
    r = apost(sa, "/api/v1/admin/masters", {"kind": "item", "name": "MS Round 32 mm", "code": "round_32",
                                            "data": {"category": "merchant", "product": "MS Round", "size": "32 mm"}, "reason": "New size"})
    assert r.status_code == 422  # merchant per-metre default has no kg/m for an unknown code: the admin must give it
    r = apost(sa, "/api/v1/admin/masters", {"kind": "item", "name": "MS Round 32 mm", "code": "round_32", "reason": "New size",
                                            "data": {"category": "merchant", "product": "MS Round", "size": "32 mm",
                                                     **defaults_for("merchant", None), "weight": {"method": "per_m", "kg_per_m": 6.31}}})
    assert r.status_code == 200, r.text


def test_release_sync_fills_missing_templates_only():
    from app.seed import sync_item_specs

    with SessionLocal() as db:
        a = db.execute(select(MasterRecord).where(MasterRecord.code == "angle_50")).scalar()
        a.data = {k: v for k, v in a.data.items() if k not in ("spec", "grades", "weight")}
        custom = db.execute(select(MasterRecord).where(MasterRecord.code == "tmt_8")).scalar()
        custom.data = {**custom.data, "grades": ["Only this"]}
        db.commit()
    with SessionLocal() as db:
        assert sync_item_specs(db) == 1
        db.commit()
    assert master("item", "angle_50").data["weight"]["kg_per_m"] == 3.8
    assert master("item", "tmt_8").data["grades"] == ["Only this"]


def test_enquiry_history():
    from app.models_admin import Enquiry

    pm = company(PM)
    e = master  # noqa: F841
    with SessionLocal() as db:
        eid = db.execute(select(Enquiry.id).where(Enquiry.enquiry_no == "ENQ-5101")).scalar()
    h = pm.get(f"/api/v1/buyer/enquiries/{eid}/history").json()
    assert any(x["text"] == "Quoted" and x["who"] == "Deccan Metals" and x["item"] == "item 1" for x in h)
    d = post(pm, "/api/v1/buyer/enquiries", _enq_body()).json()
    post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit")
    h = pm.get(f"/api/v1/buyer/enquiries/{d['id']}/history").json()
    assert [x["text"] for x in h][:2] == ["Sent to stockists", "Draft started"]
    assert h[0]["who"] == "Rohan Desai" and "stockist notifications" in h[0]["detail"]
    other = company("+919800000021")
    assert other.get(f"/api/v1/buyer/enquiries/{d['id']}/history").status_code == 404
