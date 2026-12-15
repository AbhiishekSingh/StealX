"""Company self sign-up (D2, FINAL_MODULES_FEATURES §3.1 and §5.1) and the sign-up status page.

    1. POST /signup/otp/request, /signup/otp/verify      prove the mobile number; get a one-time sign-up token
    2. GET  /signup/options                              business types, states, items (needs the token)
    3. POST /signup/lookup                               GSTIN (+ PAN) → registered details and addresses
    4. POST /signup/submit                               create the company (pending verification), sign the owner in

The company then waits in Sign-up approvals, marked "Self". Until approved it can see its status, upload
documents, reply when Steel Exchange asks for more, and correct and resubmit after a rejection.
GST/PAN come from the configured provider (the test provider until N7 is decided).
"""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, gst, sessions
from app.admin_common import alert_supers, bad
from app.config import get_settings
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx, current_principal
from app.models import AuditOutcome, LoginChannel, OrgStatus, OtpChallenge, User, UserStatus
from app.models_admin import ConsentRecord, MasterRecord, OrgItem, SignupReview, Warehouse
from app.security import consteq, keyed_hash, mask_phone, new_otp, new_token, normalise_phone, sha256, utcnow
from app.sms import get_sms_sender
from app.stockist_common import iso

router = APIRouter(prefix="/api/v1/signup", tags=["company self sign-up"])
TOKEN_MINUTES = 60
TERMS_VERSION = "1.0"


def _err(code: int, key: str, message: str, **extra) -> HTTPException:
    return HTTPException(code, detail={"code": key, "message": message, **extra})


# ================================================================ 1. prove the number

class PhoneIn(BaseModel):
    phone: str = Field(max_length=20)


