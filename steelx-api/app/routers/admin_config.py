"""Document verification (§8, §2.3), Masters (§9, §2.15), Platform settings (§10, §2.14)."""
import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app import storage
from app.admin_common import (
    PROFILE,
    get_setting, jsonable, manage, need_reason, notify_org, rec, set_setting, view, bad,
)
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx
from app.models import AuditEvent, Organisation, User
from app.models_admin import Document, DocumentVersion, MasterRecord, MasterVersion, SettingVersion
from app.security import utcnow
from app.seed_data import SETTINGS

router = APIRouter(prefix="/api/v1/admin", tags=["admin: documents, masters, settings"])


# ================================================================ documents

def _doc_types(db: Session) -> dict[str, MasterRecord]:
    return {m.code: m for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "document_type")).scalars()}


def _doc_row(d: Document, org: Organisation, types: dict, latest: DocumentVersion | None) -> dict:
    t = types.get(d.doc_type)
    days_left = (d.expiry_date - date.today()).days if d.expiry_date else None
    return {"id": str(d.id), "org": {"id": str(org.id), "name": org.trade_name or org.legal_name, "type": org.org_type.value},
            "type": d.doc_type, "type_name": t.name if t else d.doc_type, "mandatory": bool(t and t.data.get("mandatory")),
            "status": d.status, "queue": d.queue, "expiry_date": jsonable(d.expiry_date), "days_left": days_left,
            "version": d.current_version, "uploaded_at": jsonable(latest.uploaded_at if latest else d.created_at),
            "requested_by_nbfc": bool(d.requested_by_nbfc), "reason": d.reason}


@router.get("/documents")
def documents(queue: str = "new", org_id: uuid.UUID | None = None, p: Principal = Depends(view("documents")),
              db: Session = Depends(get_db)):
    q = select(Document)
    today = date.today()
    if queue == "new":
        q = q.where(Document.status == "pending", Document.queue == "new", Document.requested_by_nbfc.is_(None))
    elif queue == "reuploaded":
        q = q.where(Document.status == "pending", Document.queue == "reuploaded")
    elif queue == "expiring":
        q = q.where(Document.status == "approved", Document.expiry_date.is_not(None),
                    Document.expiry_date <= today + timedelta(days=30), Document.expiry_date >= today)
    elif queue == "expired":
        q = q.where(or_(Document.status == "expired", Document.expiry_date < today))
    elif queue == "nbfc":
        q = q.where(Document.requested_by_nbfc.is_not(None))
    if org_id:
        q = q.where(Document.org_id == org_id)
    docs = db.execute(q.order_by(Document.updated_at)).scalars().all()
    types = _doc_types(db)
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({d.org_id for d in docs}))).scalars()} if docs else {}
    latest = {}
    for v in db.execute(select(DocumentVersion).where(DocumentVersion.document_id.in_([d.id for d in docs]))).scalars() if docs else []:
        if v.document_id not in latest or v.version > latest[v.document_id].version:
            latest[v.document_id] = v
    counts = {}
    for key in ("new", "reuploaded", "expiring", "expired", "nbfc"):
        counts[key] = None  # filled by the dashboard; the UI shows the current list length
    return {"rows": [_doc_row(d, orgs[d.org_id], types, latest.get(d.id)) for d in docs], "counts": counts}


@router.get("/documents/{doc_id}")
def document_detail(doc_id: uuid.UUID, p: Principal = Depends(view("documents")), db: Session = Depends(get_db)):
    d = db.get(Document, doc_id)
    if not d:
        raise bad(404, "not_found", "Document not found.")
    org = db.get(Organisation, d.org_id)
    versions = db.execute(select(DocumentVersion).where(DocumentVersion.document_id == d.id)
                          .order_by(DocumentVersion.version.desc())).scalars().all()
    names = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({v.uploaded_by for v in versions if v.uploaded_by} | ({d.reviewed_by} if d.reviewed_by else set())))).scalars()}
    hist = db.execute(select(AuditEvent).where(AuditEvent.entity_type == "document", AuditEvent.entity_id == str(d.id))
                      .order_by(AuditEvent.seq.desc())).scalars().all()
    hnames = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({e.actor_user_id for e in hist if e.actor_user_id}))).scalars()} if hist else {}
    nbfc = db.get(Organisation, d.requested_by_nbfc) if d.requested_by_nbfc else None
    return {**_doc_row(d, org, _doc_types(db), versions[0] if versions else None),
            "note": d.note, "reviewed_by": names.get(d.reviewed_by), "reviewed_at": jsonable(d.reviewed_at),
            "requested_by_nbfc_name": (nbfc.trade_name or nbfc.legal_name) if nbfc else None,
            "reminders_sent": d.reminders_sent or [],
            "versions": [{"version": v.version, "filename": v.filename, "mime": v.mime, "size": v.size, "sha256": v.sha256,
                          "scan": v.scan_status, "uploaded_by": names.get(v.uploaded_by), "uploaded_at": jsonable(v.uploaded_at)}
                         for v in versions],
            "history": [{"at": jsonable(e.occurred_at), "by": hnames.get(e.actor_user_id), "action": e.action,
                         "reason": e.reason} for e in hist]}


