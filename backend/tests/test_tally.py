from datetime import date, timedelta

import httpx
import pytest

from app import tally_client, tally_rows
from app.models import CourseCatalog, Record, ScheduleRun, User
from app.security import hash_password
from tests.fake_tally import FakeTally

TERM = "2027S"


def snapshot():
    return {"name": "Test", "term": "Fall 2026", "calendar": {"days": ["Sunday", "Monday"]}, "records": [
        {"id": "g1", "kind": "groups", "name": "CS G1", "code": "Y2-CS-G1", "size": 30, "year": 2, "major": "CS"},
        {"id": "g2", "kind": "groups", "name": "CS G2", "code": "Y2-CS-G2", "size": 28, "year": 2, "major": "CS"},
        {"id": "r1", "kind": "rooms", "name": "C-204", "code": "C204"},
        {"id": "dr", "kind": "instructors", "name": "Dr. A", "code": "D-A", "position": "doctor"},
        {"id": "ta", "kind": "instructors", "name": "TA B", "code": "T-B", "position": "ta"},
        {"id": "ta2", "kind": "instructors", "name": "TA C", "code": "T-C", "position": "ta"},
        {"id": "lec", "kind": "courses", "name": "Data Structures", "code": "CSEN301-L1", "course_id": "c1",
         "activity_type": "lecture", "sessions": 2, "duration": 90, "group_ids": ["g1", "g2"]},
        {"id": "tut", "kind": "courses", "name": "Data Structures", "code": "CSEN301-T1", "course_id": "c1",
         "activity_type": "tutorial", "sessions": 1, "duration": 90, "group_ids": ["g1"]},
        {"id": "lab", "kind": "courses", "name": "Data Structures Lab", "code": "CSEN301-B2", "course_id": None,
         "activity_type": "lab", "sessions": 1, "duration": 120, "group_ids": ["g2"]},
    ]}


ASSIGNMENTS = [
    {"activity_id": "lec", "occurrence": 0, "instructor_id": "dr", "room_id": "r1", "day": "Sunday", "start_minute": 510, "end_minute": 600},
    {"activity_id": "lec", "occurrence": 1, "instructor_id": "dr", "room_id": "r1", "day": "Monday", "start_minute": 510, "end_minute": 600},
    {"activity_id": "tut", "occurrence": 0, "instructor_id": "ta", "room_id": "r1", "day": "Sunday", "start_minute": 615, "end_minute": 705},
    {"activity_id": "lab", "occurrence": 0, "instructor_id": "ta2", "room_id": "r1", "day": "Monday", "start_minute": 720, "end_minute": 840},
]
CATALOG = {"c1": {"code": "CSEN301", "name": "Data Structures"}}


def test_rows_follow_the_brief():
    rows, problems = tally_rows.build(snapshot(), ASSIGNMENTS, CATALOG, {"dr": "dr.a@uni.test", "ta": "ta.b@uni.test"}, TERM)
    assert rows["offerings"] == [{"course_code": "CSEN301", "term_code": TERM, "course_name": "Data Structures"}]
    assert {r["tutorial_label"] for r in rows["tutorial_groups"]} == {"Y2-CS-G1", "Y2-CS-G2"}
    assert rows["lecture_groups"] == [{"course_code": "CSEN301", "term_code": TERM, "lecture_label": "CSEN301-L1",
                                       "tutorial_labels": "Y2-CS-G1;Y2-CS-G2"}]
    lecture = next(r for r in rows["timetable"] if r["slot_ref"] == "lec:0")
    assert lecture == {"slot_ref": "lec:0", "course_code": "CSEN301", "term_code": TERM, "tutorial_labels": "",
                       "lecture_group": "CSEN301-L1", "weekday": "Sun", "start_time": "08:30", "end_time": "10:00",
                       "room": "C-204", "weeks": "", "status": ""}
    lab = next(r for r in rows["timetable"] if r["slot_ref"] == "lab:0")
    assert lab["tutorial_labels"] == "Y2-CS-G2" and lab["lecture_group"] == "" and lab["course_code"] == "CSEN301"
    assert lab["weekday"] == "Mon" and set(lab) == {"slot_ref", "course_code", "term_code", "tutorial_labels", "lecture_group",
                                                    "weekday", "start_time", "end_time", "room", "weeks", "status"}
    roles = {(r["email"], r["as"], r.get("tutorial_label", ""), r.get("lecture_label", "")) for r in rows["assignments"]}
    assert roles == {("dr.a@uni.test", "lecturer", "", "CSEN301-L1"), ("dr.a@uni.test", "supervisor", "", ""),
                     ("ta.b@uni.test", "instructor", "Y2-CS-G1", "")}
    assert problems["missing_emails"] == [{"id": "ta2", "name": "TA C", "code": "T-C"}]
    assert len(rows["timetable"]) == 4


