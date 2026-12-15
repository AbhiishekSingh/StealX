"""Features every company user has (FINAL_MODULES_FEATURES §1): company profile with documents, my activity,
help & support. Profile changes go through Steel Exchange support and are re-verified (spec §1, D6): a company
can't edit its own verified details, it asks, and support applies the change after checking it.
"""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, storage
from app.admin_common import alert_supers, bad, mask_tail, need_reason, notify, rec
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx, current_principal
from app.models import AuditEvent, AuditOutcome, OrgType, User, UserStatus
from app.models_admin import Document, DocumentVersion, MasterRecord, OrgItem, SupportMessage, SupportTicket, Warehouse
from app.security import utcnow
from app.stockist_common import iso, not_found

router = APIRouter(prefix="/api/v1/company", tags=["company: profile, activity, support"])

KINDS = {"question": "Question", "problem": "Something isn't working", "profile_change": "Change my company details"}


def member(*codes: str):
    """A company user (stockist or buyer side, pending companies included) holding any of `codes`."""

    def checker(p: Principal = Depends(current_principal), ctx: ClientCtx = Depends(client_ctx)) -> Principal:
        if p.user.org.org_type not in (OrgType.stockist, OrgType.buyer) or not any(p.perms.has(c) for c in codes):
            from app.db import SessionLocal

            with SessionLocal() as s:
                audit.record(s, "access.denied", outcome=AuditOutcome.denied, actor_user_id=p.user.id, actor_org_id=p.user.org_id,
                             reason=f"needs one of {', '.join(codes)}", ip=ctx.ip, user_agent=ctx.user_agent)
                s.commit()
            raise HTTPException(403, detail={"code": "forbidden", "message": "You don't have access to do this."})
        return p

    return checker


VIEW = ("company.view", "onboarding.view_own")
MANAGE = ("company.manage", "onboarding.view_own")


def _doc_types(db: Session, org_type: str) -> list[MasterRecord]:
    return sorted([m for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "document_type", MasterRecord.status == "active")).scalars()
                   if m.data.get("who") in (org_type, "both")], key=lambda m: m.sort)


# ================================================================ profile

