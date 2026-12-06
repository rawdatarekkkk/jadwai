"""An in-memory Tally that follows the planner brief (5 Dec 2026), for tests and local trials.

Use as an httpx transport: `httpx.MockTransport(FakeTally().handle)`. scripts/fake_tally_server.py serves
the same handler over HTTP for trying the website locally.
"""
import base64
import hashlib
import json
import uuid
from datetime import date

import httpx

FIELDS = {
    "offerings": ({"course_code", "term_code", "course_name"}, set()),
    "tutorial_groups": ({"course_code", "term_code", "tutorial_label"}, {"capacity", "status"}),
    "lecture_groups": ({"course_code", "term_code", "lecture_label", "tutorial_labels"}, {"status"}),
    "assignments": ({"email", "course_code", "term_code", "as"}, {"tutorial_label", "lecture_label", "status"}),
    "timetable": ({"slot_ref", "course_code", "term_code", "tutorial_labels", "lecture_group", "weekday", "start_time",
                   "end_time", "room", "weeks", "status"}, set()),
}
ORDER = ("term", "days_off", "offerings", "tutorial_groups", "lecture_groups", "assignments", "timetable")


def err(status, code, message=""):
    return httpx.Response(status, json={"code": code, "message": message})


class FakeTally:
    def __init__(self, partner_id="partner-1", secret="s3cret", host="https://tally.test"):
        self.partner_id, self.secret, self.host = partner_id, secret, host
        self.codes = {"good-code": "giu"}           # connect codes -> university
        self.links = {}                             # university -> workspace label
        self.tokens = {}                            # token -> university
        self.terms = {}                             # university -> {code: term}
        self.drafts = {}                            # publish id -> draft
        self.state = {}                             # (university, term) -> {kind: {key: row}}
        self.people = {"dr.a@uni.test": "supervisor", "ta.b@uni.test": "staff"}
        self.hold_next = False
        self.paused = None                          # reason, while the administrator has paused publishing
        self.change_before_apply = False            # simulate Tally changing between check and apply
        self.log = []

    # --- helpers
    def basic_ok(self, request):
        header = request.headers.get("authorization", "")
        if not header.startswith("Basic "):
            return False
        return base64.b64decode(header[6:]).decode() == f"{self.partner_id}:{self.secret}"

    def bearer(self, request):
        header = request.headers.get("authorization", "")
        return self.tokens.get(header[7:]) if header.startswith("Bearer ") else None

    def decide(self, publish_id, state, note=None):
        """The Tally administrator approves or declines a held publish."""
        self.drafts[publish_id]["state"] = state
        self.drafts[publish_id]["note"] = note

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.log.append((request.method, path))
        body = json.loads(request.content) if request.content and request.headers.get("content-type", "").startswith("application/json") else None
        if path == "/api/integration/oauth/token" and request.method == "POST":
            form = dict(httpx.QueryParams(request.content.decode()))
            if form.get("client_id") != self.partner_id or form.get("client_secret") != self.secret:
                return httpx.Response(401, json={"error": "invalid_client", "error_description": "bad credentials"})
            if form.get("university") not in self.links:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "not linked"})
            token = uuid.uuid4().hex
            self.tokens[token] = form["university"]
            return httpx.Response(200, json={"access_token": token, "token_type": "Bearer", "expires_in": 900,
                                             "scope": "directory:read timetable:write"})
        if path.startswith("/api/partner/"):
            if not self.basic_ok(request):
                return err(401, "ERR_AUTH")
            if path == "/api/partner/links" and request.method == "POST":
                university = self.codes.pop(body.get("code"), None)
                if university is None or university != body.get("university"):
                    return err(404, "ERR_LINK_INVALID")
                self.links[university] = body.get("workspace", "")
                return httpx.Response(200, json={"university": university, "name": "Test University", "fromTerm": {"code": "2027S", "name": "Spring 2027", "startsOn": "2027-02-01"},
                                                 "tokenUrl": f"{self.host}/api/integration/oauth/token",
                                                 "apiBase": f"{self.host}/api/integration/v1",
                                                 "returnTo": f"{self.host}/admin/planner?linked=1"})
            if path.startswith("/api/partner/links/") and request.method == "DELETE":
                university = path.rsplit("/", 1)[1]
                if university not in self.links:
                    return err(404, "ERR_LINK_INVALID")
                del self.links[university]
                self.tokens = {t: u for t, u in self.tokens.items() if u != university}
                return httpx.Response(204)
            return err(404, "ERR_NOT_FOUND")
        prefix = "/api/integration/v1"
        if not path.startswith(prefix):
            return err(404, "ERR_NOT_FOUND")
        university = self.bearer(request)
        if not university:
            return err(401, "ERR_AUTH")
        rest = path[len(prefix):]
        parts = rest.strip("/").split("/")  # httpx gives the path already decoded
        terms = self.terms.setdefault(university, {})
        if rest == "/source":
            return httpx.Response(200, json={"source": "planner", "thisClient": True, "fromTerm": None, "keptFrom": None,
                                             "paused": None, "terms": [{"code": t["code"], "name": t["name"]} for t in terms.values()]})
        if rest == "/terms" and request.method == "POST":
            code = body["code"]
            if code.lower() in terms:
                return err(409, "ERR_CONFLICT", "code taken")
            if date.fromisoformat(body["startsOn"]) <= date.today():
                return err(422, "ERR_VALIDATION", "must start after today")
            terms[code.lower()] = {**body, "started": False, "lastVersion": 0}
            return httpx.Response(201, json={"code": code, "name": body["name"], "startsOn": body["startsOn"],
                                             "endsOn": body["endsOn"], "started": False, "lastVersion": 0})
        if len(parts) == 3 and parts[0] == "terms" and parts[2] == "publishes" and request.method == "POST":
            term = terms.get(parts[1].lower())
            if not term:
                return err(404, "ERR_NOT_FOUND", "no such term")
            term["lastVersion"] += 1
            pid = uuid.uuid4().hex
            self.drafts[pid] = {"university": university, "term": term["code"], "version": term["lastVersion"],
                                "rows": {}, "state": "draft", "result": None}
            return httpx.Response(201, json={"publishId": pid, "version": term["lastVersion"]})
        if len(parts) == 3 and parts[0] == "terms" and parts[2] == "publishes" and request.method == "GET":
            return httpx.Response(200, json=[{"publishId": p, "version": d["version"], "state": d["state"], "note": d.get("note")}
                                             for p, d in self.drafts.items() if d["university"] == university])
        if len(parts) == 4 and parts[0] == "publishes" and parts[2] == "rows" and request.method == "PUT":
            draft = self.drafts.get(parts[1])
            if not draft:
                return err(404, "ERR_NOT_FOUND")
            if draft["state"] != "draft":
                return err(409, "ERR_CONFLICT", "already published")
            rows = body["rows"]
            if not 1 <= len(rows) <= 1000:
                return err(413, "ERR_TOO_LARGE")
            draft["rows"].setdefault(parts[3], []).extend(rows)
            return httpx.Response(200, json={"kind": parts[3], "rows": len(draft["rows"][parts[3]])})
        if len(parts) == 3 and parts[0] == "publishes" and parts[2] == "check":
            draft = self.drafts.get(parts[1])
            if not draft:
                return err(404, "ERR_NOT_FOUND")
            kinds, not_in = {}, set()
            for kind in ORDER:
                result = {"rows": [], "unchanged": 0}
                for number, row in enumerate(draft["rows"].get(kind, []), start=1):
                    required, optional = FIELDS.get(kind, (set(), set()))
                    keys = set(row)
                    refuse = lambda reason: result["rows"].append({"row": number, "change": "refused", "summary": "", "reason": reason})
                    if not required <= keys or keys - required - optional:
                        refuse("FIELDS")
                    elif kind == "timetable" and row["weekday"] not in ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"):
                        refuse("WEEKDAY")
                    elif kind == "timetable" and not (row["start_time"] < row["end_time"] and row["room"]):
                        refuse("TIME_OR_ROOM")
                    elif row["term_code"].lower() != draft["term"].lower():
                        refuse("TERM_MISMATCH")
                    elif kind == "assignments" and row["email"] not in self.people:
                        not_in.add(row["email"])
                        refuse("NOT_IN_TALLY")
                    else:
                        result["rows"].append({"row": number, "change": "ended" if row.get("status") == "ended" else "created", "summary": ""})
                kinds[kind] = result
            fingerprint = hashlib.sha256(json.dumps(draft["rows"], sort_keys=True).encode()).hexdigest()
            draft["fingerprint"] = fingerprint
            hold = self.hold_next or any(r["change"] == "ended" for k in kinds.values() for r in k["rows"])
            return httpx.Response(200, json={"fingerprint": fingerprint, "expiresAt": "2099-01-01T00:00:00Z", "kinds": kinds,
                                             "sessions": {"created": 13 * sum(r["change"] == "created" for r in kinds["timetable"]["rows"]), "moved": 0, "cancelled": 0},
                                             "notes": [], "needsApproval": hold, "approvalReason": "ends groups" if hold else None,
                                             "notInTally": sorted(not_in)})
        if len(parts) == 3 and parts[0] == "publishes" and parts[2] == "apply":
            draft = self.drafts.get(parts[1])
            if not draft:
                return err(404, "ERR_NOT_FOUND")
            if draft["state"] != "draft":
                return httpx.Response(200 if draft["state"] == "applied" else 202, json=draft["result"])
            if self.paused:
                return err(409, "ERR_SOURCE_PAUSED", self.paused)
            if any(d["term"] == draft["term"] and d["university"] == draft["university"] and d["version"] > draft["version"]
                   and d["state"] != "draft" for d in self.drafts.values()):
                return err(409, "ERR_STALE_VERSION", "a newer version exists")
            if self.change_before_apply:
                self.change_before_apply = False
                draft["fingerprint"] = "fresh-" + draft["fingerprint"]
                return httpx.Response(409, json={"code": "ERR_CHANGED_SINCE_CHECK", "message": "changed",
                                                 "outcome": {"fingerprint": draft["fingerprint"], "kinds": {}, "needsApproval": False, "notInTally": []}})
            if body.get("fingerprint") != draft.get("fingerprint"):
                return err(409, "ERR_STALE_VERSION")
            held = self.hold_next or any(r.get("status") == "ended" for rows in draft["rows"].values() for r in rows)
            draft["state"] = "held" if held else "applied"
            draft["result"] = {"state": draft["state"], "version": draft["version"], "reason": "ends groups" if held else None}
            return httpx.Response(202 if held else 200, json=draft["result"])
        return err(404, "ERR_NOT_FOUND")