def test_removed_rows_are_sent_as_ended_once():
    first, _ = tally_rows.build(snapshot(), ASSIGNMENTS, CATALOG, {}, TERM)
    second, _ = tally_rows.build(snapshot(), ASSIGNMENTS[:3], CATALOG, {}, TERM)
    merged, ended = tally_rows.with_ended(second, first)
    gone = [r for r in merged["timetable"] if r.get("status") == "ended"]
    assert [r["slot_ref"] for r in gone] == ["lab:0"] and ended["timetable"] == 1
    assert ended["tutorial_groups"] == 0  # Y2-CS-G2 is still in the lecture
    again, ended = tally_rows.with_ended(second, merged)
    assert ended["timetable"] == 0


def test_labels_never_contain_the_separator():
    snap = snapshot()
    snap["records"][0]["code"] = "Y2;CS"
    rows, _ = tally_rows.build(snap, ASSIGNMENTS, CATALOG, {}, TERM)
    assert all(";" not in r["tutorial_label"] for r in rows["tutorial_groups"])


def test_secret_only_goes_to_the_configured_host():
    assert tally_client.same_host("https://tally.test/api/x", "https://tally.test/api")
    assert not tally_client.same_host("https://evil.test/api/x", "https://tally.test/api")
    assert not tally_client.same_host("http://tally.test/api/x", "https://tally.test/api")


@pytest.fixture
def tally(environment, monkeypatch):
    client, factory = environment
    fake = FakeTally()
    monkeypatch.setenv("JADWAI_TALLY_BASE_URL", "https://tally.test/api")
    monkeypatch.setenv("JADWAI_TALLY_PARTNER_ID", fake.partner_id)
    monkeypatch.setenv("JADWAI_TALLY_PARTNER_SECRET", fake.secret)
    monkeypatch.setattr(tally_client, "transport", httpx.MockTransport(fake.handle))
    tally_client._tokens.clear()
    with factory.begin() as db:
        for rid, kind, data in (("dr", "instructors", {"name": "Dr. A", "code": "D-A", "department": "CS", "position": "doctor"}),
                                ("ta", "instructors", {"name": "TA B", "code": "T-B", "department": "CS", "position": "ta"}),
                                ("ta2", "instructors", {"name": "TA C", "code": "T-C", "department": "CS", "position": "ta"})):
            db.add(Record(id=rid, kind=kind, data=data))
        db.flush()
        db.add(CourseCatalog(id="c1", name="Data Structures", code="CSEN301", eligibility={}, group_ids=[]))
        db.add(User(id="inst", email="ta.b@uni.test", name="TA B", password=hash_password("test-password-123"),
                    role="instructor", instructor_id="ta"))
        db.add(ScheduleRun(id="run1", created_by="admin", input_version=1, request_key="k1", snapshot=snapshot(), status="completed",
                           result={"assignments": ASSIGNMENTS, "validation": {"passed": True}}, published_at=date(2026, 12, 1)))
    client.post("/api/auth/login", json={"email": "admin@example.test", "password": "test-password-123"})
    return client, fake, factory


