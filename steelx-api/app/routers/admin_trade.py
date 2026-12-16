"""Negotiations, deals & escalation (§11, §2.9), Orders & payments monitor (§12, §2.10),
Disputes (§13, §2.11), Commission (§14, §2.12). No editing of prices, quantities, orders or payments (D6)."""
import uuid
from collections import Counter
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app import jobs
from app.admin_common import DEALS, bad, dispute_link, export, get_setting, jsonable, manage, need_reason, notify_org, period, rec, view
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx, require
from app.models import Organisation, User
from app.models_admin import (
    Cancellation, CommissionEntry, CommissionInvoice, CommissionRule, Deal, DealApproval, Dispute, DisputeMessage,
    LedgerEntry, MasterRecord, Order, Payment, Quote, Requirement,
)
from app.trade_common import terms_label
from app.security import utcnow

router = APIRouter(prefix="/api/v1/admin", tags=["admin: deals, orders, disputes, commission"])


def _names(db: Session) -> tuple[dict, dict]:
    orgs = {o.id: o.trade_name or o.legal_name for o in db.execute(select(Organisation)).scalars()}
    items = {m.id: m.name for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "item")).scalars()}
    return orgs, items


# ================================================================ negotiations (view only)

@router.get("/negotiations")
def negotiations(q: str | None = None, p: Principal = Depends(view("deals")), db: Session = Depends(get_db)):
    orgs, items = _names(db)
    reqs = db.execute(select(Requirement).order_by(Requirement.created_at.desc()).limit(200)).scalars().all()
    out = []
    for r in reqs:
        qs = db.execute(select(Quote).where(Quote.requirement_id == r.id).order_by(Quote.created_at)).scalars().all()
        if not qs:
            continue
        threads: dict = {}
        for x in qs:
            threads.setdefault(x.stockist_org_id, []).append({"side": x.side, "action": x.action, "rate": jsonable(x.rate),
                                                              "qty_mt": jsonable(x.qty_mt), "at": jsonable(x.created_at),
                                                              "valid_until": jsonable(x.valid_until)})
        row = {"ref": r.ref, "buyer": orgs[r.buyer_org_id], "item": items.get(r.item_id), "qty_mt": jsonable(r.qty_mt),
               "city": r.city, "status": r.status, "created_at": jsonable(r.created_at),
               "threads": [{"stockist": orgs[s], "steps": steps, "last": steps[-1]["action"]} for s, steps in threads.items()]}
        if q and q.lower() not in f"{row['ref']} {row['buyer']} {row['item']}".lower():
            continue
        out.append(row)
    return out


# ================================================================ deals & escalation

def _deal_row(d: Deal, orgs: dict, items: dict, esc_hours: int) -> dict:
    now = utcnow()
    return {"id": str(d.id), "deal_no": d.deal_no, "stockist": orgs[d.stockist_org_id], "buyer": orgs[d.buyer_org_id],
            "item": items.get(d.item_id), "qty_mt": jsonable(d.qty_mt), "rate": jsonable(d.rate), "value": jsonable(d.value),
            "source": d.source, "status": d.status, "stockist_decision": d.stockist_decision, "buyer_decision": d.buyer_decision,
            "agreed_at": jsonable(d.agreed_at), "age_hours": int((now - d.agreed_at).total_seconds() // 3600),
            "reminders_sent": d.reminders_sent, "escalated": bool(d.escalated_at) or (
                d.status == "awaiting_approval" and (now - d.agreed_at) > timedelta(hours=esc_hours))}


@router.get("/deals")
def deals(view_: str = Query(default="all", alias="view"), p: Principal = Depends(view("deals")), db: Session = Depends(get_db)):
    q = select(Deal)
    esc = get_setting(db, "approver_escalate_hours")
    if view_ == "waiting":
        q = q.where(Deal.status == "awaiting_approval")
    elif view_ == "escalated":
        q = q.where(Deal.status == "awaiting_approval", or_(Deal.escalated_at.is_not(None),
                                                            Deal.agreed_at < utcnow() - timedelta(hours=esc)))
    elif view_ in ("approved", "rejected", "cancelled"):
        q = q.where(Deal.status == view_)
    orgs, items = _names(db)
    return [_deal_row(d, orgs, items, esc) for d in db.execute(q.order_by(Deal.agreed_at.desc()).limit(500)).scalars()]


@router.get("/deals/{deal_id}")
def deal_detail(deal_id: uuid.UUID, p: Principal = Depends(view("deals")), db: Session = Depends(get_db)):
    d = db.get(Deal, deal_id)
    if not d:
        raise bad(404, "not_found", "Deal not found.")
    orgs, items = _names(db)
    appr = db.execute(select(DealApproval).where(DealApproval.deal_id == d.id).order_by(DealApproval.at)).scalars().all()
    users = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({a.by_user for a in appr if a.by_user}))).scalars()} if appr else {}
    quotes = db.execute(select(Quote).where(Quote.requirement_id == d.requirement_id, Quote.stockist_org_id == d.stockist_org_id)
                        .order_by(Quote.created_at)).scalars().all() if d.requirement_id else []
    order = db.execute(select(Order).where(Order.deal_id == d.id)).scalar()
    return {**_deal_row(d, orgs, items, get_setting(db, "approver_escalate_hours")), "snapshot": d.snapshot,
            "approvals": [{"side": a.side, "decision": a.decision, "by": users.get(a.by_user), "role": a.role_snapshot,
                           "by_escalation": a.by_escalation, "reason": a.reason, "at": jsonable(a.at)} for a in appr],
            "quotes": [{"side": x.side, "action": x.action, "rate": jsonable(x.rate), "qty_mt": jsonable(x.qty_mt),
                        "at": jsonable(x.created_at)} for x in quotes],
            "order": {"id": str(order.id), "order_no": order.order_no, "status": order.status} if order else None,
            "can_escalate": p.perms.has("deal.escalate_approve")}


