import csv
import io
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as DB

from app.academic import validate_record
from app.dependencies import administrator, db_session, event, fail, lock_workspace
from app.models import Record, Workspace
from app.schemas import CSVInput, Strict
from pydantic import Field

router = APIRouter()
HEADERS = {
    "instructors": ["name", "code", "department", "max_weekly_hours", "day_off", "position"],
    "groups": ["name", "code", "size", "year", "major"],
    "rooms": ["name", "code", "capacity", "room_type", "equipment"],
    "courses": [
        "name",
        "code",
        "activity_type",
        "sessions",
        "duration",
        "eligible_instructor_codes",
        "group_codes",
        "required_equipment",
    ],
}
OPTIONAL = {"day_off", "position", "max_weekly_hours", "equipment", "required_equipment", "year", "major"}


def preview(kind, content, db):
    if kind not in HEADERS:
        fail(404, "not_found")
    try:
        reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")), strict=True)
        headers = reader.fieldnames or []
        if (
            len(set(headers)) != len(headers)
            or set(headers) - set(HEADERS[kind])
            or set(HEADERS[kind]) - OPTIONAL - set(headers)
        ):
            fail(422, "invalid_csv_headers")
        inputs = list(reader)
    except csv.Error:
        fail(422, "invalid_csv")
    if not inputs or len(inputs) > 500:
        fail(422, "import_row_limit")
    existing = db.scalars(select(Record)).all()
    lookups = {
        k: {r.code.casefold(): r.id for r in existing if r.kind == k}
        for k in ["instructors", "groups"]
    }
    output = []
    major_spellings = {}
    seen = set()
    for line, row in enumerate(inputs, 2):
        try:
            if None in row or any(value is None for value in row.values()):
                fail(422, "invalid_csv")
            data = {key: value.strip() for key, value in row.items()}
            code = data.get("code", "").casefold()
            if code in seen:
                fail(422, "duplicate_code")
            seen.add(code)
            if "day_off" in data and not data["day_off"]:
                data["day_off"] = None
            if "position" in data:
                data["position"] = {"": None, "doctor": "doctor", "dr": "doctor", "ta": "ta"}.get(data["position"].casefold(), data["position"])
            if "max_weekly_hours" in data:
                try:
                    data["max_weekly_hours"] = float(data["max_weekly_hours"]) if data["max_weekly_hours"] else None
                except ValueError:
                    fail(422, "invalid_input")
            for key in ["size", "capacity", "sessions", "duration", "year"]:
                if key in data:
                    if key == "year" and not data[key]:
                        data[key] = None
                        continue
                    try:
                        data[key] = int(data[key])
                    except ValueError:
                        fail(422, "invalid_input")
            for key in ["equipment", "required_equipment"]:
                if key in data:
                    data[key] = [
                        value.strip() for value in data[key].split("|") if value.strip()
                    ]
            if kind == "rooms":
                data["room_types"] = data.pop("room_type").split("|")
            if kind == "groups" and "major" in data and not data["major"]:
                data["major"] = None
            if kind == "courses":
                for key, target, lookup in [
                    (
                        "eligible_instructor_codes",
                        "eligible_instructors",
                        "instructors",
                    ),
                    ("group_codes", "group_ids", "groups"),
                ]:
                    codes = [
                        value.strip().casefold()
                        for value in data.pop(key, "").split("|")
                        if value.strip()
                    ]
                    if any(code not in lookups[lookup] for code in codes):
                        fail(422, "invalid_reference")
                    data[target] = [lookups[lookup][code] for code in codes]
            body = validate_record(kind, data, db)
            if kind == "groups" and body.get("major"):
                key = (body["year"], body["major"].casefold())
                body["major"] = major_spellings.setdefault(key, body["major"])
            output.append({"line": line, "valid": True, "data": body, "errors": []})
        except HTTPException as e:
            output.append(
                {
                    "line": line,
                    "valid": False,
                    "data": {"name": row.get("name", ""), "code": row.get("code", "")},
                    "errors": [e.detail],
                }
            )
    return {
        "version": db.get(Workspace, 1).version,
        "valid": all(row["valid"] for row in output),
        "rows": output,
        "count": len(output),
    }


@router.post("/api/imports/{kind}/preview")
def import_preview(
    kind: str, body: CSVInput, user=Depends(administrator), db: DB = Depends(db_session)
):
    return preview(kind, body.csv, db)


@router.post("/api/imports/{kind}/commit", status_code=201)
def commit(
    kind: str,
    body: CSVInput,
    request: Request,
    user=Depends(administrator),
    db: DB = Depends(db_session),
):
    ws = lock_workspace(request, db)
    result = preview(kind, body.csv, db)
    if not result["valid"]:
        fail(422, "import_invalid_rows")
    for row in result["rows"]:
        db.add(Record(id=str(uuid4()), kind=kind, data=row["data"]))
    event(
        db,
        ws,
        user,
        "import.committed",
        f"{result['count']} {kind}",
        changes_inputs=True,
    )
    db.commit()
    return {"count": result["count"], "version": ws.version}


class XlsxInput(Strict):
    """An Excel workbook (.xlsx), base64-encoded, of at most about 2 MB."""
    data: str = Field(min_length=1, max_length=2_800_000)


SHEET_NAMES = {"instructors": ("instructors", "instructor", "staff", "teachers", "المدرسين", "المدرسون"),
               "groups": ("groups", "group", "student groups", "المجموعات"),
               "rooms": ("rooms", "room", "القاعات"),
               "courses": ("courses", "course", "activities", "teaching activities", "المقررات")}


def xlsx_to_csv(kind, raw):
    """The sheet for this kind as CSV text: the sheet named after it, else the first sheet whose header row has the
    required columns, else the first sheet. Formulas give their values; whole numbers lose their '.0'."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception:
        fail(422, "invalid_xlsx")
    def rows_of(ws):
        out = []
        for row in ws.iter_rows(values_only=True):
            cells = ["" if v is None else (str(int(v)) if isinstance(v, float) and v.is_integer() else v.isoformat()[:10] if hasattr(v, "isoformat") else str(v)).strip() for v in row]
            while cells and cells[-1] == "":
                cells.pop()
            if any(cells):
                out.append(cells)
        return out
    sheets = [(ws.title, rows_of(ws)) for ws in wb.worksheets]
    required = [h for h in HEADERS[kind] if h not in OPTIONAL]
    named = next(((n, r) for n, r in sheets if n.strip().lower() in SHEET_NAMES[kind]), None)
    headed = next(((n, r) for n, r in sheets if r and all(h in [c.strip().lower() for c in r[0]] for h in required)), None)
    name, rows = named or headed or (sheets[0] if sheets else ("", []))
    if not rows:
        fail(422, "empty_xlsx")
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow([c.strip().lower() for c in rows[0]])
    writer.writerows(rows[1:])
    return {"sheet": name, "sheets": [n for n, _ in sheets], "rows": len(rows) - 1, "csv": stream.getvalue()}


@router.post("/api/imports/{kind}/xlsx")
def import_xlsx(kind: str, body: XlsxInput, user=Depends(administrator)):
    """Read an Excel workbook into the CSV text the preview and commit steps take."""
    import base64, binascii
    if kind not in HEADERS:
        fail(404, "not_found")
    try:
        raw = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError):
        fail(422, "invalid_xlsx")
    return xlsx_to_csv(kind, raw)