@router.get("/profile")
def profile(p: Principal = Depends(member(*VIEW)), db: Session = Depends(get_db)):
    o = p.user.org
    t = o.org_type.value
    gd, pd = o.gst_data or {}, o.pan_data or {}
    docs = {d.doc_type: d for d in db.execute(select(Document).where(Document.org_id == o.id, Document.requested_by_nbfc.is_(None))).scalars()}
    types = _doc_types(db, t)
    items = db.execute(select(MasterRecord).join(OrgItem, OrgItem.item_id == MasterRecord.id).where(OrgItem.org_id == o.id)
                       .order_by(MasterRecord.sort)).scalars().all()
    whs = db.execute(select(Warehouse).where(Warehouse.org_id == o.id).order_by(Warehouse.name)).scalars().all()
    people = db.scalar(select(func.count()).select_from(User).where(User.org_id == o.id, User.status != UserStatus.deactivated))
    pending_change = db.execute(select(SupportTicket).where(SupportTicket.org_id == o.id, SupportTicket.change_status == "requested")).scalar()
    return {
        "company": {"legal_name": o.legal_name, "trade_name": o.trade_name, "type": t, "status": o.status.value, "code": o.code,
                    "business_type": o.business_type, "gstin": mask_tail(o.gstin_last4, 15), "pan": mask_tail(o.pan_last4, 10),
                    "registered_address": o.registered_address, "city": o.city, "state": o.state, "pin": o.pin,
                    "min_order_qty": float(o.min_order_qty) if o.min_order_qty is not None else None,
                    "approved_at": iso(o.approved_at), "submitted_at": iso(o.submitted_at), "source": o.source, "people": people},
        "gst": {k: gd.get(k) for k in ("legal_name", "trade_name", "status", "registration_date", "constitution", "state",
                                       "principal_place", "additional_places", "filing_regular")},
        "pan": {k: pd.get(k) for k in ("name", "type", "status", "people")},
        "addresses": [{"id": str(w.id), "name": w.name, "address": w.address, "city": w.city, "state": w.state,
                       "gstin": mask_tail(w.gstin_last4, 15), "status": w.status} for w in whs],
        "addresses_label": "Warehouses" if t == "stockist" else "Delivery addresses",
        "items": [{"id": str(i.id), "name": i.name} for i in items],
        "items_label": "Items we deal in" if t == "stockist" else "Items we buy",
        "documents": [{"type": m.code, "name": m.name, "mandatory": bool(m.data.get("mandatory")), "expires": bool(m.data.get("expires")),
                       "id": str(docs[m.code].id) if m.code in docs else None,
                       "status": docs[m.code].status if m.code in docs else "missing",
                       "reason": docs[m.code].reason if m.code in docs else None, "note": docs[m.code].note if m.code in docs else None,
                       "expiry_date": docs[m.code].expiry_date.isoformat() if m.code in docs and docs[m.code].expiry_date else None,
                       "version": docs[m.code].current_version if m.code in docs else 0,
                       "updated_at": iso(docs[m.code].updated_at) if m.code in docs else None} for m in types],
        "pending_change": {"id": str(pending_change.id), "ticket_no": pending_change.ticket_no} if pending_change else None,
        "catalogue": [{"id": str(m.id), "name": m.name} for m in db.execute(select(MasterRecord).where(
            MasterRecord.kind == "item", MasterRecord.status == "active").order_by(MasterRecord.sort, MasterRecord.name)).scalars()],
        "can": {"manage": p.perms.has("company.manage") or p.perms.has("onboarding.view_own"), "support": p.perms.has("support.raise")},
    }


