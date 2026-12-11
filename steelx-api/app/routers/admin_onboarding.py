"""Sign-up approvals (§4, §2.2), Companies with all 10 tabs (§5, §2.4), admin onboarding and
bulk add (§5a, §2.4a). No direct editing of company data (D6): wrong data is sent back."""
import io
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import gst, permissions
from app.admin_common import (
    alert_supers, bad, export, jsonable, manage, mask_tail, need_reason, notify_org, period, rec, row, view,
)
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx
from app.models import (
    ActionToken, AuditEvent, AuthSession, LoginChannel, LoginMethod, Organisation, OrgStatus, OrgType, Role,
    TokenPurpose, User, UserRole, UserStatus,
)
from app.models_admin import (
    CreditProfile, Deal, Document, MasterRecord, NbfcCriteria, OrgItem, Order, Quote, RateHistory, Requirement,
    SignupReview, StockLine, Warehouse, WarehouseUser,
)
from app.security import decrypt, encrypt, keyed_hash, new_token, normalise_phone, sha256, utcnow

router = APIRouter(prefix="/api/v1/admin", tags=["admin: onboarding & companies"])

OWNER_ROLE = {"stockist": "stockist_owner", "buyer": "buyer_owner", "nbfc": "nbfc_user"}
PREFIX = {"stockist": "STK", "buyer": "BUY", "nbfc": "NBFC", "platform": "PLAT"}


# ---------------------------------------------------------------- helpers

def org_name(o: Organisation | None) -> str | None:
    return (o.trade_name or o.legal_name) if o else None


def org_brief(o: Organisation) -> dict:
    return {
        "id": str(o.id), "code": o.code, "name": org_name(o), "legal_name": o.legal_name,
        "type": o.org_type.value, "status": o.status.value, "city": o.city, "state": o.state,
        "source": o.source, "gstin": mask_tail(o.gstin_last4, 15), "pan": mask_tail(o.pan_last4, 10),
        "created_at": jsonable(o.created_at), "submitted_at": jsonable(o.submitted_at),
    }


def owner_of(db: Session, org: Organisation) -> User | None:
    code = OWNER_ROLE.get(org.org_type.value)
    return db.execute(
        select(User).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
        .where(User.org_id == org.id, Role.code == code).order_by(User.created_at).limit(1)
    ).scalar() if code else None


def mandatory_doc_types(db: Session, org_type: str) -> list[MasterRecord]:
    rows = db.execute(select(MasterRecord).where(MasterRecord.kind == "document_type", MasterRecord.status == "active")).scalars()
    return [r for r in rows if r.data.get("mandatory") and r.data.get("who") in (org_type, "both")]


def compute_checks(db: Session, org: Organisation) -> dict:
    """Automatic checks shown beside the submitted details (§2.2)."""
    g = org.gst_data or {}
    gstin = decrypt(org.gstin_enc) if org.gstin_enc else ""
    pan = decrypt(org.pan_enc) if org.pan_enc else ""
    others = lambda col, val: [  # noqa: E731
        {"id": str(o.id), "name": org_name(o), "status": o.status.value}
        for o in db.execute(select(Organisation).where(col == val, Organisation.id != org.id,
                                                       Organisation.status != OrgStatus.rejected)).scalars()
    ] if val else []
    owner = owner_of(db, org)
    phone_dupes = []
    if owner and owner.phone:
        phone_dupes = [{"id": str(u.org_id), "name": org_name(u.org), "status": u.org.status.value}
                       for u in db.execute(select(User).where(User.phone == owner.phone, User.org_id != org.id)).scalars()]
    docs = {d.doc_type: d.status for d in db.execute(select(Document).where(Document.org_id == org.id)).scalars()}
    required = mandatory_doc_types(db, org.org_type.value)
    missing = [r.name for r in required if docs.get(r.code) != "approved"]
    checks = {
        "gst_active": {"ok": g.get("status") == "Active", "detail": g.get("status") or "Not fetched"},
        "pan_matches_gstin": {"ok": bool(gstin and pan and gst.pan_matches_gstin(pan, gstin)),
                              "detail": "PAN is characters 3–12 of the GSTIN"},
        "name_matches_gst": {"ok": gst.names_match(org.legal_name, g.get("legal_name")),
                             "detail": f"GST name: {g.get('legal_name') or '—'}"},
        "duplicate_gstin": {"ok": not others(Organisation.gstin_hash, org.gstin_hash), "matches": others(Organisation.gstin_hash, org.gstin_hash)},
        "duplicate_pan": {"ok": not others(Organisation.pan_hash, org.pan_hash), "matches": others(Organisation.pan_hash, org.pan_hash)},
        "duplicate_phone": {"ok": not phone_dupes, "matches": phone_dupes},
        "mandatory_documents": {"ok": not missing, "detail": "All approved" if not missing else "Not approved yet: " + ", ".join(missing)},
    }
    checks["source"] = g.get("source", "none")
    return checks


BLOCKING = ("gst_active", "pan_matches_gstin", "duplicate_gstin", "duplicate_pan", "duplicate_phone", "mandatory_documents")


def _org(db: Session, org_id: uuid.UUID) -> Organisation:
    o = db.get(Organisation, org_id)
    if not o or o.org_type == OrgType.platform:
        raise bad(404, "not_found", "Company not found.")
    return o