def test_connect_send_and_change(tally):
    client, fake, factory = tally
    assert client.get("/api/tally").json()["link"] is None
    bad = client.post("/api/tally/link", json={"code": "used", "university": "giu"})
    assert bad.status_code == 422 and bad.json()["detail"]["tally_code"] == "ERR_LINK_INVALID"
    linked = client.post("/api/tally/link", json={"code": "good-code", "university": "giu"})
    assert linked.status_code == 200, linked.text
    assert linked.json()["returnTo"] == "https://tally.test/admin/planner?linked=1"
    assert fake.links == {"giu": "Test"}
    status = client.get("/api/tally").json()
    assert status["link"]["university"] == "giu" and status["link"]["from_term"] == "2027S" and status["source"]["thisClient"] is True
    # The TA has an instructor account, so their email is known; the doctor's is entered for Tally.
    assert {p["id"]: p["email"] for p in status["staff"]} == {"dr": "", "ta": "ta.b@uni.test", "ta2": ""}
    assert client.put("/api/tally/staff-emails", json={"emails": {"dr": "not-an-email"}}).status_code == 422
    assert client.put("/api/tally/staff-emails", json={"emails": {"dr": "Dr.A@uni.test"}}).status_code == 200
    staff_csv = client.get("/api/tally/staff.csv").text
    assert "Dr. A,dr.a@uni.test,supervisor" in staff_csv and "TA C,,instructor" in staff_csv

    starts = date.today() + timedelta(days=30)
    term = client.post("/api/tally/terms", json={"code": TERM, "name": "Spring 2027", "startsOn": starts.isoformat(),
                                                  "endsOn": (starts + timedelta(days=100)).isoformat()})
    assert term.status_code == 200, term.text
    check = client.post("/api/tally/check", json={"term_code": TERM})
    assert check.status_code == 200, check.text
    body = check.json()
    assert body["state"] == "checked" and body["counts"]["timetable"] == 4
    assert body["problems"]["missing_emails"] == [{"id": "ta2", "name": "TA C", "code": "T-C"}]
    assert body["summary"]["refused"] == []
    assert body["summary"]["kinds"]["timetable"] == {"created": 4, "changed": 0, "ended": 0, "refused": 0, "unchanged": 0}
    applied = client.post("/api/tally/apply", json={"id": body["id"]})
    assert applied.json()["state"] == "applied"
    assert client.post("/api/tally/apply", json={"id": body["id"]}).json()["state"] == "applied"  # idempotent

    # The lab is dropped from the published timetable: the next publish ends it, and Tally holds it for approval.
    with factory.begin() as db:
        run = db.get(ScheduleRun, "run1")
        run.result = {"assignments": ASSIGNMENTS[:3], "validation": {"passed": True}}
    second = client.post("/api/tally/check", json={"term_code": TERM}).json()
    assert second["ended"]["timetable"] == 1 and second["outcome"]["needsApproval"] is True
    assert second["summary"]["kinds"]["timetable"]["ended"] == 1
    held = client.post("/api/tally/apply", json={"id": second["id"]}).json()
    assert held["state"] == "held"
    assert client.post("/api/tally/refresh", json={"term_code": TERM}).status_code == 200

    assert client.delete("/api/tally/link").status_code == 204
    assert fake.links == {} and client.get("/api/tally").json()["link"] is None


def test_without_configuration_or_publication(tally, monkeypatch):
    client, fake, factory = tally
    assert client.post("/api/tally/check", json={"term_code": TERM}).json()["detail"] == "tally_not_linked"
    monkeypatch.delenv("JADWAI_TALLY_PARTNER_SECRET")
    assert client.get("/api/tally").json()["configured"] is False
    assert client.post("/api/tally/link", json={"code": "good-code", "university": "giu"}).status_code == 503


def test_viewers_cannot_use_tally(tally):
    client, fake, factory = tally
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "viewer@example.test", "password": "test-password-123"})
    assert client.get("/api/tally").status_code == 403
    assert client.post("/api/tally/link", json={"code": "good-code", "university": "giu"}).status_code == 403


def test_refused_rows_are_matched_to_what_was_sent():
    from app.tally import summarise
    sent = {"assignments": [{"email": "a@x.test"}, {"email": "b@x.test"}]}
    outcome = {"kinds": {"assignments": {"rows": [{"row": 2, "change": "refused", "reason": "NOT_IN_TALLY"},
                                                  {"row": 1, "change": "created"}], "unchanged": 5}}}
    result = summarise(outcome, sent)
    assert result["kinds"]["assignments"] == {"created": 1, "changed": 0, "ended": 0, "refused": 1, "unchanged": 5}
    assert result["refused"] == [{"kind": "assignments", "row": {"email": "b@x.test"}, "reason": "NOT_IN_TALLY", "summary": ""}]


def linked(tally):
    client, fake, factory = tally
    assert client.post("/api/tally/link", json={"code": "good-code", "university": "giu"}).status_code == 200
    starts = date.today() + timedelta(days=30)
    assert client.post("/api/tally/terms", json={"code": TERM, "name": "Spring 2027", "startsOn": starts.isoformat(),
                                                  "endsOn": (starts + timedelta(days=100)).isoformat()}).status_code == 200
    return client, fake, factory


