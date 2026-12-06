"""Send the published teaching timetable to Tally (an attendance system), as a Tally "planner".

Flow: a Tally admin is redirected to /connect/tally?code=..&university=.. on the website; a JadwAI
administrator confirms, and POST /api/tally/link links the university. Later "Send to Tally" builds the
rows (app.tally_rows), opens a Tally draft, uploads them and runs Tally's dry run (check); the
administrator reviews it and applies it. Tally never calls JadwAI.

Every endpoint commits (releasing the workspace lock taken by current_user) before calling Tally, so a
slow Tally never holds up the rest of the site.
"""
import csv
import io
import re
from datetime import date
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, Response
from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DB

from app import tally_client, tally_rows
from app.dependencies import administrator, db_session, event, fail
from app.models import CourseCatalog, Record, ScheduleRun, TallyLink, TallyPublish, TallyStaffEmail, User, Workspace, utcnow
from app.schemas import Strict
from app.tally_client import Tally, TallyError

router = APIRouter(prefix="/api/tally")
EMAIL = re.compile(r"^[^@\s;,]+@[^@\s;,]+\.[^@\s;,]+$")
CHUNK = 1000


def tally_failure(error: TallyError):
    broken = error.status == 0 or error.status >= 500 or error.code in ("UNREACHABLE", "BAD_RESPONSE")
    fail(502 if broken else 409 if error.status == 409 else 422,
         {"code": "tally_error", "tally_code": error.code, "message": error.message, "status": error.status})


def link_of(db) -> TallyLink | None:
    return db.get(TallyLink, 1)


def required_link(db) -> TallyLink:
    link = link_of(db)
    if not link:
        fail(409, "tally_not_linked")
    return link


def client_for(link: TallyLink | None) -> Tally:
    try:
        return Tally(link.token_url if link else None, link.api_base if link else None)
    except TallyError:
        fail(503, "tally_not_configured")


def published_run(db) -> ScheduleRun | None:
    row = db.scalar(select(ScheduleRun).where(ScheduleRun.published_at.isnot(None)))
    if row and row.status == "completed" and (row.result or {}).get("validation", {}).get("passed"):
        return row
    return None


def staff_emails(db) -> dict:
    """Tally email per instructor: the one entered for Tally, else the instructor's own JadwAI account."""
    found = {u.instructor_id: u.email for u in db.scalars(select(User).where(
        User.instructor_id.isnot(None), User.active.is_(True), User.role == "instructor"))}
    found.update({s.instructor_id: s.email for s in db.scalars(select(TallyStaffEmail))})
    return found


def teaching_staff(run: ScheduleRun | None) -> list[dict]:
    if not run:
        return []
    records = {r["id"]: r for r in run.snapshot["records"]}
    ids = {a.get("instructor_id") for a in run.result["assignments"]}
    people = [records[i] for i in ids if i in records]
    return sorted(people, key=lambda p: (p.get("name", ""), p.get("code", "")))


def rows_for(db, run: ScheduleRun, term_code: str):
    catalog = {c.id: {"code": c.code, "name": c.name} for c in db.scalars(select(CourseCatalog))}
    return tally_rows.build(run.snapshot, run.result["assignments"], catalog, staff_emails(db), term_code)


def last_applied(db, university: str, term_code: str) -> TallyPublish | None:
    return db.scalar(select(TallyPublish).where(
        TallyPublish.university == university, TallyPublish.term_code.ilike(term_code),
        TallyPublish.state.in_(("applied", "approved"))).order_by(TallyPublish.created_at.desc()).limit(1))