@router.post("/deals/{deal_id}/remind")
def deal_remind(deal_id: uuid.UUID, p: Principal = Depends(manage("deals")), db: Session = Depends(get_db),
                ctx: ClientCtx = Depends(client_ctx)):
    d = db.get(Deal, deal_id)
    if not d or d.status != "awaiting_approval":
        raise bad(409, "not_waiting", "This deal isn't waiting for approval.")
    sides = []
    for side, org, dec in (("stockist", d.stockist_org_id, d.stockist_decision), ("buyer", d.buyer_org_id, d.buyer_decision)):
        if dec == "pending":
            notify_org(db, org, "deal_approval_reminder", f"Deal {d.deal_no} is waiting for your approval",
                       "Steel Exchange support sent this reminder.", link=DEALS, perm="deal.approve")
            sides.append(side)
    d.reminders_sent += 1
    d.last_reminder_at = utcnow()
    rec(db, p, ctx, "deal.remind", entity_type="deal", entity_id=d.id, meta={"sides": sides})
    db.commit()
    return {"reminded": sides, "reminders_sent": d.reminders_sent}


class EscalationIn(BaseModel):
    side: str
    decision: str
    reason: str = Field(max_length=255)


def create_order_for(db: Session, d: Deal) -> Order:
    buyer = db.get(Organisation, d.buyer_org_id)
    n = db.execute(select(func.count()).select_from(Order)).scalar() + 1
    o = Order(order_no=f"ORD-{datetime.now().year % 100}-{n:04d}", deal_id=d.id, stockist_org_id=d.stockist_org_id,
              buyer_org_id=d.buyer_org_id, nbfc_org_id=buyer.linked_nbfc_id, value=d.value, status="waiting_nbfc")
    db.add(o)
    return o