def test_tally_unreachable_is_reported_not_a_crash(tally, monkeypatch):
    client, fake, factory = linked(tally)
    def down(request):
        raise httpx.ConnectError("connection refused", request=request)
    monkeypatch.setattr(tally_client, "transport", httpx.MockTransport(down))
    monkeypatch.setattr(tally_client, "pause", lambda seconds: None)
    tally_client._tokens.clear()
    status = client.get("/api/tally")
    assert status.status_code == 200 and status.json()["source_error"]["code"] == "UNREACHABLE"
    check = client.post("/api/tally/check", json={"term_code": TERM})
    assert check.status_code == 502 and check.json()["detail"]["tally_code"] == "UNREACHABLE"


def test_html_error_pages_and_bad_json_are_reported(tally, monkeypatch):
    client, fake, factory = linked(tally)
    monkeypatch.setattr(tally_client, "pause", lambda seconds: None)
    real = fake.handle
    mode = {"value": "html"}
    def broken(request):
        if request.url.path.endswith("/check"):
            if mode["value"] == "html":
                return httpx.Response(502, text="<html>Bad gateway</html>", headers={"content-type": "text/html"})
            return httpx.Response(200, text="not json")
        return real(request)
    monkeypatch.setattr(tally_client, "transport", httpx.MockTransport(broken))
    first = client.post("/api/tally/check", json={"term_code": TERM})
    assert first.status_code == 502 and first.json()["detail"]["tally_code"] == "HTTP_502"
    mode["value"] = "text"
    second = client.post("/api/tally/check", json={"term_code": TERM})
    assert second.status_code == 502 and second.json()["detail"]["tally_code"] == "BAD_RESPONSE"


def test_transient_errors_are_retried_and_expired_tokens_renewed(tally, monkeypatch):
    client, fake, factory = linked(tally)
    waits = []
    monkeypatch.setattr(tally_client, "pause", waits.append)
    real = fake.handle
    failures = {"check": 1, "rows": 1}
    def flaky(request):
        path = request.url.path
        if path.endswith("/check") and failures["check"]:
            failures["check"] -= 1
            return httpx.Response(503, json={"code": "ERR_UNAVAILABLE", "message": "restarting"})
        if "/rows/" in path and failures["rows"]:
            failures["rows"] -= 1
            return httpx.Response(429, json={"code": "ERR_RATE_LIMIT", "message": "slow down"})
        return real(request)
    monkeypatch.setattr(tally_client, "transport", httpx.MockTransport(flaky))
    fake.tokens.clear()  # Tally forgot every token: the next call gets 401 and must fetch a new one
    check = client.post("/api/tally/check", json={"term_code": TERM})
    assert check.status_code == 200, check.text
    assert len(waits) == 2
    # The retried row upload was not appended twice.
    draft = fake.drafts[check.json()["publish_id"]]
    assert len(draft["rows"]["timetable"]) == 4


def test_wrong_partner_secret(tally, monkeypatch):
    client, fake, factory = tally
    monkeypatch.setenv("JADWAI_TALLY_PARTNER_SECRET", "wrong")
    answer = client.post("/api/tally/link", json={"code": "good-code", "university": "giu"})
    assert answer.status_code == 422 and answer.json()["detail"]["tally_code"] == "ERR_AUTH"
    assert "wrong" not in answer.text and "s3cret" not in answer.text


def test_large_terms_are_sent_in_chunks(tally, monkeypatch):
    client, fake, factory = linked(tally)
    from app import tally as module
    monkeypatch.setattr(module, "CHUNK", 3)
    check = client.post("/api/tally/check", json={"term_code": TERM}).json()
    puts = [p for m, p in fake.log if m == "PUT" and p.endswith("/rows/timetable")]
    assert len(puts) == 2 and len(fake.drafts[check["publish_id"]]["rows"]["timetable"]) == 4


def run_with(factory, assignments):
    with factory.begin() as db:
        db.get(ScheduleRun, "run1").result = {"assignments": assignments, "validation": {"passed": True}}