def summarise(outcome: dict | None, rows: dict | None) -> dict:
    """Tally's check lists each row as {row (1-based, per kind), change, summary, reason}; unchanged rows are
    only counted. Count them per kind and attach the refused rows we sent, so the administrator sees which."""
    kinds, refused = {}, []
    for kind, found in ((outcome or {}).get("kinds") or {}).items():
        counts = {"created": 0, "changed": 0, "ended": 0, "refused": 0, "unchanged": int(found.get("unchanged") or 0)}
        sent = (rows or {}).get(kind, [])
        for item in found.get("rows") or []:
            change = item.get("change")
            if change in counts:
                counts[change] += 1
            if change == "refused":
                index = item.get("row")
                row = sent[index - 1] if isinstance(index, int) and 0 < index <= len(sent) else {}
                refused.append({"kind": kind, "row": row, "reason": item.get("reason") or "", "summary": item.get("summary") or ""})
        kinds[kind] = counts
    return {"kinds": kinds, "refused": refused}


def publish_info(p: TallyPublish) -> dict:
    return {"summary": summarise(p.outcome, p.rows), "id": p.id, "term_code": p.term_code, "publish_id": p.publish_id, "version": p.version, "state": p.state,
            "note": p.note, "created_at": p.created_at, "applied_at": p.applied_at, "run_id": p.run_id,
            "outcome": p.outcome, "counts": {k: len(v) for k, v in (p.rows or {}).items()}}


@router.get("")
def status(user=Depends(administrator), db: DB = Depends(db_session)):
    link = link_of(db)
    run = published_run(db)
    emails = staff_emails(db)
    staff = teaching_staff(run)
    ws = db.get(Workspace, 1)
    result = {
        "configured": tally_client.configured(),
        "workspace": ws.name,
        "term": ws.term,
        "start_date": ws.start_date,
        "end_date": ws.end_date,
        "link": None if not link else {"university": link.university, "name": link.university_name,
                                       "from_term": link.from_term, "linked_at": link.linked_at},
        "published_run": None if not run else {"id": run.id, "name": run.name, "published_at": run.published_at},
        "staff": [{"id": p["id"], "name": p.get("name", ""), "code": p.get("code", ""), "position": p.get("position"),
                   "email": emails.get(p["id"], "")} for p in staff],
        "publishes": [publish_info(p) for p in db.scalars(select(TallyPublish).order_by(TallyPublish.created_at.desc()).limit(10))],
        "source": None,
        "source_error": None,
    }
    db.commit()
    if link and result["configured"]:
        try:
            result["source"] = client_for(link).call(link.university, "GET", "/source")[1]
        except TallyError as error:
            result["source_error"] = {"code": error.code, "message": error.message, "status": error.status}
    return result


class LinkInput(Strict):
    code: str = Field(min_length=1, max_length=500)
    university: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._-]+$")


@router.post("/link")
def link(body: LinkInput, user=Depends(administrator), db: DB = Depends(db_session)):
    ws = db.get(Workspace, 1)
    label = ws.name[:120]
    user_id = user.id
    db.commit()
    tally = client_for(None)
    try:
        answer = tally.partner("POST", "/partner/links", {"university": body.university, "code": body.code, "workspace": label})
    except TallyError as error:
        tally_failure(error)
    return_to = str(answer.get("returnTo") or "")
    if not return_to.startswith(("https://", "http://")):
        fail(502, {"code": "tally_error", "tally_code": "BAD_RETURN_TO", "message": "Tally sent no return address.", "status": 200})
    ws = db.get(Workspace, 1)
    row = db.get(TallyLink, 1) or TallyLink(workspace_id=1)
    row.university = str(answer.get("university") or body.university)
    row.university_name = str(answer.get("name") or "")[:200]
    first = answer.get("fromTerm")
    row.from_term = (first.get("code") if isinstance(first, dict) else first) or None
    row.token_url = answer.get("tokenUrl")
    row.api_base = answer.get("apiBase")
    row.linked_by = user_id
    row.linked_at = utcnow()
    db.merge(row)
    event(db, ws, user, "tally.linked", row.university)
    db.commit()
    tally_client.forget_tokens(row.university)
    return {"university": row.university, "name": row.university_name, "returnTo": return_to}


