"""Import a GIU staff-planning workbook (one sheet per faculty) from the website.

Each sheet row is one course: code, name, "Offered to" (semester and programme), weekly hours per group
(L lecture, E exercise/tutorial, P practical/lab), intake, number of lecture groups and tutorial/lab
groups, lecturer and the number of TAs needed. Rows without a course code under a course are extra
lecturers of that course. The workspace's rooms and teaching week are kept as they are.

Interpretation (agreed with the workbook's owner, 27 November 2026):
  * an hour is 60 minutes and a session is 90 minutes: weekly minutes = hours x 60, scheduled as the
    nearest whole number of 90-minute sessions (at least one);
  * TAs are not named: "<course> TA k" placeholders, as many as the TA count rounded up;
  * "N.N." or a missing lecturer becomes one placeholder lecturer per course;
  * "Supervised by Dr X" with no lecture hours adds no lecturer (the TAs teach);
  * each cohort ("2nd INF") gets as many student groups as its largest tutorial-group count; a course
    offered to several cohorts ("2nd BA & BI") shares their groups; lecture groups split them evenly.
"""
import base64
import binascii
import hashlib
import io
import math
import re
import zipfile
from collections import Counter, defaultdict
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import delete, select, update

from app.dependencies import administrator, db_session, event, fail, lock_workspace
from app.models import AdvisingStudent, AssignmentLock, CourseCatalog, Record, Rule, User, Workspace
from app.schemas import Strict

router = APIRouter()
PROGRAMMES = {'BA', 'BI', 'ENG', 'INF', 'PHARMA', 'BIO', 'DESIGN', 'ARCH'}


