"""Turn a published JadwAI teaching timetable into Tally's publish rows (pure functions, no database).

Mapping (see the Tally planner brief):
- offerings: one per catalogue course.
- tutorial_groups: every student group taking a course; label = the group's code.
- lecture_groups: every lecture activity; label = the activity's code, its groups as tutorial labels.
- assignments: who actually teaches each placed session. Lectures -> lecturer (and supervisor for a
  doctor); tutorials and labs -> instructor per group.
- timetable: one row per placed weekly session; slot_ref = "<activity id>:<occurrence>" stays the same
  when the timetable is re-solved, so Tally sees a moved class rather than a new one.
A publish is the full state of the term: anything sent before and missing now is re-sent as ended.
"""

KINDS = ("offerings", "tutorial_groups", "lecture_groups", "assignments", "timetable")


def label(value) -> str:
    # ";" separates labels in tutorial_labels, so it may not appear inside one.
    return str(value or "").replace(";", ",").strip()


def weekday(day: str) -> str:
    """Tally wants Sun ... Sat."""
    return str(day)[:3].capitalize()


def clock(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def course_of(activity: dict, catalog: dict) -> tuple[str, str]:
    entry = catalog.get(activity.get("course_id") or "")
    if entry:
        return entry["code"], entry["name"]
    code = activity.get("code", "")
    return (code.split("-")[0] or code), activity.get("name", "")


def key(kind: str, row: dict):
    low = lambda f: str(row.get(f, "")).lower()
    if kind == "offerings":
        return low("course_code")
    if kind == "tutorial_groups":
        return (low("course_code"), low("tutorial_label"))
    if kind == "lecture_groups":
        return (low("course_code"), low("lecture_label"))
    if kind == "assignments":
        return (low("email"), low("course_code"), low("as"), low("tutorial_label"), low("lecture_label"))
    return low("slot_ref")


def build(snapshot: dict, assignments: list[dict], catalog: dict, emails: dict, term_code: str):
    """Returns (rows by kind, problems). `catalog` maps course id -> {code, name};
    `emails` maps instructor id -> email."""
    records = {r["id"]: r for r in snapshot["records"]}
    rows = {kind: {} for kind in KINDS}
    missing: dict[str, dict] = {}

    def add(kind, row):
        # Timetable rows carry every field (Tally's spec); other kinds leave empty optional fields out.
        clean = row if kind == "timetable" else {k: v for k, v in row.items() if v != ""}
        rows[kind].setdefault(key(kind, clean), clean)

    groups_of = lambda act: [records[g] for g in act.get("group_ids", []) if g in records]
    group_label = lambda g: label(g.get("code") or g.get("name"))
    for a in assignments:
        act = records.get(a["activity_id"])
        if not act or act.get("kind") != "courses":
            continue
        code, name = course_of(act, catalog)
        code = label(code)
        kind = act.get("activity_type", "lecture")
        groups = groups_of(act)
        labels = [group_label(g) for g in groups]
        add("offerings", {"course_code": code, "term_code": term_code, "course_name": name})
        for g in groups:
            add("tutorial_groups", {"course_code": code, "term_code": term_code, "tutorial_label": group_label(g),
                                    "capacity": str(g.get("size", "")) if g.get("size") else ""})
        lecture = label(act.get("code")) if kind == "lecture" else ""
        if lecture:
            add("lecture_groups", {"course_code": code, "term_code": term_code, "lecture_label": lecture,
                                   "tutorial_labels": ";".join(labels)})
        room = records.get(a.get("room_id"), {})
        add("timetable", {
            "slot_ref": f"{a['activity_id']}:{a['occurrence']}", "course_code": code, "term_code": term_code,
            "tutorial_labels": "" if lecture else ";".join(labels), "lecture_group": lecture,
            "weekday": weekday(a["day"]), "start_time": clock(a["start_minute"]), "end_time": clock(a["end_minute"]),
            "room": room.get("name") or room.get("code", ""), "weeks": "", "status": ""})
        person = records.get(a.get("instructor_id"), {})
        email = emails.get(a.get("instructor_id") or "")
        if not email:
            if person:
                missing[person["id"]] = {"id": person["id"], "name": person.get("name", ""), "code": person.get("code", "")}
            continue
        if lecture:
            add("assignments", {"email": email, "course_code": code, "term_code": term_code, "as": "lecturer", "lecture_label": lecture})
            if person.get("position") == "doctor":
                add("assignments", {"email": email, "course_code": code, "term_code": term_code, "as": "supervisor"})
        elif labels:
            for one in labels:
                add("assignments", {"email": email, "course_code": code, "term_code": term_code, "as": "instructor", "tutorial_label": one})
        else:
            add("assignments", {"email": email, "course_code": code, "term_code": term_code, "as": "instructor"})
    problems = {"missing_emails": sorted(missing.values(), key=lambda p: (p["name"], p["code"]))}
    return {kind: list(found.values()) for kind, found in rows.items()}, problems


def with_ended(current: dict, previous: dict | None) -> tuple[dict, dict]:
    """Add rows that were active in the previous applied publish but are gone now, marked ended.
    Offerings have no status in Tally, so they are never ended."""
    result = {kind: list(current.get(kind, [])) for kind in KINDS}
    ended = {}
    for kind in KINDS[1:]:
        now = {key(kind, r) for r in result[kind]}
        gone = [{**r, "status": "ended"} for r in (previous or {}).get(kind, [])
                if (r.get("status") or "") in ("", "active") and key(kind, r) not in now]
        result[kind] += gone
        ended[kind] = len(gone)
    return result, ended