def test_ended_classes_follow_what_tally_decided(tally):
    client, fake, factory = linked(tally)
    first = client.post("/api/tally/check", json={"term_code": TERM}).json()
    assert client.post("/api/tally/apply", json={"id": first["id"]}).json()["state"] == "applied"
    run_with(factory, ASSIGNMENTS[:3])                      # the lab is dropped
    second = client.post("/api/tally/check", json={"term_code": TERM}).json()
    assert client.post("/api/tally/apply", json={"id": second["id"]}).json()["state"] == "held"
    fake.decide(second["publish_id"], "declined", "keep the lab")
    refreshed = client.post("/api/tally/refresh", json={"term_code": TERM}).json()
    assert refreshed["changed"] == 1
    # Declined: Tally still has the lab, so the next publish ends it again.
    third = client.post("/api/tally/check", json={"term_code": TERM}).json()
    assert third["ended"]["timetable"] == 1
    assert client.post("/api/tally/apply", json={"id": third["id"]}).json()["state"] == "held"
    fake.decide(third["publish_id"], "approved")
    client.post("/api/tally/refresh", json={"term_code": TERM})
    # Approved: the lab is gone in Tally. Bringing it back sends it as an active class again, nothing ends.
    run_with(factory, ASSIGNMENTS)
    fourth = client.post("/api/tally/check", json={"term_code": TERM}).json()
    assert fourth["ended"] == {"tutorial_groups": 0, "lecture_groups": 0, "assignments": 0, "timetable": 0}
    lab = next(r for r in fake.drafts[fourth["publish_id"]]["rows"]["timetable"] if r["slot_ref"] == "lab:0")
    assert lab["status"] == ""
    states = [p["state"] for p in client.get("/api/tally").json()["publishes"]]
    assert states == ["checked", "approved", "declined", "applied"]


def test_apply_after_tally_changed_paused_or_newer(tally):
    client, fake, factory = linked(tally)
    first = client.post("/api/tally/check", json={"term_code": TERM}).json()
    fake.change_before_apply = True
    again = client.post("/api/tally/apply", json={"id": first["id"]}).json()
    assert again["rechecked"] is True and again["state"] == "checked"
    fake.paused = "exam week"
    paused = client.post("/api/tally/apply", json={"id": first["id"]})
    assert paused.status_code == 409 and paused.json()["detail"]["tally_code"] == "ERR_SOURCE_PAUSED"
    fake.paused = None
    assert client.post("/api/tally/apply", json={"id": first["id"]}).json()["state"] == "applied"  # still sendable
    # Two checks; the newer is sent first, so the older one is stale and marked failed.
    older = client.post("/api/tally/check", json={"term_code": TERM}).json()
    newer = client.post("/api/tally/check", json={"term_code": TERM}).json()
    assert client.post("/api/tally/apply", json={"id": newer["id"]}).json()["state"] == "applied"
    stale = client.post("/api/tally/apply", json={"id": older["id"]})
    assert stale.status_code == 409 and stale.json()["detail"]["tally_code"] == "ERR_STALE_VERSION"
    assert client.post("/api/tally/apply", json={"id": older["id"]}).json()["state"] == "failed"


def test_nothing_to_send_without_a_valid_published_timetable(tally):
    client, fake, factory = linked(tally)
    with factory.begin() as db:
        db.get(ScheduleRun, "run1").result = {"assignments": ASSIGNMENTS, "validation": {"passed": False}}
    assert client.post("/api/tally/check", json={"term_code": TERM}).json()["detail"] == "not_published"
    with factory.begin() as db:
        run = db.get(ScheduleRun, "run1")
        run.result = {"assignments": ASSIGNMENTS, "validation": {"passed": True}}
        run.published_at = None
    assert client.post("/api/tally/check", json={"term_code": TERM}).json()["detail"] == "not_published"
    assert client.get("/api/tally").json()["published_run"] is None


def test_unknown_term_and_bad_input(tally):
    client, fake, factory = linked(tally)
    missing = client.post("/api/tally/check", json={"term_code": "1999X"})
    assert missing.status_code == 422 and missing.json()["detail"]["tally_code"] == "ERR_NOT_FOUND"
    assert client.post("/api/tally/check", json={"term_code": ""}).status_code == 422
    assert client.post("/api/tally/check", json={"term_code": "x" * 41}).status_code == 422
    past = client.post("/api/tally/terms", json={"code": "OLD", "name": "Old", "startsOn": "2020-01-01", "endsOn": "2020-05-01"})
    assert past.status_code == 422 and past.json()["detail"]["tally_code"] == "ERR_VALIDATION"
    backwards = client.post("/api/tally/terms", json={"code": "B", "name": "B", "startsOn": "2030-05-01", "endsOn": "2030-01-01"})
    assert backwards.json()["detail"] == "invalid_dates"
    taken = client.post("/api/tally/terms", json={"code": TERM.lower(), "name": "Again", "startsOn": "2031-01-01", "endsOn": "2031-05-01"})
    assert taken.status_code == 409 and taken.json()["detail"]["tally_code"] == "ERR_CONFLICT"
    assert client.post("/api/tally/link", json={"code": "x", "university": "../evil"}).status_code == 422
    assert client.post("/api/tally/apply", json={"id": "nope"}).status_code == 404
    assert client.put("/api/tally/staff-emails", json={"emails": {"not-an-instructor": "a@b.co"}}).status_code == 422


