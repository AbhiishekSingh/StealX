"""Buyer delivery addresses. A buyer's addresses come from its GST registration at sign-up; after that the
Buyer owner (and, by default, Purchase managers) can add more:

    from GST   a GSTIN under the company's own PAN, then one of its registered places (other states too)
    site       a project site or yard with no GSTIN of its own: name, address, city, state, PIN

Addresses are never deleted, only switched off, so past enquiries and orders keep pointing at them.
A Purchase manager's new address is announced to the Buyer owner, who sees it again on every deal they approve.
"""
import re
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin_common import bad, notify_org, rec
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx
from app.gst import clean, get_provider, gstin_problems, pan_matches_gstin
from app.models_admin import MasterRecord, Warehouse
from app.routers.buyer import buyer
from app.security import decrypt, encrypt
from app.stockist_common import iso, not_found

router = APIRouter(prefix="/api/v1/buyer/addresses", tags=["buyer: delivery addresses"])
PIN = re.compile(r"^[1-9]\d{5}$")


def _view(w: Warehouse) -> dict:
    return {"id": str(w.id), "name": w.name, "address": w.address, "city": w.city, "state": w.state, "status": w.status,
            "gstin": f"•••••••••••{w.gstin_last4}" if w.gstin_last4 else None, "kind": "gst" if w.gstin_last4 else "site",
            "created_at": iso(w.created_at)}


@router.get("")
def addresses(p: Principal = Depends(buyer("address.manage", "requirement.post", "deal.buy_shown", any_of=True, trading=False)),
              db: Session = Depends(get_db)):
    rows = db.execute(select(Warehouse).where(Warehouse.org_id == p.user.org_id).order_by(Warehouse.status, Warehouse.name)).scalars().all()
    states = [m.name for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "state", MasterRecord.status == "active")
                                         .order_by(MasterRecord.sort, MasterRecord.name)).scalars()]
    return {"rows": [_view(w) for w in rows], "states": states, "can_manage": p.perms.has("address.manage")}


def _gstin(p: Principal, gstin: str) -> str:
    g = clean(gstin)
    probs = gstin_problems(g)
    if probs:
        raise bad(422, "bad_gstin", probs[0])
    pan = decrypt(p.user.org.pan_enc) if p.user.org.pan_enc else None
    if not pan or not pan_matches_gstin(pan, g):
        raise bad(422, "gstin_other_pan", "This GSTIN belongs to a different PAN. Use a GSTIN registered to your company, or add a site address.")
    return g


class GstinIn(BaseModel):
    gstin: str = Field(max_length=20)


@router.post("/lookup")
def lookup(body: GstinIn, p: Principal = Depends(buyer("address.manage", trading=False)), ctx: ClientCtx = Depends(client_ctx),
           db: Session = Depends(get_db)):
    """Registered places of one of our GSTINs, to pick a delivery address from."""
    g = _gstin(p, body.gstin)
    data = get_provider().gst(g)
    if data.get("status") != "Active":
        raise bad(422, "gst_inactive", f"This GST registration is {str(data.get('status', 'not active')).lower()}. Only active registrations can be used.")
    rec(db, p, ctx, "address.gst_lookup", entity_type="organisation", entity_id=str(p.user.org_id), meta={"gstin_last4": g[-4:]})
    db.commit()
    places = [data.get("principal_place")] + list(data.get("additional_places") or [])
    return {"state": data.get("state"), "places": [x for x in places if x], "source": data.get("source")}


class AddressIn(BaseModel):
    kind: str  # gst | site
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(min_length=5, max_length=500)
    city: str = Field(min_length=2, max_length=80)
    state: str | None = Field(default=None, max_length=60)
    pin: str | None = Field(default=None, max_length=6)
    gstin: str | None = Field(default=None, max_length=20)


@router.post("")
def add(body: AddressIn, p: Principal = Depends(buyer("address.manage", trading=False)), ctx: ClientCtx = Depends(client_ctx),
        db: Session = Depends(get_db)):
    name = body.name.strip()
    if db.scalar(select(func.count()).select_from(Warehouse).where(Warehouse.org_id == p.user.org_id, func.lower(Warehouse.name) == name.lower())):
        raise bad(409, "duplicate_name", "You already have an address with this name.")
    address, gstin_enc, last4 = body.address.strip(), None, None
    if body.kind == "gst":
        g = _gstin(p, body.gstin or "")
        data = get_provider().gst(g)
        if data.get("status") != "Active":
            raise bad(422, "gst_inactive", "Only an active GST registration can be used.")
        places = [data.get("principal_place")] + list(data.get("additional_places") or [])
        if address not in [x for x in places if x]:
            raise bad(422, "not_registered_place", "Choose one of the places registered on this GSTIN.")
        state, gstin_enc, last4 = data.get("state") or (body.state or ""), encrypt(g), g[-4:]
    elif body.kind == "site":
        states = {m.name for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "state", MasterRecord.status == "active")).scalars()}
        if not body.state or (states and body.state not in states):
            raise bad(422, "bad_state", "Choose the state from the list.")
        if not body.pin or not PIN.match(body.pin):
            raise bad(422, "bad_pin", "PIN code must be 6 digits.")
        state = body.state
        if body.pin not in address:
            address = f"{address}, {body.pin}"
    else:
        raise bad(422, "bad_kind", "Choose an address from your GST registration or a site address.")
    w = Warehouse(org_id=p.user.org_id, name=name, address=address, city=body.city.strip(), state=state, gstin_enc=gstin_enc, gstin_last4=last4)
    db.add(w)
    db.flush()
    rec(db, p, ctx, "address.add", entity_type="warehouse", entity_id=str(w.id),
        changes={"name": name, "kind": body.kind, "city": w.city, "state": w.state, "gstin_last4": last4})
    if not p.perms.has("staff.manage"):  # a Purchase manager added it: tell the owner
        notify_org(db, p.user.org_id, "address_added", f"{p.user.full_name} added a delivery address: {name}",
                   f"{address}, {w.city}", channels=("in_app",), link="/buyer/addresses", perm="staff.manage")
    db.commit()
    return _view(w)


def _mine(db: Session, p: Principal, ctx: ClientCtx, wid: uuid.UUID) -> Warehouse:
    w = db.get(Warehouse, wid)
    if not w or w.org_id != p.user.org_id:
        raise not_found(p, ctx, "warehouse", wid, w.org_id if w else None)
    return w


@router.post("/{wid}/{action}")
def switch(wid: uuid.UUID, action: str, p: Principal = Depends(buyer("address.manage", trading=False)), ctx: ClientCtx = Depends(client_ctx),
           db: Session = Depends(get_db)):
    """Switch an address off (it stops appearing in Deliver to; past orders keep it) or on again."""
    if action not in ("deactivate", "activate"):
        raise bad(404, "not_found", "Unknown action.")
    w = _mine(db, p, ctx, wid)
    new = "inactive" if action == "deactivate" else "active"
    if action == "deactivate" and db.scalar(select(func.count()).select_from(Warehouse).where(
            Warehouse.org_id == p.user.org_id, Warehouse.status == "active", Warehouse.id != w.id)) == 0:
        raise bad(409, "last_address", "Keep at least one active delivery address.")
    if w.status != new:
        rec(db, p, ctx, f"address.{action}", entity_type="warehouse", entity_id=str(w.id), changes={"status": [w.status, new]})
        w.status = new
        db.commit()
    return _view(w)