@router.post("/deals/{deal_id}/escalation-decision")
def escalation_decision(deal_id: uuid.UUID, body: EscalationIn, p: Principal = Depends(require("deal.escalate_approve")),
                        db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Approve or reject on a silent owner's behalf. The record shows it was done by escalation."""
    d = db.get(Deal, deal_id, with_for_update=True)
    if not d or d.status != "awaiting_approval":
        raise bad(409, "not_waiting", "This deal isn't waiting for approval.")
    esc_h = get_setting(db, "approver_escalate_hours")
    if not d.escalated_at and (utcnow() - d.agreed_at) < timedelta(hours=esc_h):
        raise bad(409, "not_escalated", f"Owners get {esc_h} hours to decide before an admin can step in.")
    if body.side not in ("stockist", "buyer") or body.decision not in ("approved", "rejected"):
        raise bad(422, "bad_input", "Choose a side and approve or reject.")
    if getattr(d, f"{body.side}_decision") != "pending":
        raise bad(409, "already", "That side has already decided.")
    reason = need_reason(body.reason, "deciding on the owner's behalf")
    setattr(d, f"{body.side}_decision", body.decision)
    d.version += 1
    db.add(DealApproval(deal_id=d.id, side=body.side, decision=body.decision, by_user=p.user.id,
                        role_snapshot="System admin (escalation)", by_escalation=True, reason=reason))
    order = None
    if body.decision == "rejected":
        d.status, d.decided_at = "rejected", utcnow()
    elif d.stockist_decision == "approved" and d.buyer_decision == "approved":
        d.status, d.decided_at = "approved", utcnow()
        order = create_order_for(db, d)
    rec(db, p, ctx, "deal.escalate_decision", entity_type="deal", entity_id=d.id, reason=reason,
        meta={"side": body.side, "decision": body.decision}, changes={f"{body.side}_decision": ["pending", body.decision]})
    for org in (d.stockist_org_id, d.buyer_org_id):
        notify_org(db, org, "deal_escalation", f"Deal {d.deal_no}: {body.side} side {body.decision} by Steel Exchange (escalation)", reason,
                   link=DEALS, perm="negotiation.view")
    db.commit()
    return {"status": d.status, "order_no": order.order_no if order else None}


# ================================================================ orders & payments (read only)

PIPELINE = ["awaiting_payment", "waiting_nbfc", "on_hold", "confirmed", "paid", "to_dispatch", "dispatched", "delivered", "accepted", "disputed", "closed", "cancelled"]


@router.get("/orders")
def orders(status: str | None = None, view_: str | None = Query(default=None, alias="view"), p: Principal = Depends(view("orders")),
           db: Session = Depends(get_db)):
    orgs, _ = _names(db)
    counts = Counter(dict(db.execute(select(Order.status, func.count()).group_by(Order.status)).all()))
    q = select(Order)
    now = utcnow()
    if status:
        q = q.where(Order.status == status)
    if view_ == "payments":
        failed = select(Payment.order_id).where(Payment.status == "failed")
        from app.trade_common import latest_pending_ids

        late = select(Payment.order_id).where(Payment.status == "pending", Payment.due_at < now, Payment.source == "nbfc",
                                              Payment.order_id.in_(latest_pending_ids()))
        received = select(Payment.order_id).where(Payment.status == "success")
        overdue_self = and_(Order.payment_mode == "self", Order.pay_due_at < now, Order.status != "cancelled", Order.id.not_in(received))
        q = q.where(or_(Order.id.in_(failed), Order.id.in_(late), overdue_self))
    if view_ == "cancellations":
        q = q.where(Order.id.in_(select(Cancellation.order_id)))
    rows = []
    for o in db.execute(q.order_by(Order.created_at.desc()).limit(500)).scalars():
        pays = db.execute(select(Payment).where(Payment.order_id == o.id).order_by(Payment.attempt)).scalars().all()
        last = pays[-1] if pays else None
        rows.append({"id": str(o.id), "order_no": o.order_no, "stockist": orgs[o.stockist_org_id], "buyer": orgs[o.buyer_org_id],
                     "nbfc": orgs.get(o.nbfc_org_id), "value": jsonable(o.value), "status": o.status,
                     "created_at": jsonable(o.created_at), "hold_reason": o.hold_reason, "payment_mode": o.payment_mode,
                     "pay_terms": terms_label(o.pay_terms, o.credit_days) if o.payment_mode == "self" else "NBFC credit",
                     "pay_due_at": jsonable(o.pay_due_at),
                     "payment": {"status": last.status, "attempts": len(pays),
                                 "late": bool(last.status == "pending" and last.due_at and last.due_at < now)} if last else None})
    return {"pipeline": [{"status": s, "count": counts.get(s, 0)} for s in PIPELINE], "rows": rows}


@router.get("/orders/{order_id}")
def order_detail(order_id: uuid.UUID, p: Principal = Depends(view("orders")), db: Session = Depends(get_db)):
    o = db.get(Order, order_id)
    if not o:
        raise bad(404, "not_found", "Order not found.")
    orgs, items = _names(db)
    d = db.get(Deal, o.deal_id)
    pays = db.execute(select(Payment).where(Payment.order_id == o.id).order_by(Payment.attempt)).scalars().all()
    ledger = db.execute(select(LedgerEntry).where(LedgerEntry.order_id == o.id).order_by(LedgerEntry.at)).scalars().all()
    cancels = db.execute(select(Cancellation).where(Cancellation.order_id == o.id)).scalars().all()
    disputes = db.execute(select(Dispute).where(Dispute.order_id == o.id)).scalars().all()
    timeline = [(k, getattr(o, f)) for k, f in (("Created", "created_at"),
                                                 ("Confirmed by NBFC" if o.payment_mode == "nbfc" else "Approved", "confirmed_at"),
                                                 ("Buyer reported paying", "buyer_paid_at"), ("Paid", "paid_at"),
                                                 ("Dispatched", "dispatched_at"), ("Delivered", "delivered_at"),
                                                 ("Accepted", "accepted_at"), ("Closed", "closed_at")) if getattr(o, f)]
    return {"id": str(o.id), "order_no": o.order_no, "status": o.status, "value": jsonable(o.value),
            "stockist": orgs[o.stockist_org_id], "buyer": orgs[o.buyer_org_id], "nbfc": orgs.get(o.nbfc_org_id),
            "hold_reason": o.hold_reason, "dispatch": o.dispatch, "auto_accepted": o.auto_accepted,
            "delivery_window_ends": jsonable(o.delivery_window_ends), "payment_mode": o.payment_mode,
            "pay_terms": terms_label(o.pay_terms, o.credit_days) if o.payment_mode == "self" else "NBFC credit",
            "pay_due_at": jsonable(o.pay_due_at),
            "deal": {"deal_no": d.deal_no, "item": items.get(d.item_id), "qty_mt": jsonable(d.qty_mt), "rate": jsonable(d.rate),
                     "snapshot": d.snapshot},
            "timeline": [{"label": k, "at": jsonable(v)} for k, v in timeline],
            "payments": [{"attempt": x.attempt, "amount": jsonable(x.amount), "status": x.status, "reference": x.reference,
                          "error": x.error, "due_at": jsonable(x.due_at), "at": jsonable(x.at),
                          "source": x.source, "paid_on": jsonable(x.paid_on)} for x in pays],
            "ledger": [{"entry": x.entry, "org": orgs.get(x.org_id), "direction": x.direction, "amount": jsonable(x.amount),
                        "note": x.note, "at": jsonable(x.at)} for x in ledger],
            "cancellations": [{"requested_side": c.requested_side, "reason": c.reason, "stockist_agreed": c.stockist_agreed,
                               "buyer_agreed": c.buyer_agreed, "status": c.status, "at": jsonable(c.at)} for c in cancels],
            "disputes": [{"id": str(x.id), "dispute_no": x.dispute_no, "status": x.status, "decision": x.decision} for x in disputes]}


# ================================================================ disputes

def _overdue(x: Dispute, limit: int | None) -> bool:
    return bool(limit) and x.status != "decided" and (utcnow() - x.raised_at) > timedelta(hours=limit)


@router.get("/disputes")
def disputes(status: str | None = None, p: Principal = Depends(view("disputes")), db: Session = Depends(get_db)):
    orgs, items = _names(db)
    limit = get_setting(db, "dispute_decision_hours_admin")
    q = select(Dispute)
    if status == "open":
        q = q.where(Dispute.status != "decided")
    elif status:
        q = q.where(Dispute.status == status)
    out = []
    for x in db.execute(q.order_by(Dispute.raised_at.desc())).scalars():
        o = db.get(Order, x.order_id)
        out.append({"id": str(x.id), "dispute_no": x.dispute_no, "kind": x.kind, "status": x.status, "order_no": o.order_no,
                    "stockist": orgs[o.stockist_org_id], "buyer": orgs[o.buyer_org_id], "decision": x.decision,
                    "age_hours": int((utcnow() - x.raised_at).total_seconds() // 3600), "raised_at": jsonable(x.raised_at),
                    "overdue": _overdue(x, limit), "is_correction": bool(x.corrects_id)})
    return {"rows": out, "deadline_hours": limit}


@router.get("/disputes/{dispute_id}")
def dispute_detail(dispute_id: uuid.UUID, p: Principal = Depends(view("disputes")), db: Session = Depends(get_db)):
    x = db.get(Dispute, dispute_id)
    if not x:
        raise bad(404, "not_found", "Dispute not found.")
    orgs, items = _names(db)
    o = db.get(Order, x.order_id)
    d = db.get(Deal, o.deal_id)
    msgs = db.execute(select(DisputeMessage).where(DisputeMessage.dispute_id == x.id).order_by(DisputeMessage.at)).scalars().all()
    users = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({m.by_user for m in msgs if m.by_user} | ({x.decided_by} if x.decided_by else set())))).scalars()}
    corrections = db.execute(select(Dispute).where(Dispute.corrects_id == x.id)).scalars().all()
    return {"id": str(x.id), "dispute_no": x.dispute_no, "kind": x.kind, "status": x.status, "description": x.description,
            "raised_at": jsonable(x.raised_at), "decision": x.decision, "decision_reason": x.decision_reason,
            "decided_by": users.get(x.decided_by), "decided_at": jsonable(x.decided_at),
            "overdue": _overdue(x, get_setting(db, "dispute_decision_hours_admin")),
            "corrects": str(x.corrects_id) if x.corrects_id else None,
            "corrections": [{"id": str(c.id), "dispute_no": c.dispute_no, "decision": c.decision, "reason": c.decision_reason,
                             "at": jsonable(c.decided_at)} for c in corrections],
            "order": {"order_no": o.order_no, "status": o.status, "value": jsonable(o.value), "dispatch": o.dispatch,
                      "delivered_at": jsonable(o.delivered_at)},
            "stockist": orgs[o.stockist_org_id], "buyer": orgs[o.buyer_org_id], "snapshot": d.snapshot,
            "messages": [{"side": m.side, "body": m.body, "evidence": m.evidence or [], "by": users.get(m.by_user),
                          "at": jsonable(m.at)} for m in msgs]}