@router.post("/documents")
def upload_document(doc_type: str = Form(...), expiry_date: date | None = Form(None), file: UploadFile = File(...),
                    p: Principal = Depends(member(*MANAGE)), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Upload a company document or a new version of one. It goes to Steel Exchange for verification again."""
    from app.routers.admin_config import store_document

    t = next((m for m in _doc_types(db, p.user.org.org_type.value) if m.code == doc_type), None)
    if not t:
        raise bad(422, "bad_doc_type", "Choose one of the documents listed for your company.")
    if t.data.get("expires") and not expiry_date:
        raise bad(422, "expiry_needed", f"{t.name}: enter its expiry date.")
    if expiry_date and expiry_date <= date.today():
        raise bad(422, "already_expired", "This document has already expired. Upload the current one.")
    data = file.file.read()
    d = store_document(db, p.user.org_id, doc_type, data, file.filename or "document", p.user.id, expiry=expiry_date)
    rec(db, p, ctx, "document.upload", entity_type="document", entity_id=str(d.id), meta={"type": doc_type, "version": d.current_version})
    alert_supers(db, f"{p.user.org.legal_name} uploaded {t.name}", "Waiting for verification.", "/admin/documents", kind="document")
    db.commit()
    return {"status": d.status, "version": d.current_version}


@router.get("/documents/{doc_id}/file")
def document_file(doc_id: uuid.UUID, p: Principal = Depends(member(*VIEW)), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    d = db.get(Document, doc_id)
    if not d or d.org_id != p.user.org_id:
        raise not_found(p, ctx, "document", doc_id, d.org_id if d else None)
    v = db.execute(select(DocumentVersion).where(DocumentVersion.document_id == d.id).order_by(DocumentVersion.version.desc())).scalars().first()
    if not v:
        raise bad(404, "not_found", "No file yet.")
    rec(db, p, ctx, "file.download", entity_type="document", entity_id=str(d.id), meta={"version": v.version})
    db.commit()
    return Response(storage.get(v.file_key), media_type=v.mime, headers={"Content-Disposition": f'inline; filename="{v.filename}"'})


# ================================================================ my activity

ACTIVITY_TEXT = {
    "auth.login": "Signed in", "auth.logout": "Signed out", "auth.otp_login": "Signed in", "stock.save": "Updated stock",
    "stock.sold_out": "Marked a line sold out", "rates.bulk": "Changed selling rates", "quote.send": "Sent a quote", "quote.counter": "Countered an offer",
    "quote.accept": "Accepted an offer", "quote.decline": "Declined an offer", "deal.approve": "Approved a deal", "deal.reject": "Rejected a deal",
    "deal.buy_shown": "Bought at a shown price", "enquiry.submit": "Sent an enquiry", "enquiry.draft_saved": "Saved an enquiry draft",
    "enquiry.close": "Closed an enquiry", "order.received": "Confirmed goods received", "order.accept": "Accepted a delivery",
    "order.reduce": "Reduced an order", "dispatch.create": "Recorded a dispatch", "dispute.raise": "Raised a dispute", "dispute.reply": "Replied to a dispute",
    "document.upload": "Uploaded a document", "support.ticket": "Raised a support ticket", "support.reply": "Replied to support",
    "file.download": "Opened a file", "staff.add": "Added a team member", "access.denied": "Tried something without access",
}


@router.get("/activity")
def my_activity(before: int | None = None, p: Principal = Depends(member("company.view", "onboarding.view_own", "support.raise")),
                db: Session = Depends(get_db)):
    """My own actions, newest first, 50 at a time (page with ?before=<seq>)."""
    q = select(AuditEvent).where(AuditEvent.actor_user_id == p.user.id)
    if before:
        q = q.where(AuditEvent.seq < before)
    rows = db.execute(q.order_by(AuditEvent.seq.desc()).limit(50)).scalars().all()
    return {"rows": [{"seq": r.seq, "at": iso(r.occurred_at), "action": r.action, "text": ACTIVITY_TEXT.get(r.action) or r.action.replace(".", " ").replace("_", " ").capitalize(),
                      "outcome": r.outcome.value, "entity": r.entity_type, "reason": r.reason, "ip": r.ip} for r in rows],
            "next": rows[-1].seq if len(rows) == 50 else None}


# ================================================================ help & support

class TicketIn(BaseModel):
    kind: str
    subject: str = Field(min_length=4, max_length=160)
    body: str = Field(min_length=5, max_length=4000)
    change: dict | None = None  # profile_change: {"items": [item ids], "min_order_qty": number, "other": text}


def _ticket(db: Session, p: Principal, ctx: ClientCtx, tid: uuid.UUID) -> SupportTicket:
    t = db.get(SupportTicket, tid)
    if not t or t.org_id != p.user.org_id:
        raise not_found(p, ctx, "support_ticket", tid, t.org_id if t else None)
    return t


def ticket_view(db: Session, t: SupportTicket, with_thread: bool = False) -> dict:
    who = db.get(User, t.raised_by)
    out = {"id": str(t.id), "ticket_no": t.ticket_no, "kind": t.kind, "kind_text": KINDS.get(t.kind, t.kind), "subject": t.subject, "status": t.status,
           "raised_by": who.full_name if who else None, "created_at": iso(t.created_at), "updated_at": iso(t.updated_at),
           "change": t.change, "change_status": t.change_status}
    if with_thread:
        msgs = db.execute(select(SupportMessage).where(SupportMessage.ticket_id == t.id).order_by(SupportMessage.at)).scalars().all()
        people = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({m.by_user for m in msgs if m.by_user}))).scalars()} if msgs else {}
        out["messages"] = [{"side": m.side, "by": "Steel Exchange support" if m.side == "support" else people.get(m.by_user), "body": m.body, "at": iso(m.at)} for m in msgs]
        if t.change:
            names = {str(i.id): i.name for i in db.execute(select(MasterRecord).where(MasterRecord.kind == "item")).scalars()}
            out["change_text"] = change_text(t.change, names)
    return out


def change_text(change: dict, names: dict[str, str]) -> list[str]:
    out = []
    if change.get("items") is not None:
        out.append("Items: " + (", ".join(names.get(i, "?") for i in change["items"]) or "none"))
    if change.get("min_order_qty") is not None:
        out.append(f"Minimum order: {change['min_order_qty']:g} MT")
    if change.get("other"):
        out.append(f"Other: {change['other']}")
    return out


@router.get("/tickets")
def tickets(p: Principal = Depends(member("support.raise")), db: Session = Depends(get_db)):
    rows = db.execute(select(SupportTicket).where(SupportTicket.org_id == p.user.org_id).order_by(SupportTicket.updated_at.desc()).limit(200)).scalars().all()
    return [ticket_view(db, t) for t in rows]


@router.post("/tickets")
def raise_ticket(body: TicketIn, p: Principal = Depends(member("support.raise")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    if body.kind not in KINDS:
        raise bad(422, "bad_kind", "Choose question, problem or a change to company details.")
    change = None
    if body.kind == "profile_change":
        if not (p.perms.has("company.manage") or p.perms.has("onboarding.view_own")):
            raise HTTPException(403, detail={"code": "forbidden", "message": "Only the company owner can ask to change company details."})
        c = body.change or {}
        change = {}
        if c.get("items") is not None:
            ids = [str(i) for i in c["items"]]
            valid = {str(m) for m in db.execute(select(MasterRecord.id).where(MasterRecord.kind == "item", MasterRecord.status == "active",
                                                                              MasterRecord.id.in_([uuid.UUID(i) for i in ids]))).scalars()} if ids else set()
            if len(valid) != len(set(ids)) or not ids:
                raise bad(422, "bad_items", "Choose at least one item from the list.")
            change["items"] = sorted(valid)
        if c.get("min_order_qty") not in (None, ""):
            q = float(c["min_order_qty"])
            if not 0 < q <= 10000:
                raise bad(422, "bad_min_order", "Minimum order must be between 0.1 and 10,000 MT.")
            change["min_order_qty"] = q
        if (c.get("other") or "").strip():
            change["other"] = c["other"].strip()[:1000]
        if not change:
            raise bad(422, "no_change", "Say what should change.")
        if db.execute(select(SupportTicket).where(SupportTicket.org_id == p.user.org_id, SupportTicket.change_status == "requested")).scalar():
            raise bad(409, "change_pending", "A change request is already waiting. Add to that ticket instead.")
    n = db.scalar(select(func.count()).select_from(SupportTicket)) or 0
    t = SupportTicket(ticket_no=f"SUP-{1001 + n}", org_id=p.user.org_id, raised_by=p.user.id, kind=body.kind, subject=body.subject.strip(),
                      status="open", change=change, change_status="requested" if change else None)
    db.add(t)
    db.flush()
    db.add(SupportMessage(ticket_id=t.id, side="company", by_user=p.user.id, body=body.body.strip()))
    rec(db, p, ctx, "support.ticket", entity_type="support_ticket", entity_id=str(t.id), meta={"kind": body.kind, "ticket_no": t.ticket_no})
    alert_supers(db, f"Support {t.ticket_no}: {t.subject}", f"{p.user.org.legal_name} · {KINDS[body.kind]}", f"/admin/support?open={t.id}", kind="support")
    db.commit()
    return ticket_view(db, t)


@router.get("/tickets/{tid}")
def ticket(tid: uuid.UUID, p: Principal = Depends(member("support.raise")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    return ticket_view(db, _ticket(db, p, ctx, tid), with_thread=True)


class ReplyIn(BaseModel):
    body: str = Field(min_length=2, max_length=4000)


@router.post("/tickets/{tid}/reply")
def reply(tid: uuid.UUID, body: ReplyIn, p: Principal = Depends(member("support.raise")), ctx: ClientCtx = Depends(client_ctx),
          db: Session = Depends(get_db)):
    t = _ticket(db, p, ctx, tid)
    if t.status == "closed":
        raise bad(409, "closed", "This ticket is closed. Raise a new one.")
    db.add(SupportMessage(ticket_id=t.id, side="company", by_user=p.user.id, body=body.body.strip()))
    t.status, t.updated_at = "open", utcnow()
    rec(db, p, ctx, "support.reply", entity_type="support_ticket", entity_id=str(t.id))
    alert_supers(db, f"Support {t.ticket_no}: company replied", t.subject, f"/admin/support?open={t.id}", kind="support")
    db.commit()
    return {"status": t.status}


@router.post("/tickets/{tid}/close")
def close(tid: uuid.UUID, p: Principal = Depends(member("support.raise")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    t = _ticket(db, p, ctx, tid)
    t.status, t.updated_at = "closed", utcnow()
    if t.change_status == "requested":
        t.change_status = "withdrawn"
    rec(db, p, ctx, "support.close", entity_type="support_ticket", entity_id=str(t.id))
    db.commit()
    return {"status": t.status}


_ = (need_reason, notify)


# ================================================================ Steel Exchange side (admin panel → Support tickets)
# Rights come from the Companies module: view = read tickets, full = reply and apply profile changes.

from app.admin_common import manage as _manage, view as _view  # noqa: E402
from app.models import Organisation  # noqa: E402

admin = APIRouter(prefix="/api/v1/admin/support", tags=["admin: support tickets"])


@admin.get("/tickets")
def admin_tickets(status: str = "open", p: Principal = Depends(_view("orgs")), db: Session = Depends(get_db)):
    q = select(SupportTicket)
    if status != "all":
        q = q.where(SupportTicket.status == status)
    rows = db.execute(q.order_by(SupportTicket.updated_at.desc()).limit(300)).scalars().all()
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({t.org_id for t in rows}))).scalars()} if rows else {}
    return [{**ticket_view(db, t), "company": orgs[t.org_id].legal_name, "company_id": str(t.org_id), "company_type": orgs[t.org_id].org_type.value}
            for t in rows]


@admin.get("/tickets/{tid}")
def admin_ticket(tid: uuid.UUID, p: Principal = Depends(_view("orgs")), db: Session = Depends(get_db)):
    t = db.get(SupportTicket, tid)
    if not t:
        raise bad(404, "not_found", "Ticket not found.")
    o = db.get(Organisation, t.org_id)
    out = ticket_view(db, t, with_thread=True)
    if t.change:
        names = {str(i.id): i.name for i in db.execute(select(MasterRecord).where(MasterRecord.kind == "item")).scalars()}
        now_items = [str(i) for i in db.execute(select(OrgItem.item_id).where(OrgItem.org_id == o.id)).scalars()]
        out["current_text"] = change_text({"items": now_items if t.change.get("items") is not None else None,
                                           "min_order_qty": float(o.min_order_qty) if t.change.get("min_order_qty") is not None and o.min_order_qty is not None else None}, names)
    out["company"] = {"id": str(o.id), "name": o.legal_name, "type": o.org_type.value, "status": o.status.value, "city": o.city}
    out["can_manage"] = p.perms.has("admin.orgs.manage")
    return out


class AdminReplyIn(BaseModel):
    body: str = Field(min_length=2, max_length=4000)
    status: str = "waiting_company"  # waiting_company | resolved


@admin.post("/tickets/{tid}/reply")
def admin_reply(tid: uuid.UUID, body: AdminReplyIn, p: Principal = Depends(_manage("orgs")), ctx: ClientCtx = Depends(client_ctx),
                db: Session = Depends(get_db)):
    t = db.get(SupportTicket, tid)
    if not t:
        raise bad(404, "not_found", "Ticket not found.")
    if t.status == "closed":
        raise bad(409, "closed", "This ticket is closed.")
    if body.status not in ("waiting_company", "resolved"):
        raise bad(422, "bad_status", "Choose waiting for the company or resolved.")
    db.add(SupportMessage(ticket_id=t.id, side="support", by_user=p.user.id, body=body.body.strip()))
    t.status, t.updated_at = body.status, utcnow()
    rec(db, p, ctx, "support.admin_reply", entity_type="support_ticket", entity_id=str(t.id), meta={"status": body.status})
    link = {"stockist": "/stockist/support", "buyer": "/buyer/support"}
    from app.admin_common import notify_org

    notify_org(db, t.org_id, "support_reply", f"Steel Exchange replied on {t.ticket_no}", t.subject, channels=("in_app",),
               link={k: f"{v}?open={t.id}" for k, v in link.items()}, perm="support.raise")
    db.commit()
    return {"status": t.status}


class DecideIn(BaseModel):
    apply: bool
    reason: str = Field(min_length=3, max_length=255)


@admin.post("/tickets/{tid}/change")
def decide_change(tid: uuid.UUID, body: DecideIn, p: Principal = Depends(_manage("orgs")), ctx: ClientCtx = Depends(client_ctx),
                  db: Session = Depends(get_db)):
    """Apply (after checking) or decline a requested profile change. Items and minimum order are applied here;
    anything under "other" (name, address, GST) is handled by sending the company back to fix, then re-verifying."""
    t = db.get(SupportTicket, tid)
    if not t or t.change_status != "requested":
        raise bad(409, "no_change", "There's no change waiting on this ticket.")
    o = db.get(Organisation, t.org_id)
    reason = need_reason(body.reason)
    changes = {}
    if body.apply:
        c = t.change or {}
        if c.get("items") is not None:
            before = sorted(str(i) for i in db.execute(select(OrgItem.item_id).where(OrgItem.org_id == o.id)).scalars())
            want = set(c["items"])
            for row in db.execute(select(OrgItem).where(OrgItem.org_id == o.id)).scalars():
                if str(row.item_id) not in want:
                    db.delete(row)
            for i in want - set(before):
                db.add(OrgItem(org_id=o.id, item_id=uuid.UUID(i)))
            changes["items"] = [before, sorted(want)]
        if c.get("min_order_qty") is not None:
            changes["min_order_qty"] = [float(o.min_order_qty) if o.min_order_qty is not None else None, c["min_order_qty"]]
            o.min_order_qty = c["min_order_qty"]
        o.version += 1
    t.change_status, t.decided_by, t.decided_at = ("applied" if body.apply else "declined"), p.user.id, utcnow()
    t.status, t.updated_at = "resolved", utcnow()
    db.add(SupportMessage(ticket_id=t.id, side="support", by_user=p.user.id,
                          body=("Change applied. " if body.apply else "Change not made. ") + reason))
    rec(db, p, ctx, "org.profile_change_" + ("applied" if body.apply else "declined"), entity_type="organisation", entity_id=str(o.id),
        reason=reason, changes=changes or None, meta={"ticket": t.ticket_no})
    from app.admin_common import notify_org

    notify_org(db, o.id, "profile_change", f"{t.ticket_no}: company details {'updated' if body.apply else 'not changed'}", reason,
               channels=("in_app",), link={"stockist": "/stockist/profile", "buyer": "/buyer/profile"}, perm="company.view")
    db.commit()
    return {"change_status": t.change_status}


@admin.post("/tickets/{tid}/close")
def admin_close(tid: uuid.UUID, p: Principal = Depends(_manage("orgs")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    t = db.get(SupportTicket, tid)
    if not t:
        raise bad(404, "not_found", "Ticket not found.")
    t.status, t.updated_at = "closed", utcnow()
    rec(db, p, ctx, "support.admin_close", entity_type="support_ticket", entity_id=str(t.id))
    db.commit()
    return {"status": t.status}