@router.post("/otp/request")
def otp_request(body: PhoneIn, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    from app.routers.auth import otp_limits

    s = get_settings()
    phone = normalise_phone(body.phone)
    if not phone:
        raise _err(422, "invalid_phone", "Enter a 10-digit Indian mobile number.")
    otp_limits(db, phone, ctx)
    code = new_otp()
    ch = OtpChallenge(phone=phone, user_id=None, purpose="signup", code_hash=keyed_hash(code),
                      expires_at=utcnow() + timedelta(seconds=s.otp_ttl_seconds), ip=ctx.ip)
    db.add(ch)
    db.flush()
    get_sms_sender().send_otp(phone, code)
    audit.record(db, "signup.otp_requested", entity_type="otp_challenge", entity_id=ch.id, meta={"phone": mask_phone(phone)},
                 ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    out = {"challenge_id": str(ch.id), "phone": mask_phone(phone), "expires_in": s.otp_ttl_seconds, "resend_in": s.otp_resend_seconds}
    if s.otp_dev_mode:
        out["dev_code"] = code
    return out


class VerifyIn(BaseModel):
    challenge_id: uuid.UUID
    code: str = Field(max_length=10)


@router.post("/otp/verify")
def otp_verify(body: VerifyIn, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    s = get_settings()
    now = utcnow()
    ch = db.get(OtpChallenge, body.challenge_id, with_for_update=True)
    if not ch or ch.purpose != "signup" or ch.consumed_at or ch.expires_at <= now:
        raise _err(400, "otp_expired", "This code has expired. Ask for a new one.")
    if ch.attempts >= s.otp_max_attempts:
        raise _err(400, "otp_locked", "Too many wrong codes. Ask for a new one.")
    ch.attempts += 1
    if not consteq(keyed_hash("".join(c for c in body.code if c.isdigit())), ch.code_hash):
        left = s.otp_max_attempts - ch.attempts
        audit.record(db, "signup.otp_failed", outcome=AuditOutcome.failed, entity_type="otp_challenge", entity_id=ch.id, ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
        raise _err(400, "otp_locked" if left <= 0 else "otp_invalid",
                   "Too many wrong codes. Ask for a new one." if left <= 0 else f"That code isn't right. {left} {'try' if left == 1 else 'tries'} left.")
    ch.consumed_at = now
    if db.execute(select(User).where(User.phone == ch.phone)).scalar():  # they proved the number, so this can be said
        db.commit()
        raise _err(409, "already_registered", "This number already has a Steel Exchange account. Sign in instead.")
    token = new_token()
    ch.signup_token_hash = sha256(token)
    db.commit()
    return {"signup_token": token, "phone": mask_phone(ch.phone), "expires_in": TOKEN_MINUTES * 60}


def _verified(db: Session, token: str | None, lock: bool = False) -> OtpChallenge:
    if not token:
        raise _err(401, "signup_token", "Verify your mobile number first.")
    q = select(OtpChallenge).where(OtpChallenge.signup_token_hash == sha256(token), OtpChallenge.purpose == "signup")
    ch = db.execute(q.with_for_update() if lock else q).scalar()
    if not ch or ch.signup_used_at or not ch.consumed_at or ch.consumed_at < utcnow() - timedelta(minutes=TOKEN_MINUTES):
        raise _err(401, "signup_token", "Your sign-up session ended. Verify your mobile number again.")
    return ch


# ================================================================ 2–3. what to choose, GST/PAN lookup

@router.get("/options")
def options(x_signup_token: str | None = Header(default=None), db: Session = Depends(get_db)):
    _verified(db, x_signup_token)

    def kind(k):
        return sorted([m for m in db.execute(select(MasterRecord).where(MasterRecord.kind == k, MasterRecord.status == "active")).scalars()],
                      key=lambda m: (m.sort, m.name))
    cats = {m.code: m.name for m in kind("category")}
    return {"business_types": [m.name for m in kind("business_type")], "states": [m.name for m in kind("state")],
            "items": [{"id": str(m.id), "name": m.name, "category": cats.get(m.data.get("category"), m.data.get("category"))} for m in kind("item")],
            "documents": {t: [{"code": m.code, "name": m.name, "mandatory": bool(m.data.get("mandatory"))}
                              for m in kind("document_type") if m.data.get("who") in (t, "both")] for t in ("stockist", "buyer")},
            "terms_version": TERMS_VERSION}


class LookupIn(BaseModel):
    gstin: str = Field(max_length=20)
    pan: str | None = Field(default=None, max_length=12)
    legal_name: str | None = Field(default=None, max_length=200)
    same_pan_as: str | None = Field(default=None, max_length=20)  # an extra warehouse's GSTIN must share the main PAN


@router.post("/lookup")
def lookup(body: LookupIn, x_signup_token: str | None = Header(default=None), db: Session = Depends(get_db)):
    _verified(db, x_signup_token)
    g = gst.clean(body.gstin)
    problems = gst.gstin_problems(g)
    if problems:
        raise bad(422, "invalid_gstin", problems[0])
    pan = gst.clean(body.pan) or g[2:12]
    if gst.pan_problems(pan):
        raise bad(422, "invalid_pan", gst.pan_problems(pan)[0])
    if body.same_pan_as and gst.clean(body.same_pan_as)[2:12] != g[2:12]:
        raise bad(422, "other_pan", "This GSTIN belongs to a different PAN. Warehouses must be registered to your company's PAN.")
    prov = gst.get_provider()
    gd, pd = prov.gst(g), prov.pan(pan)
    if gd.get("source") == "test" and body.legal_name:
        gd["legal_name"] = gd["trade_name"] = body.legal_name
        pd["name"] = body.legal_name
    from app.models import Organisation

    taken = bool(db.execute(select(Organisation).where(Organisation.gstin_hash == keyed_hash(g), Organisation.status != OrgStatus.rejected)).scalar())
    if taken and not body.same_pan_as:
        raise bad(409, "gstin_registered", "A company with this GSTIN is already on Steel Exchange. If it's yours, ask its owner to add you.")
    if gd.get("status") != "Active":
        raise bad(422, "gst_inactive", f"This GST registration is {str(gd.get('status', 'not active')).lower()}. Only active registrations can sign up.")
    places = [gd.get("principal_place")] + list(gd.get("additional_places") or [])
    return {"gst": gd, "pan": pd, "pan_matches_gstin": gst.pan_matches_gstin(pan, g), "provider": prov.name, "state": gd.get("state"),
            "places": [{"address": a, "state": gd.get("state"), "principal": i == 0} for i, a in enumerate(places) if a]}


# ================================================================ 4. submit

class PlaceIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(min_length=5, max_length=500)
    city: str = Field(min_length=2, max_length=80)
    state: str = Field(min_length=2, max_length=60)
    gstin: str | None = Field(default=None, max_length=20)


class SignupIn(BaseModel):
    org_type: str
    business_type: str | None = Field(default=None, max_length=40)
    legal_name: str = Field(min_length=2, max_length=200)
    trade_name: str | None = Field(default=None, max_length=200)
    gstin: str = Field(max_length=20)
    pan: str | None = Field(default=None, max_length=12)
    registered_address: str = Field(min_length=5, max_length=500)
    city: str = Field(min_length=2, max_length=100)
    state: str = Field(min_length=2, max_length=60)
    pin: str = Field(max_length=6)
    owner_name: str = Field(min_length=2, max_length=150)
    owner_email: str | None = Field(default=None, max_length=254)
    places: list[PlaceIn] = Field(default_factory=list, max_length=50)
    items: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    min_order_qty: float | None = Field(default=None, gt=0, le=10000)
    accept_terms: bool = False


@router.post("/submit")
def submit(body: SignupIn, response: Response, x_signup_token: str | None = Header(default=None), db: Session = Depends(get_db),
           ctx: ClientCtx = Depends(client_ctx)):
    from app.routers.admin_onboarding import NewCompanyIn, OwnerIn, WarehouseIn, create_company

    ch = _verified(db, x_signup_token, lock=True)
    if body.org_type not in ("stockist", "buyer"):
        raise bad(422, "bad_type", "Choose stockist or buyer.")
    if not body.accept_terms:
        raise bad(422, "terms", "Accept the terms and privacy policy to continue.")
    if not body.places:
        raise bad(422, "no_places", "Add at least one " + ("warehouse." if body.org_type == "stockist" else "delivery address."))
    if not body.items:
        raise bad(422, "no_items", "Choose the items you " + ("deal in." if body.org_type == "stockist" else "buy."))
    if body.org_type == "stockist" and not body.min_order_qty:
        raise bad(422, "min_order", "Enter your minimum quantity per order.")
    g = gst.clean(body.gstin)
    company = NewCompanyIn(
        org_type=body.org_type, business_type=body.business_type, legal_name=body.legal_name, trade_name=body.trade_name, gstin=g,
        pan=gst.clean(body.pan) or g[2:12], registered_address=body.registered_address, city=body.city, state=body.state, pin=body.pin,
        owner=OwnerIn(name=body.owner_name, mobile=ch.phone, email=body.owner_email),
        warehouses=[WarehouseIn(name=w.name, address=w.address, city=w.city, state=w.state, gstin=w.gstin or (g if i == 0 else None))
                    for i, w in enumerate(body.places)],
        items=body.items, min_order_qty=body.min_order_qty)
    org, owner, _ = create_company(db, company, None, "self")
    owner.status = UserStatus.active  # the number is already verified
    owner.login_channel = LoginChannel.both  # signed up on the web; the app comes later
    for purpose in ("terms", "privacy_policy"):
        db.add(ConsentRecord(user_id=owner.id, org_id=org.id, purpose=purpose, text_version=TERMS_VERSION, channel=ctx.channel or "web"))
    ch.signup_used_at = utcnow()
    db.flush()
    audit.record(db, "signup.submitted", actor_user_id=owner.id, actor_org_id=org.id, entity_type="organisation", entity_id=org.id,
                 meta={"type": body.org_type, "source": "self", "items": len(body.items), "places": len(body.places)}, ip=ctx.ip, user_agent=ctx.user_agent)
    alert_supers(db, f"New {body.org_type} sign-up: {org.legal_name}", f"{org.city}, {org.state}", f"/admin/signups?open={org.id}", kind="signup")
    issued = sessions.start(db, owner, ctx, method="otp")
    db.commit()
    sessions.set_cookies(response, issued)
    from app.routers.auth import session_body

    return {"org_id": str(org.id), "status": org.status.value, **session_body(db, owner, issued, ctx)}


# ================================================================ status page (pending or rejected company)

def _pending(p: Principal = Depends(current_principal)) -> Principal:
    if not p.perms.has("onboarding.view_own"):
        raise _err(403, "forbidden", "Your company is already approved.")
    return p


@router.get("/status")
def status(p: Principal = Depends(_pending), db: Session = Depends(get_db)):
    o = p.user.org
    rounds = db.execute(select(SignupReview).where(SignupReview.org_id == o.id).order_by(SignupReview.at)).scalars().all()
    ask = next((r for r in reversed(rounds) if r.action in ("more_info", "rejected")), None)
    answered = ask and any(r.at > ask.at and r.action in ("company_reply", "resubmitted") for r in rounds)
    items = db.execute(select(MasterRecord).join(OrgItem, OrgItem.item_id == MasterRecord.id).where(OrgItem.org_id == o.id)).scalars().all()
    return {
        "status": o.status.value, "type": o.org_type.value, "legal_name": o.legal_name, "trade_name": o.trade_name, "business_type": o.business_type,
        "registered_address": o.registered_address, "city": o.city, "state": o.state, "pin": o.pin,
        "min_order_qty": float(o.min_order_qty) if o.min_order_qty is not None else None, "submitted_at": iso(o.submitted_at),
        "items": [{"id": str(i.id), "name": i.name} for i in items],
        "places": [{"name": w.name, "city": w.city, "state": w.state} for w in db.execute(select(Warehouse).where(Warehouse.org_id == o.id)).scalars()],
        "asked": {"action": ask.action, "reason": ask.reason, "note": ask.note, "at": iso(ask.at)} if ask and not answered else None,
        "history": [{"action": r.action, "reason": r.reason, "note": r.note, "at": iso(r.at), "round": r.round} for r in rounds],
        "is_owner": True,
    }


class ReplyIn(BaseModel):
    note: str = Field(min_length=5, max_length=2000)


def _round(db: Session, org_id) -> int:
    return (db.scalar(select(func.max(SignupReview.round)).where(SignupReview.org_id == org_id)) or 0) + 1


@router.post("/reply")
def reply(body: ReplyIn, p: Principal = Depends(_pending), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Answer "Ask for more" (company still pending): the note goes to Steel Exchange with the sign-up."""
    o = p.user.org
    if o.status != OrgStatus.pending_verification:
        raise bad(409, "not_pending", "Use Correct and resubmit instead.")
    db.add(SignupReview(org_id=o.id, round=_round(db, o.id) - 1 or 1, action="company_reply", note=body.note.strip(), by_user=p.user.id))
    audit.record(db, "signup.company_reply", actor_user_id=p.user.id, actor_org_id=o.id, entity_type="organisation", entity_id=o.id,
                 ip=ctx.ip, user_agent=ctx.user_agent)
    alert_supers(db, f"{o.legal_name} answered Steel Exchange", body.note[:200], f"/admin/signups?open={o.id}", kind="signup")
    db.commit()
    return {"ok": True}


class ResubmitIn(BaseModel):
    note: str = Field(min_length=5, max_length=2000)
    legal_name: str | None = Field(default=None, min_length=2, max_length=200)
    trade_name: str | None = Field(default=None, max_length=200)
    business_type: str | None = Field(default=None, max_length=40)
    registered_address: str | None = Field(default=None, min_length=5, max_length=500)
    pin: str | None = Field(default=None, max_length=6)
    items: list[uuid.UUID] | None = None
    min_order_qty: float | None = Field(default=None, gt=0, le=10000)


@router.post("/resubmit")
def resubmit(body: ResubmitIn, p: Principal = Depends(_pending), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """A rejected company corrects its details and submits again; every round is kept. GSTIN and PAN can't change
    (a different registration is a different company)."""
    o = p.user.org
    if o.status != OrgStatus.rejected:
        raise bad(409, "not_rejected", "Only a rejected sign-up can be resubmitted.")
    changes = {}
    for k in ("legal_name", "trade_name", "business_type", "registered_address", "pin"):
        v = getattr(body, k)
        if v is not None and v != getattr(o, k):
            if k == "pin" and not gst.PIN_RE.match(v):
                raise bad(422, "bad_pin", "PIN code must be 6 digits.")
            changes[k] = [getattr(o, k), v]
            setattr(o, k, v)
    if body.min_order_qty is not None and body.min_order_qty != (float(o.min_order_qty) if o.min_order_qty is not None else None):
        changes["min_order_qty"] = [float(o.min_order_qty) if o.min_order_qty is not None else None, body.min_order_qty]
        o.min_order_qty = body.min_order_qty
    if body.items is not None:
        valid = set(db.execute(select(MasterRecord.id).where(MasterRecord.kind == "item", MasterRecord.id.in_(body.items))).scalars())
        if not valid:
            raise bad(422, "no_items", "Choose at least one item.")
        for row in db.execute(select(OrgItem).where(OrgItem.org_id == o.id)).scalars():
            if row.item_id not in valid:
                db.delete(row)
        have = set(db.execute(select(OrgItem.item_id).where(OrgItem.org_id == o.id)).scalars())
        for i in valid - have:
            db.add(OrgItem(org_id=o.id, item_id=i))
        changes["items"] = len(valid)
    o.status, o.status_reason, o.submitted_at, o.version = OrgStatus.pending_verification, None, utcnow(), o.version + 1
    db.add(SignupReview(org_id=o.id, round=_round(db, o.id), action="resubmitted", note=body.note.strip(), by_user=p.user.id))
    audit.record(db, "signup.resubmitted", actor_user_id=p.user.id, actor_org_id=o.id, entity_type="organisation", entity_id=o.id,
                 changes=changes or None, ip=ctx.ip, user_agent=ctx.user_agent)
    alert_supers(db, f"{o.legal_name} resubmitted its sign-up", body.note[:200], f"/admin/signups?open={o.id}", kind="signup")
    for u in db.execute(select(User).where(User.org_id == o.id)).scalars():
        u.perm_version += 1
    db.commit()
    return {"status": o.status.value}