@router.delete("/link", status_code=204)
def unlink(user=Depends(administrator), db: DB = Depends(db_session)):
    link = required_link(db)
    university = link.university
    tally = client_for(link)
    db.commit()
    try:
        tally.partner("DELETE", f"/partner/links/{quote(university, safe='')}")
    except TallyError as error:
        if error.status != 404:  # already gone in Tally: still forget it here
            tally_failure(error)
    db.execute(delete(TallyLink).where(TallyLink.workspace_id == 1))
    event(db, db.get(Workspace, 1), user, "tally.unlinked", university)
    db.commit()
    tally_client.forget_tokens(university)
    return Response(status_code=204)


class EmailsInput(Strict):
    emails: dict[str, str | None]


@router.put("/staff-emails")
def set_staff_emails(body: EmailsInput, user=Depends(administrator), db: DB = Depends(db_session)):
    bad = []
    for instructor_id, email in body.emails.items():
        person = db.get(Record, instructor_id)
        if not person or person.kind != "instructors":
            bad.append(instructor_id)
            continue
        email = (email or "").strip()
        if email and not EMAIL.match(email):
            bad.append(instructor_id)
    if bad:
        fail(422, {"code": "invalid_emails", "errors": bad})
    for instructor_id, email in body.emails.items():
        email = (email or "").strip().lower()
        existing = db.get(TallyStaffEmail, instructor_id)
        if not email:
            if existing:
                db.delete(existing)
        elif existing:
            existing.email = email
        else:
            db.add(TallyStaffEmail(instructor_id=instructor_id, email=email))
    event(db, db.get(Workspace, 1), user, "tally.staff_emails", f"{len(body.emails)} instructors")
    db.commit()
    return {"saved": len(body.emails)}