def _round(db: Session, org_id: uuid.UUID) -> int:
    return (db.execute(select(func.max(SignupReview.round)).where(SignupReview.org_id == org_id)).scalar() or 1)


# ================================================================ sign-up approvals

@router.get("/signups")
def signups(state: str = "waiting", org_type: str | None = None, source: str | None = None,
            p: Principal = Depends(view("signups")), db: Session = Depends(get_db)):
    q = select(Organisation).where(Organisation.org_type != OrgType.platform)
    if state == "waiting":
        q = q.where(Organisation.status == OrgStatus.pending_verification)
    elif state == "rejected":
        q = q.where(Organisation.status == OrgStatus.rejected)
    elif state == "approved":
        q = q.where(Organisation.approved_at.is_not(None))
    if org_type:
        q = q.where(Organisation.org_type == OrgType(org_type))
    if source:
        q = q.where(Organisation.source == source)
    out = []
    now = utcnow()
    for o in db.execute(q.order_by(Organisation.submitted_at.asc().nulls_last())).scalars():
        last = db.execute(select(SignupReview).where(SignupReview.org_id == o.id)
                          .order_by(SignupReview.at.desc()).limit(1)).scalar()
        checks = compute_checks(db, o)
        failing = [k for k in BLOCKING if not checks[k]["ok"]]
        ref = o.submitted_at or o.created_at
        out.append({**org_brief(o), "last_action": last.action if last else None,
                    "last_note": (last.note or last.reason) if last else None, "round": last.round if last else 1,
                    "age_hours": int((now - ref).total_seconds() // 3600), "failing_checks": failing})
    return out


@router.get("/signups/{org_id}")
def signup_detail(org_id: uuid.UUID, p: Principal = Depends(view("signups")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    return {**company_details(db, o), "checks": compute_checks(db, o)}


class Decision(BaseModel):
    reason: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)


@router.post("/signups/{org_id}/approve")
def approve(org_id: uuid.UUID, body: Decision, p: Principal = Depends(manage("signups")),
            db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    o = _org(db, org_id)
    if o.status != OrgStatus.pending_verification:
        raise bad(409, "not_waiting", "This sign-up isn't waiting for a decision.")
    checks = compute_checks(db, o)
    failing = [k for k in BLOCKING if not checks[k]["ok"]]
    if failing:
        raise bad(409, "checks_failing", "Fix these before approving: " + ", ".join(k.replace("_", " ") for k in failing) + ".",
                  failing=failing)
    o.status, o.approved_at, o.approved_by, o.status_reason = OrgStatus.active, utcnow(), p.user.id, None
    o.version += 1
    db.add(SignupReview(org_id=o.id, round=_round(db, o.id), action="approved", note=body.note,
                        checks=checks, by_user=p.user.id))
    rec(db, p, ctx, "signup.approve", entity_type="organisation", entity_id=o.id,
        changes={"status": ["pending_verification", "active"]}, meta={"note": body.note})
    notify_org(db, o.id, "signup_approved", f"{org_name(o)} is approved on Steel Exchange",
               "You can now list stock, ask for prices and trade.")
    for u in db.execute(select(User).where(User.org_id == o.id)).scalars():
        u.perm_version += 1  # pending-company limits lift on the next request
    db.commit()
    return {"status": "active"}


@router.post("/signups/{org_id}/reject")
def reject(org_id: uuid.UUID, body: Decision, p: Principal = Depends(manage("signups")),
           db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    o = _org(db, org_id)
    if o.status != OrgStatus.pending_verification:
        raise bad(409, "not_waiting", "This sign-up isn't waiting for a decision.")
    reason = need_reason(body.reason, "rejecting")
    o.status, o.status_reason = OrgStatus.rejected, reason
    db.add(SignupReview(org_id=o.id, round=_round(db, o.id), action="rejected", reason=reason, note=body.note, by_user=p.user.id))
    rec(db, p, ctx, "signup.reject", entity_type="organisation", entity_id=o.id, reason=reason,
        changes={"status": ["pending_verification", "rejected"]})
    notify_org(db, o.id, "signup_rejected", "Your Steel Exchange sign-up needs changes",
               f"Reason: {reason}. {body.note or ''} Correct the details and submit again.")
    db.commit()
    return {"status": "rejected"}


@router.post("/signups/{org_id}/more-info")
def more_info(org_id: uuid.UUID, body: Decision, p: Principal = Depends(manage("signups")),
              db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    o = _org(db, org_id)
    if o.status != OrgStatus.pending_verification:
        raise bad(409, "not_waiting", "This sign-up isn't waiting for a decision.")
    note = need_reason(body.note or body.reason, "asking for more")
    o.status_reason = f"More information needed: {note}"[:255]
    db.add(SignupReview(org_id=o.id, round=_round(db, o.id), action="more_info", reason=body.reason, note=note, by_user=p.user.id))
    rec(db, p, ctx, "signup.more_info", entity_type="organisation", entity_id=o.id, reason=note)
    notify_org(db, o.id, "signup_more_info", "Steel Exchange needs a little more from you", note)
    db.commit()
    return {"status": "pending_verification"}


# ================================================================ companies

@router.get("/orgs")
def orgs(org_type: str | None = None, status: str | None = None, state: str | None = None, city: str | None = None,
         q: str | None = None, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    s = select(Organisation).where(Organisation.org_type != OrgType.platform)
    if org_type:
        s = s.where(Organisation.org_type == OrgType(org_type))
    if status:
        s = s.where(Organisation.status == OrgStatus(status))
    if state:
        s = s.where(Organisation.state == state)
    if city:
        s = s.where(Organisation.city == city)
    if q:
        like = f"%{q.strip()}%"
        s = s.where(or_(Organisation.legal_name.ilike(like), Organisation.trade_name.ilike(like), Organisation.code.ilike(like),
                        Organisation.gstin_hash == keyed_hash(gst.clean(q))))
    rows = []
    for o in db.execute(s.order_by(Organisation.legal_name)).scalars():
        users = db.execute(select(func.count()).select_from(User).where(User.org_id == o.id)).scalar()
        rows.append({**org_brief(o), "users": users})
    facets = {
        "states": sorted({r["state"] for r in rows if r["state"]}),
        "cities": sorted({r["city"] for r in rows if r["city"]}),
    }
    return {"rows": rows, "facets": facets}


def company_details(db: Session, o: Organisation) -> dict:
    owner = owner_of(db, o)
    nbfc = db.get(Organisation, o.linked_nbfc_id) if o.linked_nbfc_id else None
    items = db.execute(select(MasterRecord).join(OrgItem, OrgItem.item_id == MasterRecord.id).where(OrgItem.org_id == o.id)).scalars().all()
    docs = db.execute(select(Document).where(Document.org_id == o.id).order_by(Document.doc_type)).scalars().all()
    history = db.execute(select(SignupReview).where(SignupReview.org_id == o.id).order_by(SignupReview.at)).scalars().all()
    by = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({h.by_user for h in history if h.by_user}))).scalars()} if history else {}
    return {
        **org_brief(o),
        "business_type": o.business_type, "registered_address": o.registered_address, "pin": o.pin,
        "main_category": o.main_category, "min_order_qty": jsonable(o.min_order_qty),
        "rbi_reg_no": o.rbi_reg_no, "nbfc_category": o.nbfc_category, "status_reason": o.status_reason,
        "linked_nbfc": {"id": str(nbfc.id), "name": org_name(nbfc)} if nbfc else None,
        "gst_data": o.gst_data, "pan_data": o.pan_data,
        "owner": {"id": str(owner.id), "name": owner.full_name, "phone": owner.phone, "email": owner.email,
                  "status": owner.status.value} if owner else None,
        "items": [{"id": str(i.id), "name": i.name} for i in items],
        "documents": [{"id": str(d.id), "type": d.doc_type, "status": d.status, "expiry_date": jsonable(d.expiry_date),
                       "version": d.current_version} for d in docs],
        "history": [{"action": h.action, "round": h.round, "reason": h.reason, "note": h.note,
                     "by": by.get(h.by_user), "at": jsonable(h.at)} for h in history],
        "approved_at": jsonable(o.approved_at),
    }


@router.get("/orgs/{org_id}")
def org_detail(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    return company_details(db, o)


@router.get("/orgs/{org_id}/warehouses")
def org_warehouses(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    out = []
    for w in db.execute(select(Warehouse).where(Warehouse.org_id == o.id).order_by(Warehouse.name)).scalars():
        users = db.execute(select(User).join(WarehouseUser, WarehouseUser.user_id == User.id).where(WarehouseUser.warehouse_id == w.id)).scalars().all()
        out.append({"id": str(w.id), "name": w.name, "address": w.address, "city": w.city, "state": w.state,
                    "gstin": mask_tail(w.gstin_last4, 15), "status": w.status,
                    "users": [{"id": str(u.id), "name": u.full_name} for u in users]})
    team = []
    for u in db.execute(select(User).where(User.org_id == o.id).order_by(User.full_name)).scalars():
        roles = [ur.role.name for ur in db.execute(select(UserRole).where(UserRole.user_id == u.id)).scalars()]
        logins = db.execute(select(AuditEvent).where(AuditEvent.actor_user_id == u.id, AuditEvent.action == "auth.login")
                            .order_by(AuditEvent.seq.desc()).limit(5)).scalars().all()
        team.append({"id": str(u.id), "name": u.full_name, "phone": u.phone, "roles": roles, "status": u.status.value,
                     "last_login_at": jsonable(u.last_login_at),
                     "sign_ins": [{"at": jsonable(e.occurred_at), "outcome": e.outcome.value,
                                   "channel": (e.meta or {}).get("channel")} for e in logins]})
    return {"warehouses": out, "team": team}


def _item_names(db: Session, ids) -> dict:
    ids = set(ids)
    return {m.id: m.name for m in db.execute(select(MasterRecord).where(MasterRecord.id.in_(ids))).scalars()} if ids else {}


@router.get("/orgs/{org_id}/stock")
def org_stock(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    lines = db.execute(select(StockLine).where(StockLine.org_id == o.id)).scalars().all()
    wh = {w.id: w for w in db.execute(select(Warehouse).where(Warehouse.org_id == o.id)).scalars()}
    names = _item_names(db, [s.item_id for s in lines])
    users = {u.id: u.full_name for u in db.execute(select(User).where(User.org_id == o.id)).scalars()}
    return [{"id": str(s.id), "item": names.get(s.item_id), "warehouse": wh[s.warehouse_id].name, "city": wh[s.warehouse_id].city,
             "qty_mt": jsonable(s.qty_mt), "rate": jsonable(s.rate), "show_price": s.show_price, "status": s.status,
             "updated_at": jsonable(s.updated_at), "updated_by": users.get(s.updated_by)}
            for s in sorted(lines, key=lambda s: (names.get(s.item_id) or "", wh[s.warehouse_id].name))]


@router.get("/orgs/{org_id}/price-history")
def org_price_history(org_id: uuid.UUID, frm: str | None = None, to: str | None = None,
                      p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    start, end = period(frm, to, 90)
    rows = db.execute(select(RateHistory).where(RateHistory.org_id == o.id, RateHistory.recorded_at >= start,
                                                RateHistory.recorded_at < end).order_by(RateHistory.recorded_at)).scalars().all()
    names = _item_names(db, [r.item_id for r in rows])
    wh = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.org_id == o.id)).scalars()}
    series: dict[str, dict] = {}
    for r in rows:
        key = f"{names.get(r.item_id)} · {wh.get(r.warehouse_id)}"
        s = series.setdefault(key, {"item": names.get(r.item_id), "warehouse": wh.get(r.warehouse_id), "points": []})
        s["points"].append({"at": jsonable(r.recorded_at), "rate": jsonable(r.rate), "qty_mt": jsonable(r.qty_mt)})
    ever = db.execute(select(RateHistory.item_id, func.max(RateHistory.recorded_at)).where(RateHistory.org_id == o.id)
                      .group_by(RateHistory.item_id)).all()
    past = _item_names(db, [i for i, _ in ever])
    return {"series": list(series.values()),
            "past_products": [{"item": past.get(i), "last_seen": jsonable(t)} for i, t in sorted(ever, key=lambda x: past.get(x[0]) or "")]}


@router.get("/orgs/{org_id}/requirements")
def org_requirements(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    if o.org_type == OrgType.buyer:
        reqs = db.execute(select(Requirement).where(Requirement.buyer_org_id == o.id).order_by(Requirement.created_at.desc())).scalars().all()
    else:
        quoted = select(Quote.requirement_id).where(Quote.stockist_org_id == o.id)
        reqs = db.execute(select(Requirement).where(or_(Requirement.id.in_(quoted), Requirement.target_org_id == o.id))
                          .order_by(Requirement.created_at.desc())).scalars().all()
    names = _item_names(db, [r.item_id for r in reqs])
    out = []
    for r in reqs:
        qs = db.execute(select(Quote).where(Quote.requirement_id == r.id, Quote.side == "stockist", Quote.action == "quote")
                        .order_by(Quote.created_at)).scalars().all()
        mine = [q for q in qs if q.stockist_org_id == o.id]
        first = (mine or qs)[0].created_at if (mine or qs) else None
        out.append({"ref": r.ref, "kind": r.kind, "item": names.get(r.item_id), "qty_mt": jsonable(r.qty_mt), "city": r.city,
                    "status": r.status, "created_at": jsonable(r.created_at), "notified": r.notified_count,
                    "quotes": len(qs), "response_minutes": int((first - r.created_at).total_seconds() // 60) if first else None})
    return out


@router.get("/orgs/{org_id}/negotiations")
def org_negotiations(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    col = Quote.buyer_org_id if o.org_type == OrgType.buyer else Quote.stockist_org_id
    qs = db.execute(select(Quote).where(col == o.id).order_by(Quote.created_at.desc()).limit(300)).scalars().all()
    orgs_ = {x.id: org_name(x) for x in db.execute(select(Organisation).where(Organisation.id.in_({q.stockist_org_id for q in qs} | {q.buyer_org_id for q in qs}))).scalars()} if qs else {}
    reqs = {r.id: r for r in db.execute(select(Requirement).where(Requirement.id.in_({q.requirement_id for q in qs}))).scalars()} if qs else {}
    names = _item_names(db, [r.item_id for r in reqs.values()])
    return [{"requirement": reqs[q.requirement_id].ref, "item": names.get(reqs[q.requirement_id].item_id),
             "stockist": orgs_.get(q.stockist_org_id), "buyer": orgs_.get(q.buyer_org_id), "side": q.side, "action": q.action,
             "rate": jsonable(q.rate), "qty_mt": jsonable(q.qty_mt), "at": jsonable(q.created_at)} for q in qs]


@router.get("/orgs/{org_id}/deals")
def org_deals(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    deals = db.execute(select(Deal).where(or_(Deal.stockist_org_id == o.id, Deal.buyer_org_id == o.id))
                       .order_by(Deal.agreed_at.desc())).scalars().all()
    orders = {x.deal_id: x for x in db.execute(select(Order).where(Order.deal_id.in_([d.id for d in deals]))).scalars()} if deals else {}
    names = _item_names(db, [d.item_id for d in deals])
    return [{"deal_no": d.deal_no, "item": names.get(d.item_id), "qty_mt": jsonable(d.qty_mt), "rate": jsonable(d.rate),
             "value": jsonable(d.value), "status": d.status, "stockist_decision": d.stockist_decision,
             "buyer_decision": d.buyer_decision, "agreed_at": jsonable(d.agreed_at),
             "order_no": orders[d.id].order_no if d.id in orders else None,
             "order_status": orders[d.id].status if d.id in orders else None} for d in deals]


@router.get("/orgs/{org_id}/credit")
def org_credit(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    rows = db.execute(select(CreditProfile).where(CreditProfile.buyer_org_id == o.id)).scalars().all()
    return [{"nbfc": org_name(db.get(Organisation, c.nbfc_org_id)), "status": c.status, "limit": jsonable(c.limit_amount),
             "used": jsonable(c.used_amount), "available": float(c.limit_amount) - float(c.used_amount),
             "emi_status": c.emi_status, "updated_at": jsonable(c.updated_at)} for c in rows]


def matching_buyers(db: Session, criteria: dict) -> list[dict]:
    q = select(Organisation).where(Organisation.org_type == OrgType.buyer, Organisation.status == OrgStatus.active)
    out = []
    states = set(criteria.get("states") or [])
    btypes = set(criteria.get("business_types") or [])
    items = set(criteria.get("items") or [])
    for b in db.execute(q).scalars():
        why = []
        if states and b.state not in states:
            continue
        why.append(f"state {b.state}" if states else "any state")
        if btypes and b.business_type not in btypes:
            continue
        if btypes:
            why.append(f"business type {b.business_type}")
        if items:
            mine = {str(i) for i in db.execute(select(OrgItem.item_id).where(OrgItem.org_id == b.id)).scalars()}
            hit = mine & items
            if not hit:
                continue
            why.append(f"{len(hit)} matching item(s)")
        out.append({"id": str(b.id), "name": org_name(b), "city": b.city, "state": b.state, "why": ", ".join(why)})
    return out


@router.get("/orgs/{org_id}/leads")
def org_leads(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    c = db.get(NbfcCriteria, o.id)
    crit = c.data if c else {}
    return {"criteria": crit, "matches": matching_buyers(db, crit) if o.org_type == OrgType.nbfc else []}


@router.get("/orgs/{org_id}/activity")
def org_activity(org_id: uuid.UUID, p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    o = _org(db, org_id)
    users = {u.id: u.full_name for u in db.execute(select(User).where(User.org_id == o.id)).scalars()}
    ev = db.execute(select(AuditEvent).where(or_(AuditEvent.actor_org_id == o.id, AuditEvent.entity_id == str(o.id)))
                    .order_by(AuditEvent.seq.desc()).limit(200)).scalars().all()
    who = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({e.actor_user_id for e in ev if e.actor_user_id}))).scalars()} if ev else {}
    return [{"at": jsonable(e.occurred_at), "who": users.get(e.actor_user_id) or who.get(e.actor_user_id) or "System",
             "action": e.action, "outcome": e.outcome.value, "reason": e.reason} for e in ev]


class ReasonIn(BaseModel):
    reason: str = Field(max_length=255)


def _set_status(db, p, ctx, o: Organisation, new: OrgStatus, reason: str, action: str):
    old = o.status.value
    o.status, o.status_reason = new, reason
    o.version += 1
    rec(db, p, ctx, action, entity_type="organisation", entity_id=o.id, reason=reason, changes={"status": [old, new.value]})


@router.post("/orgs/{org_id}/suspend")
def suspend_org(org_id: uuid.UUID, body: ReasonIn, p: Principal = Depends(manage("orgs")),
                db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    o = _org(db, org_id)
    if o.status != OrgStatus.active:
        raise bad(409, "not_active", "Only an active company can be suspended.")
    _set_status(db, p, ctx, o, OrgStatus.suspended, need_reason(body.reason, "suspending"), "org.suspend")
    notify_org(db, o.id, "org_suspended", "Your Steel Exchange account is suspended",
               f"Reason: {body.reason}. Orders already running continue. Contact support for help.")
    db.commit()
    return {"status": "suspended"}


@router.post("/orgs/{org_id}/reactivate")
def reactivate_org(org_id: uuid.UUID, body: ReasonIn, p: Principal = Depends(manage("orgs")),
                   db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    o = _org(db, org_id)
    if o.status not in (OrgStatus.suspended, OrgStatus.deactivated):
        raise bad(409, "not_suspended", "Only a suspended or deactivated company can be reactivated.")
    _set_status(db, p, ctx, o, OrgStatus.active, need_reason(body.reason, "reactivating"), "org.reactivate")
    notify_org(db, o.id, "org_reactivated", "Your Steel Exchange account is active again")
    db.commit()
    return {"status": "active"}


@router.post("/orgs/{org_id}/deactivate")
def deactivate_org(org_id: uuid.UUID, body: ReasonIn, p: Principal = Depends(manage("orgs")),
                   db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Soft deactivation. The company and its history are never deleted."""
    o = _org(db, org_id)
    if o.status == OrgStatus.deactivated:
        raise bad(409, "already", "This company is already deactivated.")
    _set_status(db, p, ctx, o, OrgStatus.deactivated, need_reason(body.reason, "deactivating"), "org.deactivate")
    db.commit()
    return {"status": "deactivated"}


class SendBackIn(BaseModel):
    fields: list[str] = Field(default_factory=list)
    note: str = Field(max_length=2000)


@router.post("/orgs/{org_id}/send-back")
def send_back(org_id: uuid.UUID, body: SendBackIn, p: Principal = Depends(manage("orgs")),
              db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """D6: admins never edit company data. They send it back to the owner with what to fix."""
    o = _org(db, org_id)
    note = need_reason(body.note, "sending back")
    rec(db, p, ctx, "org.send_back", entity_type="organisation", entity_id=o.id, reason=note, meta={"fields": body.fields})
    db.add(SignupReview(org_id=o.id, round=_round(db, o.id), action="sent_back", note=note,
                        checks={"fields": body.fields}, by_user=p.user.id))
    notify_org(db, o.id, "org_send_back", "Please correct your company details",
               f"{note}" + (f" Fields: {', '.join(body.fields)}." if body.fields else ""))
    db.commit()
    return {"message": "Sent to the owner to correct."}


class LinkNbfcIn(BaseModel):
    nbfc_id: uuid.UUID
    reason: str = Field(max_length=255)


@router.post("/orgs/{org_id}/link-nbfc")
def link_nbfc(org_id: uuid.UUID, body: LinkNbfcIn, p: Principal = Depends(manage("orgs")),
              db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    o = _org(db, org_id)
    if o.org_type != OrgType.buyer:
        raise bad(422, "not_buyer", "Only buyers are linked to an NBFC.")
    n = db.get(Organisation, body.nbfc_id)
    if not n or n.org_type != OrgType.nbfc or n.status != OrgStatus.active:
        raise bad(422, "bad_nbfc", "Choose an active NBFC.")
    old = str(o.linked_nbfc_id) if o.linked_nbfc_id else None
    o.linked_nbfc_id = n.id
    rec(db, p, ctx, "org.link_nbfc", entity_type="organisation", entity_id=o.id, reason=need_reason(body.reason),
        changes={"linked_nbfc_id": [old, str(n.id)]})
    db.commit()
    return {"linked_nbfc": org_name(n)}


class RevealIn(BaseModel):
    field: str
    purpose: str = Field(max_length=255)


@router.post("/orgs/{org_id}/reveal")
def reveal(org_id: uuid.UUID, body: RevealIn, p: Principal = Depends(view("orgs")),
           db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Restricted data is masked by default. Every reveal is logged with its purpose (never the value)."""
    o = _org(db, org_id)
    if body.field not in ("gstin", "pan"):
        raise bad(422, "bad_field", "Only GSTIN or PAN can be revealed.")
    purpose = need_reason(body.purpose, "viewing this number")
    enc = o.gstin_enc if body.field == "gstin" else o.pan_enc
    rec(db, p, ctx, "restricted.view", entity_type="organisation", entity_id=o.id, reason=purpose, meta={"field": body.field})
    db.commit()
    return {"value": decrypt(enc) if enc else None}


# ================================================================ add company (admin onboarding)

class LookupIn(BaseModel):
    gstin: str = Field(max_length=20)
    pan: str | None = Field(default=None, max_length=12)
    legal_name: str | None = Field(default=None, max_length=200)


@router.post("/orgs/lookup")
def lookup(body: LookupIn, p: Principal = Depends(manage("orgs")), db: Session = Depends(get_db)):
    """GSTIN → GST details; PAN → PAN details; plus format, match and duplicate checks."""
    g = gst.clean(body.gstin)
    problems = gst.gstin_problems(g)
    if problems:
        raise bad(422, "invalid_gstin", problems[0])
    pan = gst.clean(body.pan) or g[2:12]
    if gst.pan_problems(pan):
        raise bad(422, "invalid_pan", gst.pan_problems(pan)[0])
    prov = gst.get_provider()
    gd, pd = prov.gst(g), prov.pan(pan)
    dupes = [{"name": org_name(o), "status": o.status.value, "by": "GSTIN"} for o in db.execute(
        select(Organisation).where(Organisation.gstin_hash == keyed_hash(g), Organisation.status != OrgStatus.rejected)).scalars()]
    dupes += [{"name": org_name(o), "status": o.status.value, "by": "PAN"} for o in db.execute(
        select(Organisation).where(Organisation.pan_hash == keyed_hash(pan), Organisation.status != OrgStatus.rejected)).scalars()]
    return {"gst": gd, "pan": pd, "provider": prov.name, "pan_matches_gstin": gst.pan_matches_gstin(pan, g),
            "duplicates": dupes, "state": gd.get("state")}


class OwnerIn(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    designation: str | None = Field(default=None, max_length=80)
    mobile: str = Field(max_length=20)
    email: str | None = Field(default=None, max_length=254)


class WarehouseIn(BaseModel):
    name: str = Field(max_length=120)
    address: str = Field(max_length=500)
    city: str = Field(max_length=80)
    state: str = Field(max_length=60)
    gstin: str | None = Field(default=None, max_length=20)


class NewCompanyIn(BaseModel):
    org_type: str
    business_type: str | None = Field(default=None, max_length=40)
    legal_name: str = Field(min_length=2, max_length=200)
    trade_name: str | None = Field(default=None, max_length=200)
    gstin: str = Field(max_length=20)
    pan: str = Field(max_length=12)
    registered_address: str = Field(max_length=500)
    city: str = Field(max_length=100)
    state: str = Field(max_length=60)
    pin: str = Field(max_length=6)
    owner: OwnerIn
    warehouses: list[WarehouseIn] = Field(default_factory=list)
    items: list[uuid.UUID] = Field(default_factory=list)
    min_order_qty: float | None = None
    main_category: str | None = Field(default=None, max_length=80)
    linked_nbfc_id: uuid.UUID | None = None
    rbi_reg_no: str | None = Field(default=None, max_length=40)
    nbfc_category: str | None = Field(default=None, max_length=60)
    criteria: dict | None = None


def create_company(db: Session, body: NewCompanyIn, actor: User | None, source: str) -> tuple[Organisation, User, str | None]:
    """Shared by admin onboarding, bulk add and (later) self sign-up. Caller audits and commits."""
    if body.org_type not in ("stockist", "buyer", "nbfc"):
        raise bad(422, "bad_type", "Choose stockist, buyer or NBFC.")
    g, pan = gst.clean(body.gstin), gst.clean(body.pan)
    errors = gst.gstin_problems(g) + gst.pan_problems(pan)
    if not errors and not gst.pan_matches_gstin(pan, g):
        errors.append("PAN must match characters 3–12 of the GSTIN.")
    if not gst.PIN_RE.match(body.pin or ""):
        errors.append("PIN code must be 6 digits.")
    phone = normalise_phone(body.owner.mobile)
    if not phone:
        errors.append("Owner mobile must be a 10-digit Indian number.")
    if body.org_type == "nbfc" and not (body.owner.email and "@" in body.owner.email):
        errors.append("NBFC contacts sign in with email: add the contact's work email.")
    if body.org_type == "buyer" and body.linked_nbfc_id:
        n = db.get(Organisation, body.linked_nbfc_id)
        if not n or n.org_type != OrgType.nbfc:
            errors.append("Choose a valid NBFC.")
    if db.execute(select(Organisation).where(func.lower(Organisation.legal_name) == body.legal_name.strip().lower(),
                                             Organisation.status != OrgStatus.rejected)).scalar():
        errors.append("A company with this legal name already exists.")
    if not errors:
        if db.execute(select(Organisation).where(Organisation.gstin_hash == keyed_hash(g), Organisation.status != OrgStatus.rejected)).scalar():
            errors.append("A company with this GSTIN already exists.")
        if phone and db.execute(select(User).where(User.phone == phone)).scalar():
            errors.append("This mobile number already belongs to a Steel Exchange user.")
        email = (body.owner.email or "").strip().lower() or None
        if email and db.execute(select(User).where(User.email == email)).scalar():
            errors.append("This email already belongs to a Steel Exchange user.")
    if errors:
        raise bad(422, "invalid_company", " ".join(errors), problems=errors)

    prov = gst.get_provider()
    gd, pd = prov.gst(g), prov.pan(pan)
    if gd.get("source") == "test":  # test provider has no real register: echo the entered names
        gd["legal_name"], gd["trade_name"] = body.legal_name, body.trade_name or body.legal_name
        if g.endswith("N"):
            gd["legal_name"] = body.legal_name + " Traders"  # demo a name mismatch
        pd["name"] = body.legal_name
    count = db.execute(select(func.count()).select_from(Organisation).where(Organisation.org_type == OrgType(body.org_type))).scalar()
    now = utcnow()
    org = Organisation(
        code=f"{PREFIX[body.org_type]}-{count + 1:04d}", legal_name=body.legal_name.strip(), trade_name=body.trade_name,
        org_type=OrgType(body.org_type), city=body.city, state=body.state, pin=body.pin, business_type=body.business_type,
        registered_address=body.registered_address, gstin_enc=encrypt(g), gstin_hash=keyed_hash(g), gstin_last4=g[-4:],
        pan_enc=encrypt(pan), pan_hash=keyed_hash(pan), pan_last4=pan[-4:], gst_data=gd, pan_data=pd, source=source,
        main_category=body.main_category, min_order_qty=body.min_order_qty,
        linked_nbfc_id=body.linked_nbfc_id if body.org_type == "buyer" else None,
        rbi_reg_no=body.rbi_reg_no, nbfc_category=body.nbfc_category, submitted_at=now,
        status=OrgStatus.active if body.org_type == "nbfc" else OrgStatus.pending_verification,
        approved_at=now if body.org_type == "nbfc" else None, approved_by=actor.id if (actor and body.org_type == "nbfc") else None,
        created_by=actor.id if actor else None,
    )
    db.add(org)
    db.flush()
    role = db.execute(select(Role).where(Role.code == OWNER_ROLE[body.org_type])).scalar()
    is_nbfc = body.org_type == "nbfc"
    owner = User(org_id=org.id, full_name=body.owner.name.strip(), phone=phone,
                 email=(body.owner.email or "").strip().lower() or None,
                 login_method=LoginMethod.password_mfa if is_nbfc else LoginMethod.otp,
                 login_channel=LoginChannel(role.login_channel) if role.login_channel in ("web", "app", "both") else LoginChannel.web,
                 status=UserStatus.invited, created_by=actor.id if actor else None)
    db.add(owner)
    db.flush()
    db.add(UserRole(user_id=owner.id, role_id=role.id, granted_by=actor.id if actor else None,
                    reason=f"Company owner ({source} onboarding)"))
    invite = None
    if is_nbfc:
        invite = new_token()
        db.add(ActionToken(user_id=owner.id, purpose=TokenPurpose.invite, token_hash=sha256(invite),
                           expires_at=now + timedelta(hours=72)))
        db.add(NbfcCriteria(nbfc_org_id=org.id, data=body.criteria or {}))
    for w in body.warehouses:
        wg = gst.clean(w.gstin) if w.gstin else None
        if wg and (gst.gstin_problems(wg) or wg[2:12] != pan):
            raise bad(422, "bad_warehouse_gstin", f"Warehouse {w.name}: its GSTIN must belong to the company's PAN.")
        db.add(Warehouse(org_id=org.id, name=w.name, address=w.address, city=w.city, state=w.state,
                         gstin_enc=encrypt(wg) if wg else None, gstin_last4=wg[-4:] if wg else None))
    if body.org_type in ("stockist", "buyer"):
        valid = set(db.execute(select(MasterRecord.id).where(MasterRecord.kind == "item", MasterRecord.id.in_(body.items))).scalars()) if body.items else set()
        for item_id in valid:
            db.add(OrgItem(org_id=org.id, item_id=item_id))
    db.add(SignupReview(org_id=org.id, round=1, action="submitted", note=f"Added by {source}",
                        by_user=actor.id if actor else None))
    return org, owner, invite


@router.post("/orgs")
def add_company(body: NewCompanyIn, p: Principal = Depends(manage("orgs")),
                db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    org, owner, invite = create_company(db, body, p.user, "admin")
    rec(db, p, ctx, "org.create", entity_type="organisation", entity_id=org.id,
        meta={"type": body.org_type, "source": "admin", "owner_user": str(owner.id)})
    if body.org_type != "nbfc":
        notify_org(db, org.id, "invite", "You've been added to Steel Exchange",
                   "Sign in with your mobile number to confirm it with a one-time code.", channels=("sms", "whatsapp"))
    db.commit()
    from app.config import get_settings

    out = {"id": str(org.id), "code": org.code, "status": org.status.value}
    if invite and get_settings().dev_tools:
        out["dev_invite_url"] = f"{get_settings().web_base_url}/invite/{invite}"
    return out


# ---------------------------------------------------------------- bulk add from Excel

BULK_COLUMNS = ["type (stockist/buyer)", "legal name", "trade name", "GSTIN", "owner name", "owner mobile",
                "owner email", "city", "PIN"]


@router.get("/orgs/bulk/template")
def bulk_template(p: Principal = Depends(manage("orgs")), db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    return export(db, p, ctx, "bulk-add-template", BULK_COLUMNS,
                  [["stockist", "Shree Ganesh Steel", "Ganesh Steel", "27AAACG1234K1Z5", "Ramesh Patil", "9811122233", "", "Mumbai", "400009"]], "xlsx")


@router.post("/orgs/bulk")
async def bulk_add(file: UploadFile = File(...), dry_run: bool = Form(False), p: Principal = Depends(manage("orgs")),
                   db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    from openpyxl import load_workbook

    data = await file.read()
    if len(data) > 5 * 1024 * 1024:
        raise bad(422, "too_big", "Upload a sheet of 5 MB or less.")
    try:
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
    except Exception:
        raise bad(422, "bad_file", "Upload the Excel template (.xlsx).")
    results, created = [], 0
    for n, cells in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not cells or not any(cells):
            continue
        vals = [str(c).strip() if c is not None else "" for c in list(cells) + [None] * 9][:9]
        typ, legal, trade, gstin, oname, mobile, email, city, pin = vals
        g = gst.clean(gstin)
        try:
            gd = gst.get_provider().gst(g) if not gst.gstin_problems(g) else {}
            body = NewCompanyIn(org_type=typ.lower(), legal_name=legal, trade_name=trade or None, gstin=g, pan=g[2:12],
                                registered_address=gd.get("principal_place") or city, city=city, state=gd.get("state") or "",
                                pin=pin, owner=OwnerIn(name=oname or "Owner", mobile=mobile, email=email or None))
            if body.org_type == "nbfc":
                raise bad(422, "nbfc_bulk", "Add NBFCs one at a time.")
            sp = db.begin_nested()
            try:
                org, owner, _ = create_company(db, body, p.user, "bulk")
                db.flush()
            except Exception:
                sp.rollback()
                raise
            if dry_run:
                sp.rollback()
                results.append({"row": n, "ok": True, "message": f"Ready: {legal}"})
            else:
                sp.commit()
                created += 1
                results.append({"row": n, "ok": True, "message": f"Created {org.code} ({legal}), waiting for approval", "id": str(org.id)})
        except Exception as e:  # noqa: BLE001 — report every row's problem
            detail = getattr(e, "detail", None)
            results.append({"row": n, "ok": False, "message": detail["message"] if isinstance(detail, dict) else str(e)[:200]})
    rec(db, p, ctx, "org.bulk_add", entity_type="organisation", meta={"rows": len(results), "created": created, "dry_run": dry_run})
    db.commit()
    return {"created": created, "results": results}


@router.get("/nbfcs")
def nbfc_list(p: Principal = Depends(view("orgs")), db: Session = Depends(get_db)):
    return [{"id": str(o.id), "name": org_name(o)} for o in db.execute(
        select(Organisation).where(Organisation.org_type == OrgType.nbfc, Organisation.status == OrgStatus.active)).scalars()]


_ = (permissions, AuthSession, row)