def norm(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def column(header, *names, exact=False, last=False):
    hits = [i for i, h in enumerate(header) if h and any((norm(h).lower() == n.lower()) if exact else (n.lower() in norm(h).lower()) for n in names)]
    return (hits[-1] if last else hits[0]) if hits else None


def number(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return 0.0


def sessions_for(hours):
    """Nearest whole number of 90-minute sessions for `hours` 60-minute hours (at least one)."""
    return max(1, int(hours * 60 / 90 + 0.5)) if hours > 0 else 0


def cohorts_of(offered):
    """'2nd BA & BI' -> [('2', 'BA'), ('2', 'BI')]; '6th ENG ( All Majors)' -> [('6', 'ENG')]."""
    out = []
    for line in re.split(r'\n|/(?=\s*\d)', str(offered or '')):
        line = norm(line)
        m = re.match(r'(\d+)(?:st|nd|rd|th)\b\s*-?\s*(.*)', line, re.I)
        if not m:
            continue
        sem, label = m.group(1), m.group(2)
        label = re.sub(r'\(\s*(all|both) majors?\s*\)', '', label, flags=re.I)
        label = re.sub(r'^core\s+', '', label, flags=re.I)
        label = re.sub(r'\s*-\s*core$', '', label, flags=re.I)
        label = norm(label).upper()
        parts = [p.strip() for p in re.split(r'\s*/\s*|\s+&\s+', label)]
        if len(parts) > 1 and all(p in PROGRAMMES for p in parts):
            out += [(sem, p) for p in parts]
        else:
            out.append((sem, label))
    return out


def read(source):
    """Courses of every faculty sheet. Returns (courses, sheets read, sheets skipped as not staff planning)."""
    from openpyxl import load_workbook
    wb = load_workbook(source, data_only=True, read_only=True)
    courses, used, skipped = [], [], []
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        header = rows[2] if len(rows) > 2 else ()
        c = {'code': column(header, 'Course Code'), 'name': column(header, 'Course Name'), 'offered': column(header, 'Offered to'),
             'hours': column(header, 'Course hours'), 'intake': column(header, 'Intake'), 'adv': column(header, 'Adv.'),
             'other': column(header, 'other Fac.'), 'lg': column(header, 'No. of Lecture Groups'), 'tg': column(header, 'No. of Tuts/Labs Groups'),
             'lecturer': column(header, 'Lecturer', exact=True), 'tas': column(header, 'TAs', exact=True, last=True)}
        if None in (c['code'], c['name'], c['offered'], c['hours'], c['tg']):
            skipped.append(ws.title)
            continue
        used.append(ws.title)
        current = None
        for row in rows[4:]:
            get = lambda k: row[c[k]] if c[k] is not None and c[k] < len(row) else None
            code, name, offered = norm(get('code')), norm(get('name')), get('offered')
            lecturer = norm(get('lecturer'))
            if not code and not (name and offered):
                if current and lecturer and lecturer.lower() not in ('none',):
                    current['lecturers'].append(lecturer)  # an extra lecturer of the course above
                continue
            L, E, P = (number(row[c['hours'] + i]) if c['hours'] + i < len(row) else 0.0 for i in range(3))
            sup = re.match(r'supervised by\s+(.*)', lecturer, re.I)
            lecturers = [] if (not lecturer or lecturer.lower() == 'none' or 'n.n' in lecturer.lower() or (sup and not L)) else [sup.group(1) if sup else lecturer]
            current = {'sheet': ws.title, 'code': code, 'name': name or code, 'offered': norm(offered), 'cohorts': cohorts_of(offered),
                       'L': L, 'E': E, 'P': P, 'students': int(number(get('intake')) + number(get('adv')) + number(get('other'))),
                       'lg': int(number(get('lg'))), 'tg': int(number(get('tg'))), 'lecturers': lecturers,
                       'tas': math.ceil(number(get('tas')) - 1e-9) if number(get('tas')) > 0 else 0}
            courses.append(current)
    return courses, used, skipped


def label_name(label):
    """'BA - FINANCE' -> 'BA - Finance': short programme codes stay in capitals."""
    return ' '.join(w if len(w) <= 3 else w.title() for w in label.split(' '))


def plan(courses):
    """Student groups per cohort, and the activities of every course."""
    need, students = defaultdict(int), defaultdict(int)
    for c in courses:
        k = len(c['cohorts']) or 1
        for co in c['cohorts']:
            need[co] = max(need[co], math.ceil(c['tg'] / k) if c['tg'] else 1)
            students[co] = max(students[co], math.ceil(c['students'] / k))
    groups, used = {}, set()
    for (sem, label), n in sorted(need.items()):
        size = max(1, math.ceil((students[(sem, label)] or 25 * n) / n))
        words = re.findall(r'[A-Z]+', label)
        abbr = (words[0][:6] if len(words) == 1 else ''.join(w[0] for w in words)[:6]) or 'X'
        while f'{abbr}{sem}' in used:  # "6th BA - FA" and "6th BA - Finance" must not share codes
            abbr = abbr[:5] + str(len([u for u in used if u.startswith(abbr[:5])]) + 1)
        used.add(f'{abbr}{sem}')
        groups[(sem, label)] = [{'code': f'{abbr}{sem}-G{i + 1}', 'name': f'{label_name(label)} sem {sem} G{i + 1}'[:100], 'size': size,
                                 'year': (int(sem) + 1) // 2, 'major': label_name(label)[:100]} for i in range(n)]
    acts, codes = [], Counter()
    for idx, c in enumerate(courses):
        base = re.sub(r'\s+', '', c['code']) or f"{c['sheet'][:4].upper()}{idx}"
        codes[base] += 1
        if codes[base] > 1:
            base = f'{base}~{codes[base]}'
        c['key'] = base
        pool = [g for co in c['cohorts'] for g in groups[co]]
        chunks = lambda n: [pool[round(i * len(pool) / n):round((i + 1) * len(pool) / n)] for i in range(n)] if n and pool else []
        for kind, hours, n, tag in (('lecture', c['L'], max(c['lg'], 1) if c['L'] else 0, 'L'), ('tutorial', c['E'], c['tg'], 'T'), ('lab', c['P'], c['tg'], 'P')):
            if not hours or not n:
                continue
            for i, members in enumerate(chunks(min(n, len(pool)))):
                acts.append({'course': c, 'kind': kind, 'code': f'{base}-{tag}{i + 1}', 'groups': members, 'sessions': sessions_for(hours),
                             'planned_minutes': int(hours * 60)})
    return groups, acts


class Unique:
    """Codes are at most 20 characters and unique ignoring case: shorten, then number any clash."""
    def __init__(self, taken=()):
        self.taken = {t.lower() for t in taken}

    def __call__(self, code):
        code, n = code[:20], 1
        while code.lower() in self.taken:
            n += 1
            code = f'{code[:20 - len(str(n)) - 1]}~{n}'
        self.taken.add(code.lower())
        return code


def build(courses, groups, acts):
    """Everything the import creates, with codes made unique: groups, people, catalogue courses and activities."""
    unique = Unique()
    group_rows = [dict(g) for members in groups.values() for g in members]
    people, order = {}, []

    def person(name, sheet, position, code=None):
        if name not in people:
            people[name] = {'key': str(uuid4()), 'name': name[:100], 'code': unique(code or f'S{len(order) + 1:03d}'), 'department': norm(sheet)[:100] or 'Staff', 'position': position}
            order.append(name)
        return people[name]['key']
    catalogue, activities, skipped = [], [], []
    course_codes, activity_codes = Unique(), Unique()
    for c in courses:
        mine = [a for a in acts if a['course'] is c]
        if not mine:
            skipped.append(f"{c['sheet']}: {c['code'] or c['name']}")
            continue
        lecturers = [person(l, c['sheet'], 'doctor') for l in c['lecturers']] or ([person(f"N.N. ({c['key']})", c['sheet'], 'doctor', f"NN-{c['key']}")] if c['L'] else [])
        count = c['tas'] or (1 if (c['E'] or c['P']) and c['tg'] else 0)
        tas = [person(f"{c['key']} TA {i + 1}", c['sheet'], 'ta', f"TA-{c['key']}-{i + 1}") for i in range(count)]
        key = str(uuid4())
        members = sorted({g['code'] for a in mine for g in a['groups']})
        catalogue.append({'key': key, 'name': c['name'][:100], 'code': course_codes(c['key']), 'groups': members,
                          'eligibility': {'lecture': lecturers, 'tutorial': tas if c['E'] else [], 'lab': tas if c['P'] else []}})
        for a in mine:
            activities.append({'course': key, 'name': c['name'][:100], 'code': activity_codes(a['code']), 'activity_type': a['kind'], 'sessions': a['sessions'],
                               'instructors': lecturers if a['kind'] == 'lecture' else tas, 'groups': [g['code'] for g in a['groups']]})
    return group_rows, [people[n] for n in order], catalogue, activities, skipped


def shortage(acts, rooms, slots):
    """Placeholder halls and labs so that big lectures and labs use at most about 80% of the room-slots."""
    seats = lambda a: sum(g['size'] for g in a['groups'])
    big = [a for a in acts if a['kind'] == 'lecture' and seats(a) > 35]
    labs = [a for a in acts if a['kind'] == 'lab']
    usable = max(1, int(slots * 0.8))
    halls_now = sum(1 for r in rooms if r['capacity'] >= 100)
    labs_now = sum(1 for r in rooms if 'lab' in (r.get('room_types') or [r.get('room_type')]))
    need = lambda sessions, now: max(0, math.ceil(sessions / usable) - now) if slots else 0
    return {'halls': need(sum(a['sessions'] for a in big), halls_now), 'hall_seats': max([260] + [seats(a) for a in big]),
            'labs': need(sum(a['sessions'] for a in labs), labs_now), 'lab_seats': max([40] + [seats(a) for a in labs])}


def placeholder_rooms(extra, taken):
    unique = Unique(taken)
    rooms = [{'name': f'Extra hall {i + 1} (placeholder)', 'code': unique(f'XH{i + 1}'), 'capacity': min(extra['hall_seats'], 1000), 'room_type': 'lecture',
              'room_types': ['lecture', 'exam_hall'], 'equipment': ['Projector']} for i in range(extra['halls'])]
    rooms += [{'name': f'Extra lab {i + 1} (placeholder)', 'code': unique(f'XL{i + 1}'), 'capacity': min(extra['lab_seats'], 1000), 'room_type': 'lab',
               'room_types': ['lab'], 'equipment': []} for i in range(extra['labs'])]
    return rooms


class Workbook(Strict):
    """The staff-planning workbook (.xlsx), base64-encoded, of at most about 3 MB."""
    data: str = Field(min_length=1, max_length=4_200_000)


class Commit(Workbook):
    sha256: str = Field(min_length=64, max_length=64)  # the workbook the administrator previewed
    replace: bool = False                              # remove the current staff, groups and courses first
    placeholder_rooms: bool = False                    # add clearly named extra halls and labs where the rooms are too few


def decode(body):
    try:
        raw = base64.b64decode(body.data, validate=True)
        if not zipfile.is_zipfile(io.BytesIO(raw)):
            raise ValueError
        courses, used, unread = read(io.BytesIO(raw))
    except (binascii.Error, ValueError, KeyError, zipfile.BadZipFile, OSError):
        fail(422, 'invalid_xlsx')
    if not courses:
        fail(422, 'not_staff_planning')
    return raw, courses, used, unread


def existing(db):
    count = lambda kind: len(db.scalars(select(Record.id).where(Record.kind == kind)).all())
    return {'instructors': count('instructors'), 'groups': count('groups'), 'courses': len(db.scalars(select(CourseCatalog.id)).all()),
            'activities': count('courses'), 'rooms': count('rooms'), 'rules': len(db.scalars(select(Rule.id)).all()),
            'advising_students': len(db.scalars(select(AdvisingStudent.id)).all()),
            'linked_accounts': len(db.scalars(select(User.id).where((User.group_id.isnot(None)) | (User.instructor_id.isnot(None)))).all())}


def summary(db, raw, courses, used, unread):
    groups, acts = plan(courses)
    group_rows, people, catalogue, activities, skipped = build(courses, groups, acts)
    ws = db.get(Workspace, 1)
    rooms = [r.data for r in db.scalars(select(Record).where(Record.kind == 'rooms'))]
    periods = len(ws.teaching_periods or []) or max(0, (ws.end_hour - ws.start_hour) * 60 // 90)
    slots = len(ws.days or []) * periods
    weekly = Counter()
    for a in acts:
        weekly[a['kind']] += a['sessions']
    big = sum(a['sessions'] for a in acts if a['kind'] == 'lecture' and sum(g['size'] for g in a['groups']) > 35)
    halls = sum(1 for r in rooms if r['capacity'] >= 100)
    labs = sum(1 for r in rooms if 'lab' in (r.get('room_types') or [r.get('room_type')]))
    warnings = []
    if not rooms:
        warnings.append('no_rooms')
    if slots and big > halls * slots:
        warnings.append('too_few_halls')
    if slots and weekly['lab'] > labs * slots:
        warnings.append('too_few_labs')
    per_sheet = Counter(c['sheet'] for c in courses)
    cohorts = [{'major': members[0]['major'], 'semester': sem, 'groups': len(members), 'size': members[0]['size']}
               for (sem, _), members in sorted(groups.items(), key=lambda x: (x[0][1], int(x[0][0])))]
    return {'version': ws.version, 'sha256': hashlib.sha256(raw).hexdigest(), 'sheets': [{'sheet': s, 'courses': per_sheet[s]} for s in used], 'unread_sheets': unread,
            'courses': len(catalogue), 'skipped_courses': skipped, 'cohorts': cohorts, 'groups': len(group_rows), 'activities': len(activities),
            'weekly_sessions': {k: weekly[k] for k in ('lecture', 'tutorial', 'lab')},
            'instructors': len(people), 'named_lecturers': sum(1 for p in people if p['position'] == 'doctor' and not p['name'].startswith('N.N.')),
            'placeholder_lecturers': sum(1 for p in people if p['name'].startswith('N.N.')), 'placeholder_tas': sum(1 for p in people if p['position'] == 'ta'),
            'rooms': {'total': len(rooms), 'halls_100': halls, 'labs': labs, 'slots_per_week': slots, 'large_lecture_sessions': big},
            'placeholder_rooms': shortage(acts, rooms, slots), 'warnings': warnings, 'existing': existing(db)}


@router.post('/api/imports/staff-planning/preview')
def preview_staff_planning(body: Workbook, user=Depends(administrator), db=Depends(db_session)):
    return summary(db, *decode(body))


@router.post('/api/imports/staff-planning/commit', status_code=201)
def commit_staff_planning(body: Commit, request: Request, user=Depends(administrator), db=Depends(db_session)):
    ws = lock_workspace(request, db)
    raw, courses, used, unread = decode(body)
    if hashlib.sha256(raw).hexdigest() != body.sha256:
        fail(409, 'stale_preview')
    current = existing(db)
    if any(current[k] for k in ('instructors', 'groups', 'courses', 'activities')) and not body.replace:
        fail(409, 'academic_data_exists')
    if body.replace:
        # Everything that points at the old staff, groups or courses goes first; rooms and the calendar stay.
        db.execute(delete(AssignmentLock))
        db.execute(delete(Rule))
        db.execute(delete(AdvisingStudent))
        db.execute(update(User).values(group_id=None, instructor_id=None, advising_student_id=None))
        for room in db.scalars(select(Record).where(Record.kind == 'rooms')):
            if room.room.reserved_course_ids:
                room.room.reserved_course_ids = []
        for kind in ('courses', 'instructors', 'groups'):
            for record in db.scalars(select(Record).where(Record.kind == kind)):
                db.delete(record)
            db.flush()
        db.execute(delete(CourseCatalog))
        db.flush()
    groups, acts = plan(courses)
    group_rows, people, catalogue, activities, _ = build(courses, groups, acts)
    taken = {r.code.lower() for r in db.scalars(select(Record).where(Record.kind.in_(('groups', 'instructors', 'courses'))))}
    if taken & ({g['code'].lower() for g in group_rows} | {p['code'].lower() for p in people} | {a['code'].lower() for a in activities}):
        fail(409, 'duplicate_code')
    added = []
    if body.placeholder_rooms:
        rooms = [r.data for r in db.scalars(select(Record).where(Record.kind == 'rooms'))]
        periods = len(ws.teaching_periods or []) or max(0, (ws.end_hour - ws.start_hour) * 60 // 90)
        added = placeholder_rooms(shortage(acts, rooms, len(ws.days or []) * periods), [r['code'] for r in rooms])
        for room in added:
            db.add(Record(id=str(uuid4()), kind='rooms', data=room))
    gid, pid = {}, {}
    for g in group_rows:
        gid[g['code']] = str(uuid4())
        db.add(Record(id=gid[g['code']], kind='groups', data={k: g[k] for k in ('name', 'code', 'size', 'year', 'major')}))
    for p in people:
        pid[p['key']] = str(uuid4())
        db.add(Record(id=pid[p['key']], kind='instructors', data={k: p[k] for k in ('name', 'code', 'department', 'position')}))
    db.flush()
    cid = {}
    for c in catalogue:
        cid[c['key']] = str(uuid4())
        db.add(CourseCatalog(id=cid[c['key']], name=c['name'], code=c['code'], group_ids=[gid[g] for g in c['groups']],
                             eligibility={k: [pid[x] for x in v] for k, v in c['eligibility'].items()}))
    db.flush()
    for a in activities:
        db.add(Record(id=str(uuid4()), kind='courses', data={'course_id': cid[a['course']], 'name': a['name'], 'code': a['code'], 'activity_type': a['activity_type'],
                                                             'sessions': a['sessions'], 'duration': 90, 'eligible_instructors': [pid[x] for x in a['instructors']],
                                                             'group_ids': [gid[g] for g in a['groups']], 'required_equipment': []}))
    event(db, ws, user, 'import.committed', f'staff planning: {len(catalogue)} courses, {len(group_rows)} groups, {len(people)} staff, {len(activities)} activities'
          + (f', {len(added)} placeholder rooms' if added else '') + (' (replaced the previous academic data)' if body.replace else ''), changes_inputs=True)
    db.commit()
    return {'courses': len(catalogue), 'groups': len(group_rows), 'instructors': len(people), 'activities': len(activities),
            'placeholder_rooms': len(added), 'version': ws.version}
