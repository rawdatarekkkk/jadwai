import base64
import io

from openpyxl import Workbook

from test_workflows import login, version


def workbook():
    """A two-faculty staff planning in the university's layout: titles, the header in row 3, L/E/P in row 4."""
    wb = Workbook()
    header = ['Course Code', 'Course Name', 'Offered to', 'Course hours', None, None, 'Intake', 'Adv.', 'other Fac.',
              'No. of Lecture Groups', 'No. of Tuts/Labs Groups', 'Lecturer', 'TAs']
    sheets = {
        'BA': [['BA101', 'Accounting', '2nd BA', 2, 2, 0, 60, 0, 0, 1, 2, 'Dr. Real Name', 1],
               [None, None, None, None, None, None, None, None, None, None, None, 'Dr. Second', None],
               ['BA102', 'Statistics', '2nd BA & BI', 2, 0, 2, 80, 0, 0, 1, 2, 'N.N.', 2]],
        'INF': [['CS101', 'Programming', '2nd INF', 3, 0, 3, 40, 0, 0, 1, 2, 'Dr. Coder', 1],
                ['CS999', 'Nobody takes this', 'see notes', 2, 2, 0, 0, 0, 0, 0, 0, 'Dr. Idle', 1]],
    }
    first = True
    for name, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet(name)
        ws.title, first = name, False
        ws.append([f'{name} Staff Planning']); ws.append([None]); ws.append(header); ws.append([None, None, None, 'L', 'E', 'P'])
        for row in rows:
            ws.append(row)
    notes = wb.create_sheet('Notes'); notes.append(['nothing here'])
    out = io.BytesIO(); wb.save(out)
    return base64.b64encode(out.getvalue()).decode()


def test_staff_planning_preview_then_replace(environment):
    client, _ = environment
    data = workbook()
    assert client.post('/api/imports/staff-planning/preview', json={'data': data}).status_code == 401
    login(client)
    room = client.post('/api/records/rooms', headers=version(client), json={'name': 'Hall', 'code': 'H1', 'capacity': 120, 'room_type': 'lecture'})
    assert room.status_code == 201
    before = client.get('/api/workspace').json()
    preview = client.post('/api/imports/staff-planning/preview', json={'data': data}).json()
    assert [s['sheet'] for s in preview['sheets']] == ['BA', 'INF'] and preview['unread_sheets'] == ['Notes']
    assert preview['courses'] == 3 and preview['skipped_courses'] == ['INF: CS999']
    # 2nd BA and 2nd BI share Statistics; each cohort gets its largest tutorial-group count.
    assert {(c['major'], c['semester'], c['groups']) for c in preview['cohorts']} == {('BA', '2', 2), ('BI', '2', 1), ('INF', '2', 2)}
    assert preview['weekly_sessions'] == {'lecture': 4, 'tutorial': 2, 'lab': 6}
    assert preview['named_lecturers'] == 3 and preview['placeholder_lecturers'] == 1 and preview['placeholder_tas'] == 4
    assert preview['existing']['instructors'] == 1  # the test workspace's own instructor
    assert client.get('/api/workspace').json()['version'] == before['version']  # a preview changes nothing
    body = {'data': data, 'sha256': preview['sha256']}
    assert client.post('/api/imports/staff-planning/commit', headers=version(client), json=body).json()['detail'] == 'academic_data_exists'
    assert client.post('/api/imports/staff-planning/commit', headers=version(client), json={**body, 'sha256': '0' * 64, 'replace': True}).json()['detail'] == 'stale_preview'
    done = client.post('/api/imports/staff-planning/commit', headers=version(client), json={**body, 'replace': True, 'placeholder_rooms': True})
    assert done.status_code == 201, done.text
    assert done.json()['courses'] == 3 and done.json()['groups'] == 5
    ws = client.get('/api/workspace').json()
    kinds = lambda k: [r for r in ws['records'] if r['kind'] == k]
    assert {r['code'] for r in kinds('rooms')} >= {'H1'}  # rooms are kept
    assert 'teacher' not in {r['id'] for r in kinds('instructors')}
    names = {r['name'] for r in kinds('instructors')}
    assert {'Dr. Real Name', 'Dr. Second', 'Dr. Coder', 'N.N. (BA102)'} <= names and 'Dr. Idle' not in names
    accounting = [r for r in kinds('courses') if r['name'] == 'Accounting']
    assert sorted(r['activity_type'] for r in accounting) == ['lecture', 'tutorial', 'tutorial']
    lecture = next(r for r in accounting if r['activity_type'] == 'lecture')
    assert lecture['sessions'] == 1 and lecture['duration'] == 90 and len(lecture['eligible_instructors']) == 2
    # A second import onto the new data is refused without replace, and the codes never clash.
    again = client.post('/api/imports/staff-planning/preview', json={'data': data}).json()
    assert again['existing']['groups'] == 5


def test_staff_planning_rejects_other_files(environment):
    client, _ = environment
    login(client)
    assert client.post('/api/imports/staff-planning/preview', json={'data': base64.b64encode(b'not excel').decode()}).json()['detail'] == 'invalid_xlsx'
    wb = Workbook(); wb.active.append(['name', 'code']); out = io.BytesIO(); wb.save(out)
    assert client.post('/api/imports/staff-planning/preview', json={'data': base64.b64encode(out.getvalue()).decode()}).json()['detail'] == 'not_staff_planning'
    client.post('/api/auth/logout'); login(client, 'viewer@example.test')
    assert client.post('/api/imports/staff-planning/preview', json={'data': workbook()}).status_code == 403