@router.get("/documents/{doc_id}/file")
def document_file(doc_id: uuid.UUID, version: int | None = None, download: bool = False,
                  p: Principal = Depends(view("documents")), db: Session = Depends(get_db),
                  ctx: ClientCtx = Depends(client_ctx)):
    d = db.get(Document, doc_id)
    if not d:
        raise bad(404, "not_found", "Document not found.")
    v = db.execute(select(DocumentVersion).where(DocumentVersion.document_id == d.id,
                                                 DocumentVersion.version == (version or d.current_version))).scalar()
    if not v:
        raise bad(404, "not_found", "That version doesn't exist.")
    if v.scan_status != "clean":
        raise bad(409, "not_scanned", "This file hasn't passed the malware scan, so it can't be opened.")
    data = storage.get(v.file_key)
    rec(db, p, ctx, "document.download" if download else "document.preview", entity_type="document", entity_id=d.id,
        meta={"version": v.version, "sha256": v.sha256})
    db.commit()
    disp = "attachment" if download else "inline"
    return Response(data, media_type=v.mime, headers={"Content-Disposition": f'{disp}; filename="{v.filename}"',
                                                      "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


class DocDecision(BaseModel):
    reason: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)
    expiry_date: date | None = None


def _decide(db: Session, d: Document, p: Principal, status: str, reason: str | None, note: str | None) -> str:
    old = d.status
    d.status, d.reason, d.note, d.reviewed_by, d.reviewed_at, d.updated_at = status, reason, note, p.user.id, utcnow(), utcnow()
    return old


@router.post("/documents/{doc_id}/approve")
def doc_approve(doc_id: uuid.UUID, body: DocDecision, p: Principal = Depends(manage("documents")),
                db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    d = db.get(Document, doc_id)
    if not d or d.status not in ("pending", "expired", "reupload"):
        raise bad(409, "not_waiting", "This document isn't waiting for review.")
    t = _doc_types(db).get(d.doc_type)
    current_ok = d.expiry_date is not None and d.expiry_date > date.today()
    if t and t.data.get("expires") and not (body.expiry_date or current_ok):
        raise bad(422, "expiry_needed", f"{t.name} expires: enter its expiry date before approving.")
    if body.expiry_date:
        if body.expiry_date <= date.today():
            raise bad(422, "expired", "That expiry date has already passed.")
        d.expiry_date = body.expiry_date
    old = _decide(db, d, p, "approved", None, body.note)
    d.reminders_sent = []
    rec(db, p, ctx, "document.approve", entity_type="document", entity_id=d.id, changes={"status": [old, "approved"]},
        meta={"type": d.doc_type, "org": str(d.org_id), "version": d.current_version})
    for u in db.execute(select(User).where(User.org_id == d.org_id)).scalars():
        u.perm_version += 1  # lifts any trading pause caused by an expired document
    notify_org(db, d.org_id, "document_approved", f"{t.name if t else d.doc_type} approved", link=PROFILE)
    db.commit()
    return {"status": "approved"}


@router.post("/documents/{doc_id}/reject")
def doc_reject(doc_id: uuid.UUID, body: DocDecision, p: Principal = Depends(manage("documents")),
               db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    d = db.get(Document, doc_id)
    if not d or d.status not in ("pending", "reupload", "approved", "expired"):
        raise bad(409, "not_waiting", "This document can't be rejected now.")
    reason = need_reason(body.reason, "rejecting")
    old = _decide(db, d, p, "rejected", reason, body.note)
    rec(db, p, ctx, "document.reject", entity_type="document", entity_id=d.id, reason=reason, changes={"status": [old, "rejected"]})
    notify_org(db, d.org_id, "document_rejected", "A document was rejected", f"Reason: {reason}. {body.note or ''}", link=PROFILE)
    db.commit()
    return {"status": "rejected"}


@router.post("/documents/{doc_id}/reupload")
def doc_reupload(doc_id: uuid.UUID, body: DocDecision, p: Principal = Depends(manage("documents")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    d = db.get(Document, doc_id)
    if not d:
        raise bad(404, "not_found", "Document not found.")
    note = need_reason(body.note or body.reason, "asking for a new upload")
    old = _decide(db, d, p, "reupload", body.reason, note)
    rec(db, p, ctx, "document.reupload_requested", entity_type="document", entity_id=d.id, reason=note,
        changes={"status": [old, "reupload"]})
    notify_org(db, d.org_id, "document_reupload", "Please upload a document again", note, link=PROFILE)
    db.commit()
    return {"status": "reupload"}


class ExpiryIn(BaseModel):
    expiry_date: date
    reason: str = Field(max_length=255)


@router.post("/documents/{doc_id}/expiry")
def doc_expiry(doc_id: uuid.UUID, body: ExpiryIn, p: Principal = Depends(manage("documents")),
               db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    d = db.get(Document, doc_id)
    if not d:
        raise bad(404, "not_found", "Document not found.")
    old = jsonable(d.expiry_date)
    d.expiry_date, d.updated_at, d.reminders_sent = body.expiry_date, utcnow(), []
    if d.status == "expired" and body.expiry_date > date.today():
        d.status = "approved"
    rec(db, p, ctx, "document.expiry_set", entity_type="document", entity_id=d.id, reason=need_reason(body.reason),
        changes={"expiry_date": [old, body.expiry_date.isoformat()]})
    for u in db.execute(select(User).where(User.org_id == d.org_id)).scalars():
        u.perm_version += 1
    db.commit()
    return {"expiry_date": body.expiry_date.isoformat()}


def store_document(db: Session, org_id: uuid.UUID, doc_type: str, data: bytes, filename: str, by: uuid.UUID | None,
                   expiry: date | None = None, nbfc: uuid.UUID | None = None) -> Document:
    """New document or a new version of an existing one (old versions are kept)."""
    try:
        key, mime, digest = storage.put(data)
    except ValueError as e:
        raise bad(422, "bad_file", str(e))
    d = db.execute(select(Document).where(Document.org_id == org_id, Document.doc_type == doc_type)).scalar()
    if d:
        d.current_version += 1
        d.status, d.queue, d.updated_at = "pending", "reuploaded", utcnow()
        if expiry:
            d.expiry_date = expiry
    else:
        d = Document(org_id=org_id, doc_type=doc_type, status="pending", queue="new", expiry_date=expiry, requested_by_nbfc=nbfc)
        db.add(d)
        db.flush()
    db.add(DocumentVersion(document_id=d.id, version=d.current_version, file_key=key, filename=filename[:255] or "document",
                           mime=mime, size=len(data), sha256=digest, uploaded_by=by))
    db.flush()
    return d


@router.post("/orgs/{org_id}/documents")
async def upload_for_company(org_id: uuid.UUID, doc_type: str = Form(...), expiry_date: date | None = Form(None),
                             file: UploadFile = File(...), p: Principal = Depends(manage("orgs")),
                             db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Admin onboarding step 3: upload what the company has; the rest they upload later."""
    if not db.get(Organisation, org_id):
        raise bad(404, "not_found", "Company not found.")
    if doc_type not in _doc_types(db):
        raise bad(422, "bad_type", "Choose a document type from the master.")
    d = store_document(db, org_id, doc_type, await file.read(), file.filename or "document", p.user.id, expiry_date)
    rec(db, p, ctx, "document.upload", entity_type="document", entity_id=d.id, meta={"type": doc_type, "version": d.current_version})
    db.commit()
    return {"id": str(d.id), "version": d.current_version}


# ================================================================ masters

MASTER_KINDS = {
    "item": ("Item master", [("category", "Category", "master:category"), ("product", "Product", "text"),
                             ("grade", "Grade", "text"), ("size", "Size", "text"), ("form", "Form", "master:form"),
                             ("unit", "Unit", "master:unit")]),
    "category": ("Product categories", [("fields", "Fields this category needs", "list"), ("forms", "Forms", "list")]),
    "manufacturer": ("Manufacturers (brands)", [("short", "Short name", "text")]),
    "form": ("Forms", []),
    "unit": ("Units", []),
    "document_type": ("Document types", [("who", "Who uploads", "choice:stockist,buyer,nbfc,both"),
                                         ("mandatory", "Mandatory", "bool"), ("expires", "Expires", "bool")]),
    "reason": ("Reason lists", [("list", "List", "choice:signup_rejection,document_rejection,dispute_type,cancellation,deal_rejection,product_rejection")]),
    "business_type": ("Business types", []),
    "state": ("States", [("gst_code", "GST state code", "text")]),
    "nbfc_criteria_field": ("NBFC criteria fields", [("type", "Type", "choice:number,range,list,bool"), ("unit", "Unit", "text")]),
}


@router.get("/masters/kinds")
def master_kinds(p: Principal = Depends(view("masters"))):
    return [{"kind": k, "label": v[0], "fields": [{"key": f[0], "label": f[1], "type": f[2]} for f in v[1]]}
            for k, v in MASTER_KINDS.items()]


@router.get("/masters")
def masters(kind: str, include_inactive: bool = True, p: Principal = Depends(view("masters")), db: Session = Depends(get_db)):
    if kind not in MASTER_KINDS:
        raise bad(404, "not_found", "Unknown master.")
    q = select(MasterRecord).where(MasterRecord.kind == kind)
    if not include_inactive:
        q = q.where(MasterRecord.status == "active")
    return [{"id": str(m.id), "code": m.code, "name": m.name, "data": m.data, "status": m.status, "version": m.version,
             "updated_at": jsonable(m.updated_at)} for m in db.execute(q.order_by(MasterRecord.sort, MasterRecord.name)).scalars()]


class MasterIn(BaseModel):
    kind: str | None = None
    code: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    data: dict = Field(default_factory=dict)
    status: str = "active"
    reason: str = Field(max_length=255)


def _item_data(kind: str, data: dict, code: str | None) -> dict:
    """Items carry a specification template, grades and a weight rule. A new item starts from its category's
    defaults; every save is checked so enquiries can't break on a bad template."""
    if kind != "item":
        return data
    from app.item_spec import check_item_data, defaults_for

    if "spec" not in data:
        data = {**data, **defaults_for(data.get("category"), code)}
    problems = check_item_data(data)
    if problems:
        raise bad(422, "bad_item_spec", problems[0], problems=problems)
    return data


@router.post("/masters")
def create_master(body: MasterIn, p: Principal = Depends(manage("masters")), db: Session = Depends(get_db),
                  ctx: ClientCtx = Depends(client_ctx)):
    if body.kind not in MASTER_KINDS:
        raise bad(422, "bad_kind", "Unknown master.")
    reason = need_reason(body.reason)
    code = (body.code or "".join(c if c.isalnum() else "_" for c in body.name.lower()).strip("_"))[:80]
    if db.execute(select(MasterRecord).where(MasterRecord.kind == body.kind, MasterRecord.code == code)).scalar():
        raise bad(409, "duplicate", "An entry with this code already exists.")
    data = _item_data(body.kind, body.data, code)
    m = MasterRecord(kind=body.kind, code=code, name=body.name.strip(), data=data, status="active", updated_by=p.user.id)
    db.add(m)
    db.flush()
    db.add(MasterVersion(record_id=m.id, version=1, name=m.name, data=m.data, status=m.status, changed_by=p.user.id, reason=reason))
    rec(db, p, ctx, "master.create", entity_type="master", entity_id=m.id, reason=reason, meta={"kind": m.kind, "name": m.name})
    db.commit()
    return {"id": str(m.id), "code": code}


@router.put("/masters/{record_id}")
def update_master(record_id: uuid.UUID, body: MasterIn, p: Principal = Depends(manage("masters")),
                  db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Renaming or changing a master never changes past deals: they keep their own snapshot."""
    m = db.get(MasterRecord, record_id)
    if not m:
        raise bad(404, "not_found", "Entry not found.")
    reason = need_reason(body.reason)
    body.data = _item_data(m.kind, body.data, m.code)
    changes = {}
    if body.name.strip() != m.name:
        changes["name"] = [m.name, body.name.strip()]
    if body.data != m.data:
        changes["data"] = [m.data, body.data]
    if body.status in ("active", "inactive") and body.status != m.status:
        changes["status"] = [m.status, body.status]
    if not changes:
        raise bad(409, "no_change", "Nothing changed.")
    m.name, m.data, m.status = body.name.strip(), body.data, body.status
    m.version += 1
    m.updated_at, m.updated_by = utcnow(), p.user.id
    db.add(MasterVersion(record_id=m.id, version=m.version, name=m.name, data=m.data, status=m.status, changed_by=p.user.id, reason=reason))
    rec(db, p, ctx, "master.update", entity_type="master", entity_id=m.id, reason=reason, changes=changes, meta={"kind": m.kind})
    db.commit()
    return {"version": m.version}


@router.get("/masters/{record_id}/versions")
def master_versions(record_id: uuid.UUID, p: Principal = Depends(view("masters")), db: Session = Depends(get_db)):
    rows = db.execute(select(MasterVersion).where(MasterVersion.record_id == record_id).order_by(MasterVersion.version.desc())).scalars().all()
    names = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({r.changed_by for r in rows if r.changed_by}))).scalars()} if rows else {}
    return [{"version": r.version, "name": r.name, "data": r.data, "status": r.status, "by": names.get(r.changed_by),
             "reason": r.reason, "at": jsonable(r.at)} for r in rows]


# ================================================================ platform settings

@router.get("/settings")
def settings(p: Principal = Depends(view("settings")), db: Session = Depends(get_db)):
    latest = {}
    for r in db.execute(select(SettingVersion).order_by(SettingVersion.key, SettingVersion.version)).scalars():
        latest[r.key] = r
    names = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({r.changed_by for r in latest.values() if r.changed_by}))).scalars()} if latest else {}
    out = []
    for key, (label, default, kind, help_, bounds, unit) in SETTINGS.items():
        r = latest.get(key)
        out.append({"key": key, "label": label, "kind": kind, "help": help_, "unit": unit,
                    "min": bounds[0] if bounds else None, "max": bounds[1] if bounds else None,
                    "value": r.value["v"] if r else default, "default": default, "version": r.version if r else 0,
                    "changed_by": names.get(r.changed_by) if r else None, "changed_at": jsonable(r.at) if r else None,
                    "reason": r.reason if r else None})
    return out


class SettingIn(BaseModel):
    value: object = None
    reason: str = Field(max_length=255)


@router.put("/settings/{key}")
def update_setting(key: str, body: SettingIn, p: Principal = Depends(manage("settings")),
                   db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Applies from now on. Running items keep the values recorded when they started."""
    if key not in SETTINGS:
        raise bad(404, "unknown_setting", "Unknown setting.")
    reason = need_reason(body.reason, "changing a setting")
    old = get_setting(db, key)
    row = set_setting(db, key, body.value, p.user.id, reason)
    if row.value["v"] == old and row.version > 1:
        raise bad(409, "no_change", "That's already the current value.")
    rec(db, p, ctx, "settings.change", entity_type="setting", entity_id=key, reason=reason,
        changes={"value": [old, row.value["v"]]}, meta={"version": row.version})
    db.commit()
    return {"key": key, "value": row.value["v"], "version": row.version}


@router.get("/settings/{key}/history")
def setting_history(key: str, p: Principal = Depends(view("settings")), db: Session = Depends(get_db)):
    rows = db.execute(select(SettingVersion).where(SettingVersion.key == key).order_by(SettingVersion.version.desc())).scalars().all()
    names = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({r.changed_by for r in rows if r.changed_by}))).scalars()} if rows else {}
    return [{"version": r.version, "value": r.value["v"], "by": names.get(r.changed_by), "reason": r.reason,
             "at": jsonable(r.at)} for r in rows]


_ = (func, datetime)