class AskIn(BaseModel):
    to: str
    message: str = Field(min_length=3, max_length=2000)


@router.post("/disputes/{dispute_id}/ask")
def dispute_ask(dispute_id: uuid.UUID, body: AskIn, p: Principal = Depends(manage("disputes")),
                db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    x = db.get(Dispute, dispute_id)
    if not x or x.status == "decided":
        raise bad(409, "closed", "This dispute is already decided.")
    if body.to not in ("buyer", "stockist", "both"):
        raise bad(422, "bad_party", "Ask the buyer, the stockist or both.")
    o = db.get(Order, x.order_id)
    db.add(DisputeMessage(dispute_id=x.id, side="admin", body=f"[To {body.to}] {body.message}", by_user=p.user.id))
    x.status = "info_requested"
    for side, org in (("buyer", o.buyer_org_id), ("stockist", o.stockist_org_id)):
        if body.to in (side, "both"):
            notify_org(db, org, "dispute_info", f"Dispute {x.dispute_no}: Steel Exchange needs more information", body.message,
                       link=dispute_link(x.id), perm="dispute.respond")
    rec(db, p, ctx, "dispute.ask", entity_type="dispute", entity_id=x.id, meta={"to": body.to})
    db.commit()
    return {"status": x.status}


class DecideDisputeIn(BaseModel):
    decision: str
    reason: str = Field(max_length=2000)


def _apply_decision(db: Session, x: Dispute, o: Order) -> None:
    o.status, o.closed_at = "closed", utcnow()
    if x.decision == "return":
        rule = jobs.rule_at(db, db.get(Deal, o.deal_id).agreed_at)
        if rule and rule.refund_on_return:
            for e in db.execute(select(CommissionEntry).where(CommissionEntry.order_id == o.id, CommissionEntry.kind == "earned")).scalars().all():
                db.add(CommissionEntry(order_id=o.id, deal_id=e.deal_id, payer_org_id=e.payer_org_id, rule_id=e.rule_id, kind="reversal",
                                       base=e.base, rate_used=e.rate_used, amount=-float(e.amount), reverses_id=e.id))


@router.post("/disputes/{dispute_id}/decide")
def dispute_decide(dispute_id: uuid.UUID, body: DecideDisputeIn, p: Principal = Depends(require("dispute.resolve")),
                   db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Replace / Credit / Return with a reason. Final: later corrections are separate linked records."""
    x = db.get(Dispute, dispute_id, with_for_update=True)
    if not x:
        raise bad(404, "not_found", "Dispute not found.")
    if x.status == "decided":
        raise bad(409, "final", "This decision is final. Record a correction instead.")
    if not p.perms.has("admin.disputes.manage"):
        raise bad(403, "forbidden", "You don't have access to do this.")
    if body.decision not in ("replace", "credit", "return"):
        raise bad(422, "bad_decision", "Choose Replace, Credit or Return.")
    reason = need_reason(body.reason, "the decision")
    o = db.get(Order, x.order_id)
    x.status, x.decision, x.decision_reason, x.decided_by, x.decided_at = "decided", body.decision, reason, p.user.id, utcnow()
    _apply_decision(db, x, o)
    rec(db, p, ctx, "dispute.decide", entity_type="dispute", entity_id=x.id, reason=reason, meta={"decision": body.decision})
    for org in (o.buyer_org_id, o.stockist_org_id):
        notify_org(db, org, "dispute_decided", f"Dispute {x.dispute_no} decided: {body.decision}", reason, link=dispute_link(x.id), perm="order.view")
    db.commit()
    return {"status": "decided", "decision": body.decision}


@router.post("/disputes/{dispute_id}/correction")
def dispute_correction(dispute_id: uuid.UUID, body: DecideDisputeIn, p: Principal = Depends(require("dispute.resolve")),
                       db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    x = db.get(Dispute, dispute_id)
    if not x or x.status != "decided":
        raise bad(409, "not_decided", "Only a decided dispute can be corrected.")
    if not p.perms.has("admin.disputes.manage"):
        raise bad(403, "forbidden", "You don't have access to do this.")
    if body.decision not in ("replace", "credit", "return"):
        raise bad(422, "bad_decision", "Choose Replace, Credit or Return.")
    reason = need_reason(body.reason, "the correction")
    n = db.execute(select(func.count()).select_from(Dispute)).scalar() + 1
    c = Dispute(dispute_no=f"{x.dispute_no}-C{n}", order_id=x.order_id, kind=x.kind, status="decided",
                description=f"Correction of {x.dispute_no}", raised_by=p.user.id, decision=body.decision,
                decision_reason=reason, decided_by=p.user.id, decided_at=utcnow(), corrects_id=x.id)
    db.add(c)
    db.flush()
    rec(db, p, ctx, "dispute.correction", entity_type="dispute", entity_id=c.id, reason=reason,
        meta={"corrects": x.dispute_no, "decision": body.decision})
    db.commit()
    return {"id": str(c.id), "dispute_no": c.dispute_no}


# ================================================================ commission

def _rule_row(r: CommissionRule, users: dict) -> dict:
    return {"id": str(r.id), "name": r.name, "payer": r.payer, "buyer_share_pct": jsonable(r.buyer_share_pct),
            "rate_type": r.rate_type, "rate": jsonable(r.rate), "category_overrides": r.category_overrides or {},
            "company_overrides": r.company_overrides or {}, "trigger": r.trigger, "collection": r.collection,
            "refund_on_cancel": r.refund_on_cancel, "refund_on_return": r.refund_on_return, "gst_invoice": r.gst_invoice,
            "gst_rate": jsonable(r.gst_rate), "effective_from": jsonable(r.effective_from), "status": r.status,
            "reason": r.reason, "created_by": users.get(r.created_by), "created_at": jsonable(r.created_at)}


@router.get("/commission/rules")
def commission_rules(p: Principal = Depends(view("commission")), db: Session = Depends(get_db)):
    rules = db.execute(select(CommissionRule).order_by(CommissionRule.effective_from.desc())).scalars().all()
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    current = jobs.rule_at(db, utcnow())
    return {"rules": [_rule_row(r, users) for r in rules], "current_id": str(current.id) if current else None,
            "open_decisions": ["C1 who pays", "C2 rate type", "C3 when earned", "C4 collection", "C5 refunds", "C6 GST invoice"]}


class RuleIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    payer: str
    buyer_share_pct: float = 50
    rate_type: str
    rate: float = Field(ge=0)
    category_overrides: dict[str, float] = Field(default_factory=dict)
    company_overrides: dict[str, float] = Field(default_factory=dict)
    trigger: str
    collection: str
    refund_on_cancel: bool = True
    refund_on_return: bool = True
    gst_invoice: bool = True
    gst_rate: float = 18
    effective_from: datetime | None = None
    reason: str = Field(max_length=255)


@router.post("/commission/rules")
def add_rule(body: RuleIn, p: Principal = Depends(manage("commission")), db: Session = Depends(get_db),
             ctx: ClientCtx = Depends(client_ctx)):
    """Effective-dated: a new rule applies to deals agreed from its start; each deal keeps the rule it used."""
    if body.payer not in ("stockist", "buyer", "both") or body.rate_type not in ("percent", "fixed") \
            or body.trigger not in ("order_confirmed", "delivery_accepted") or body.collection not in ("deduct_nbfc", "invoice_monthly"):
        raise bad(422, "bad_rule", "Check who pays, the rate type, when it's earned and how it's collected.")
    if body.rate_type == "percent" and body.rate > 10:
        raise bad(422, "rate_high", "A percentage commission above 10% looks wrong. Check the rate.")
    if not 0 <= body.buyer_share_pct <= 100:
        raise bad(422, "bad_share", "The buyer's share must be 0–100%.")
    eff = body.effective_from or utcnow()
    if eff.tzinfo is None:
        from datetime import UTC
        eff = eff.replace(tzinfo=UTC)
    r = CommissionRule(**body.model_dump(exclude={"effective_from", "reason"}), effective_from=eff,
                       reason=need_reason(body.reason), created_by=p.user.id)
    db.add(r)
    db.flush()
    rec(db, p, ctx, "commission.rule_add", entity_type="commission_rule", entity_id=r.id, reason=r.reason,
        meta=body.model_dump(mode="json", exclude={"reason"}))
    db.commit()
    return {"id": str(r.id)}


class RetireIn(BaseModel):
    reason: str = Field(max_length=255)


@router.post("/commission/rules/{rule_id}/retire")
def retire_rule(rule_id: uuid.UUID, body: RetireIn, p: Principal = Depends(manage("commission")),
                db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    r = db.get(CommissionRule, rule_id)
    if not r or r.status != "active":
        raise bad(404, "not_found", "No active rule with that id.")
    r.status = "retired"
    rec(db, p, ctx, "commission.rule_retire", entity_type="commission_rule", entity_id=r.id, reason=need_reason(body.reason))
    db.commit()
    return {"status": "retired"}


@router.get("/commission/entries")
def commission_entries(frm: str | None = None, to: str | None = None, p: Principal = Depends(view("commission")),
                       db: Session = Depends(get_db)):
    start, end = period(frm, to, 90)
    orgs, _ = _names(db)
    rows = db.execute(select(CommissionEntry).where(CommissionEntry.at >= start, CommissionEntry.at < end)
                      .order_by(CommissionEntry.at.desc())).scalars().all()
    deals_ = {d.id: d.deal_no for d in db.execute(select(Deal).where(Deal.id.in_({r.deal_id for r in rows}))).scalars()} if rows else {}
    orders_ = {o.id: o.order_no for o in db.execute(select(Order).where(Order.id.in_({r.order_id for r in rows}))).scalars()} if rows else {}
    invs = {i.id: i.invoice_no for i in db.execute(select(CommissionInvoice)).scalars()}
    return [{"deal_no": deals_.get(r.deal_id), "order_no": orders_.get(r.order_id), "payer": orgs.get(r.payer_org_id),
             "kind": r.kind, "base": jsonable(r.base), "rate": jsonable(r.rate_used), "amount": jsonable(r.amount),
             "invoice": invs.get(r.invoice_id), "collected": r.collected, "at": jsonable(r.at)} for r in rows]


@router.get("/commission/summary")
def commission_summary(frm: str | None = None, to: str | None = None, format: str | None = None,
                       p: Principal = Depends(view("commission")), db: Session = Depends(get_db),
                       ctx: ClientCtx = Depends(client_ctx)):
    start, end = period(frm, to, 365)
    orgs, _ = _names(db)
    agg: dict = {}
    for e in db.execute(select(CommissionEntry).where(CommissionEntry.at >= start, CommissionEntry.at < end)).scalars():
        a = agg.setdefault((e.payer_org_id, e.at.strftime("%Y-%m")), {"earned": 0.0, "invoiced": 0.0, "collected": 0.0})
        amt = float(e.amount)
        a["earned"] += amt
        if e.invoice_id:
            a["invoiced"] += amt
        if e.collected:
            a["collected"] += amt
    rows = [{"company": orgs.get(k[0]), "period": k[1], **{x: round(v, 2) for x, v in a.items()},
             "outstanding": round(a["earned"] - a["collected"], 2)} for k, a in sorted(agg.items(), key=lambda kv: (kv[0][1], orgs.get(kv[0][0]) or ""), reverse=True)]
    totals = {x: round(sum(r[x] for r in rows), 2) for x in ("earned", "invoiced", "collected", "outstanding")}
    if format in ("csv", "xlsx"):
        return export(db, p, ctx, "commission", ["Company", "Month", "Earned ₹", "Invoiced ₹", "Collected ₹", "Outstanding ₹"],
                      [[r["company"], r["period"], r["earned"], r["invoiced"], r["collected"], r["outstanding"]] for r in rows], format)
    return {"rows": rows, "totals": totals}


@router.post("/commission/accrue")
def accrue_now(p: Principal = Depends(manage("commission")), db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    run = jobs.run_job("commission_accrue", "manual")
    rec(db, p, ctx, "commission.accrue_run", meta={"run": str(run.id), "result": run.result})
    db.commit()
    return {"status": run.status, "result": run.result, "error": run.error}


class InvoiceGenIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-\d{2}$")


@router.get("/commission/invoices")
def invoices(p: Principal = Depends(view("commission")), db: Session = Depends(get_db)):
    orgs, _ = _names(db)
    return [{"id": str(i.id), "invoice_no": i.invoice_no, "company": orgs.get(i.org_id), "period": i.period,
             "amount": jsonable(i.amount), "gst": jsonable(i.gst_amount), "total": float(i.amount) + float(i.gst_amount),
             "status": i.status, "issued_at": jsonable(i.issued_at), "collected_at": jsonable(i.collected_at),
             "reference": i.collected_ref} for i in db.execute(select(CommissionInvoice).order_by(CommissionInvoice.issued_at.desc())).scalars()]


@router.post("/commission/invoices/generate")
def generate_invoices(body: InvoiceGenIn, p: Principal = Depends(manage("commission")), db: Session = Depends(get_db),
                      ctx: ClientCtx = Depends(client_ctx)):
    """Monthly invoices for rules collected by invoice. GST is added when the rule says to issue GST invoices."""
    y, m = map(int, body.period.split("-"))
    from datetime import UTC
    start = datetime(y, m, 1, tzinfo=UTC)
    end = datetime(y + (m == 12), (m % 12) + 1, 1, tzinfo=UTC)
    entries = db.execute(select(CommissionEntry).where(CommissionEntry.at >= start, CommissionEntry.at < end,
                                                       CommissionEntry.invoice_id.is_(None))).scalars().all()
    rules = {r.id: r for r in db.execute(select(CommissionRule)).scalars()}
    by_org: dict = {}
    for e in entries:
        if rules[e.rule_id].collection == "invoice_monthly":
            by_org.setdefault(e.payer_org_id, []).append(e)
    made = []
    for org_id, es in by_org.items():
        amount = round(sum(float(e.amount) for e in es), 2)
        if amount <= 0:
            continue
        rate = float(rules[es[0].rule_id].gst_rate) if rules[es[0].rule_id].gst_invoice else 0.0
        n = db.execute(select(func.count()).select_from(CommissionInvoice)).scalar() + 1
        inv = CommissionInvoice(invoice_no=f"SX-COM-{body.period.replace('-', '')}-{n:04d}", org_id=org_id, period=body.period,
                                amount=amount, gst_amount=round(amount * rate / 100, 2))
        db.add(inv)
        db.flush()
        for e in es:  # only invoice_id / collected may change on a commission entry (DB trigger)
            db.execute(CommissionEntry.__table__.update().where(CommissionEntry.id == e.id).values(invoice_id=inv.id))
        made.append(inv.invoice_no)
    rec(db, p, ctx, "commission.invoices_generate", meta={"period": body.period, "invoices": made})
    db.commit()
    return {"invoices": made}


class CollectedIn(BaseModel):
    reference: str = Field(min_length=2, max_length=80)


@router.post("/commission/invoices/{invoice_id}/collected")
def invoice_collected(invoice_id: uuid.UUID, body: CollectedIn, p: Principal = Depends(manage("commission")),
                      db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    inv = db.get(CommissionInvoice, invoice_id)
    if not inv or inv.status == "collected":
        raise bad(409, "not_open", "This invoice is already collected.")
    inv.status, inv.collected_at, inv.collected_ref = "collected", utcnow(), body.reference
    db.execute(CommissionEntry.__table__.update().where(CommissionEntry.invoice_id == inv.id).values(collected=True))
    rec(db, p, ctx, "commission.invoice_collected", entity_type="commission_invoice", entity_id=inv.id, meta={"reference": body.reference})
    db.commit()
    return {"status": "collected"}