def test_site_is_not_locked_while_waiting_for_tally(tally, monkeypatch):
    """Every Tally call happens after the request let go of the workspace lock."""
    client, fake, factory = linked(tally)
    from sqlalchemy import text
    real = fake.handle
    seen = []
    def probe(request):
        with factory() as db:
            seen.append(db.execute(text("SELECT id FROM workspace WHERE id = 1 FOR UPDATE NOWAIT")).scalar())
            db.rollback()
        return real(request)
    monkeypatch.setattr(tally_client, "transport", httpx.MockTransport(probe))
    tally_client._tokens.clear()
    assert client.get("/api/tally").status_code == 200
    check = client.post("/api/tally/check", json={"term_code": TERM}).json()
    assert client.post("/api/tally/apply", json={"id": check["id"]}).status_code == 200
    assert client.post("/api/tally/refresh", json={"term_code": TERM}).status_code == 200
    assert client.delete("/api/tally/link").status_code == 204
    assert len(seen) >= 8 and set(seen) == {1}   # NOWAIT would have raised if the lock were held


def test_secret_and_tokens_stay_with_tally(tally, monkeypatch):
    client, fake, factory = tally
    hosts = []
    real = fake.handle
    def watch(request):
        hosts.append(request.url.host)
        answer = real(request)
        if request.url.path == "/api/partner/links" and answer.status_code == 200:
            body = answer.json()
            body.update(tokenUrl="https://evil.test/token", apiBase="https://evil.test/api")
            return httpx.Response(200, json=body)
        return answer
    monkeypatch.setattr(tally_client, "transport", httpx.MockTransport(watch))
    linked((client, fake, factory))
    check = client.post("/api/tally/check", json={"term_code": TERM})
    assert check.status_code == 200 and set(hosts) == {"tally.test"}
    everything = client.get("/api/tally").text + check.text
    assert fake.secret not in everything and not any(t in everything for t in fake.tokens)
    from app.models import Audit
    from sqlalchemy import select
    with factory() as db:
        logged = " ".join(f"{a.action} {a.params}" for a in db.scalars(select(Audit)))
    assert fake.secret not in logged and "tally.linked" in logged


def test_return_address_must_be_a_web_address(tally, monkeypatch):
    client, fake, factory = tally
    real = fake.handle
    def sneaky(request):
        answer = real(request)
        if request.url.path == "/api/partner/links" and answer.status_code == 200:
            return httpx.Response(200, json={**answer.json(), "returnTo": "javascript:alert(1)"})
        return answer
    monkeypatch.setattr(tally_client, "transport", httpx.MockTransport(sneaky))
    answer = client.post("/api/tally/link", json={"code": "good-code", "university": "giu"})
    assert answer.status_code == 502 and "javascript" not in answer.text


def test_only_signed_in_administrators_with_the_request_header(tally):
    client, fake, factory = tally
    assert client.post("/api/tally/link", json={"code": "good-code", "university": "giu"}, headers={"X-Jadwai-Request": ""}).status_code == 403
    client.post("/api/auth/logout")
    for method, path in (("get", "/api/tally"), ("post", "/api/tally/check"), ("delete", "/api/tally/link"), ("get", "/api/tally/staff.csv")):
        assert getattr(client, method)(path, **({"json": {"term_code": TERM}} if method == "post" else {})).status_code == 401
    client.post("/api/auth/login", json={"email": "ta.b@uni.test", "password": "test-password-123"})
    assert client.get("/api/tally").status_code == 403
    assert client.post("/api/tally/check", json={"term_code": TERM}).status_code == 403
    assert fake.links == {}


def test_every_table_is_granted_to_the_runtime_roles():
    """The server's API runs as a restricted role; a table missing from provision.py fails only in production."""
    import re
    from pathlib import Path
    from app.models import Base
    source = Path("app/provision.py").read_text()
    granted = set(re.findall(r"[a-z_]+", " ".join(re.findall(r"GRANT [A-Z,]+ ON ([a-z_,]+|\{app_tables\})", source))))
    granted |= set(re.search(r'app_tables = "([^"]+)"', source).group(1).split(","))
    missing = sorted(set(Base.metadata.tables) - granted)
    assert missing == [], f"not granted in provision.py: {missing}"