@router.get("/staff.csv")
def staff_csv(user=Depends(administrator), db: DB = Depends(db_session)):
    """The list Tally's administrator needs to create staff accounts: name, email, role."""
    emails = staff_emails(db)
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["name", "email", "role"])
    safe = lambda v: "'" + v if v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
    for p in teaching_staff(published_run(db)):
        writer.writerow([safe(p.get("name", "")), safe(emails.get(p["id"], "")), "supervisor" if p.get("position") == "doctor" else "instructor"])
    return Response(stream.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="JadwAI-staff-for-Tally.csv"'})


class TermInput(Strict):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    startsOn: date
    endsOn: date


@router.post("/terms")
def create_term(body: TermInput, user=Depends(administrator), db: DB = Depends(db_session)):
    if body.endsOn <= body.startsOn:
        fail(422, "invalid_dates")
    link = required_link(db)
    university, tally = link.university, client_for(link)
    db.commit()
    try:
        _, answer = tally.call(university, "POST", "/terms", {"code": body.code.strip(), "name": body.name.strip(),
                                                             "startsOn": body.startsOn.isoformat(), "endsOn": body.endsOn.isoformat()})
    except TallyError as error:
        tally_failure(error)
    event(db, db.get(Workspace, 1), user, "tally.term_created", body.code)
    db.commit()
    return answer


class CheckInput(Strict):
    term_code: str = Field(min_length=1, max_length=40)


@router.post("/check")
def check(body: CheckInput, user=Depends(administrator), db: DB = Depends(db_session)):
    """Open a Tally draft with the full term, upload it and run Tally's dry run. Nothing changes in Tally yet."""
    term = body.term_code.strip()
    link = required_link(db)
    run = published_run(db)
    if not run:
        fail(409, "not_published")
    rows, problems = rows_for(db, run, term)
    previous = last_applied(db, link.university, term)
    rows, ended = tally_rows.with_ended(rows, previous.rows if previous else None)
    university, run_id, user_id, tally = link.university, run.id, user.id, client_for(link)
    db.commit()
    try:
        _, draft = tally.call(university, "POST", f"/terms/{quote(term, safe='')}/publishes")
        publish_id = str(draft["publishId"])
        for kind in tally_rows.KINDS:
            for start in range(0, len(rows[kind]), CHUNK):
                tally.call(university, "PUT", f"/publishes/{publish_id}/rows/{kind}", {"rows": rows[kind][start:start + CHUNK]})
        _, outcome = tally.call(university, "POST", f"/publishes/{publish_id}/check")
    except TallyError as error:
        tally_failure(error)
    row = TallyPublish(id=str(uuid4()), university=university, term_code=term, publish_id=publish_id,
                       version=draft.get("version"), run_id=run_id, state="checked", fingerprint=outcome.get("fingerprint"),
                       outcome=outcome, rows=rows, created_by=user_id)
    db.add(row)
    db.commit()
    return {**publish_info(row), "problems": problems, "ended": ended}


class ApplyInput(Strict):
    id: str = Field(min_length=1, max_length=36)


@router.post("/apply")
def apply(body: ApplyInput, user=Depends(administrator), db: DB = Depends(db_session)):
    row = db.get(TallyPublish, body.id)
    if not row:
        fail(404, "not_found")
    if row.state != "checked":
        return publish_info(row)  # applying again returns the first result, like Tally
    link = required_link(db)
    if link.university != row.university:
        fail(409, "tally_not_linked")
    tally = client_for(link)
    university, publish_id, fingerprint = row.university, row.publish_id, row.fingerprint
    db.commit()
    try:
        code, answer = tally.call(university, "POST", f"/publishes/{publish_id}/apply", {"fingerprint": fingerprint})
    except TallyError as error:
        if error.code == "ERR_CHANGED_SINCE_CHECK" and isinstance(error.body.get("outcome"), dict):
            # Something changed in Tally since the check: show the fresh check and let the administrator decide again.
            row = db.get(TallyPublish, body.id)
            row.outcome = error.body["outcome"]
            row.fingerprint = row.outcome.get("fingerprint")
            db.commit()
            return {**publish_info(row), "rechecked": True}
        row = db.get(TallyPublish, body.id)
        row.note = f"{error.code}: {error.message}"[:2000]
        # Paused, unreachable or a server error: the check stays valid (for an hour), so it may be sent again.
        if not (error.code in ("ERR_SOURCE_PAUSED", "UNREACHABLE", "BAD_RESPONSE") or error.status >= 500 or error.status == 0):
            row.state = "failed"
        db.commit()
        tally_failure(error)
    row = db.get(TallyPublish, body.id)
    told = answer.get("state") if isinstance(answer, dict) else None
    row.state = told if told in ("applied", "held", "approved", "declined") else "held" if code == 202 else "applied"
    row.applied_at = utcnow()
    if isinstance(answer, dict) and answer.get("reason"):
        row.note = str(answer["reason"])[:2000]
    event(db, db.get(Workspace, 1), user, f"tally.{row.state}", f"{row.term_code} v{row.version}")
    db.commit()
    return publish_info(row)


@router.post("/refresh")
def refresh(body: CheckInput, user=Depends(administrator), db: DB = Depends(db_session)):
    """Update held publishes from Tally (approved or declined by Tally's administrator)."""
    link = required_link(db)
    university, tally, term = link.university, client_for(link), body.term_code.strip()
    db.commit()
    try:
        _, answer = tally.call(university, "GET", f"/terms/{quote(term, safe='')}/publishes")
    except TallyError as error:
        tally_failure(error)
    remote = {str(p.get("publishId")): p for p in (answer if isinstance(answer, list) else (answer or {}).get("publishes", []))}
    changed = 0
    for row in db.scalars(select(TallyPublish).where(TallyPublish.university == university, TallyPublish.state == "held")):
        found = remote.get(row.publish_id)
        if found and found.get("state") in ("approved", "declined", "applied"):
            row.state = "approved" if found["state"] in ("approved", "applied") else "declined"
            row.note = found.get("note") or row.note
            changed += 1
    db.commit()
    return {"changed": changed, "publishes": list(remote.values())}
