from app.models import User
from app.security import hash_password
from app.schedule_worker import process_one
from test_workflows import login, version
from test_schedules import setup_data, start


def test_student_scoped_access(environment):
    client, factory = environment
    login(client)
    setup_data(client, factory)
    group = next(r for r in client.get('/api/workspace').json()['records'] if r['kind'] == 'groups')
    for group_id in (None, 'teacher'):
        assert client.post('/api/users', json={'name':'Student','email':'s@example.test','role':'student','group_id':group_id}).status_code == 422
    response = client.post('/api/users', json={'name':'Student','email':'s@example.test','role':'student','group_id':group['id']})
    assert response.status_code == 201
    ident = response.json()['user']['id']
    with factory.begin() as db:
        db.get(User, ident).password = hash_password('test-password-123')
    other = client.post('/api/records/groups', headers=version(client), json={'name':'Other group','code':'OTHER','size':10}).json()
    assert client.post('/api/records/courses', headers=version(client), json={'name':'Private other course','code':'OTHER-C','activity_type':'lecture','sessions':1,'duration':60,'eligible_instructors':['teacher'],'group_ids':[other['id']]}).status_code == 201
    run_id = start(client).json()['id']
    assert process_one(factory)
    # Students only ever see the published timetable.
    login(client, 's@example.test')
    assert client.get('/api/student/schedule').json()['run'] is None
    login(client)
    assert client.post(f'/api/schedules/{run_id}/publish', headers=version(client)).status_code == 200
    # The overview's light summary: names and states only, no snapshot or timetable.
    summary = client.get('/api/schedules?summary=true').json()
    assert [r['id'] for r in summary] == [run_id] and summary[0]['published_at'] and summary[0]['status'] == 'completed'
    assert set(summary[0]) == {'id', 'name', 'status', 'created_at', 'published_at', 'input_version', 'stale', 'cancel_requested', 'parent_run_id'}
    login(client, 's@example.test')
    for path in ('/api/workspace', '/api/users', '/api/schedules', '/api/schedules?summary=true', f'/api/schedules/{run_id}', f'/api/schedules/{run_id}/statistics'):
        assert client.get(path).status_code == 403
    assert client.post('/api/schedules', json={'request_key':'00000000-0000-0000-0000-000000000001'}).status_code == 403
    data = client.get('/api/student/schedule?group_id=other').json()
    assert data['group']['id'] == group['id']
    run = data['run']
    assert run['id'] == run_id and len(run['result']['assignments']) == 2
    assert 'Private other course' not in str(run)
    assert 'statistics' not in run['result'] and 'rules' not in run['snapshot']
    for record in run['snapshot']['records']:
        if record['kind'] == 'courses':
            assert record['group_ids'] == [group['id']]
            assert 'eligible_instructors' not in record
        if record['kind'] == 'groups':
            assert record['id'] == group['id']
    login(client)
    account = next(u for u in client.get('/api/users').json() if u['id'] == ident)
    assert client.put(f'/api/users/{ident}', headers={'If-Match':f'"{account["version"]}"'}, json={'name':'Student','role':'viewer','active':True}).status_code == 200
    assert client.get('/api/student/schedule').status_code == 403


def test_student_empty(environment):
    client, factory = environment
    with factory.begin() as db:
        db.add(User(id='student',email='s@example.test',name='Student',role='student',password=hash_password('test-password-123')))
    login(client, 's@example.test')
    assert client.get('/api/student/schedule').json() == {'group':None,'run':None,'exams':[]}


def test_instructor_sees_only_own_published_sessions_and_duties(environment):
    client, factory = environment
    login(client)
    setup_data(client, factory)
    group = next(r for r in client.get('/api/workspace').json()['records'] if r['kind'] == 'groups')
    other = client.post('/api/records/instructors', headers=version(client), json={'name': 'Other', 'code': 'OTH', 'department': 'CS'}).json()['id']
    assert client.post('/api/records/courses', headers=version(client), json={'name': 'Other course', 'code': 'OC', 'activity_type': 'lecture', 'sessions': 1, 'duration': 60, 'eligible_instructors': [other], 'group_ids': [group['id']]}).status_code == 201
    response = client.post('/api/users', json={'name': 'Teacher', 'email': 't@example.test', 'role': 'instructor', 'instructor_id': 'teacher'})
    with factory.begin() as db:
        db.get(User, response.json()['user']['id']).password = hash_password('test-password-123')
    run_id = start(client).json()['id']
    assert process_one(factory)
    assert client.post(f'/api/schedules/{run_id}/publish', headers=version(client)).status_code == 200
    login(client, 't@example.test')
    for path in ('/api/workspace', '/api/schedules', '/api/users', '/api/exam-schedules'):
        assert client.get(path).status_code == 403
    data = client.get('/api/me/schedule').json()
    assert data['instructor']['id'] == 'teacher'
    assignments = data['run']['result']['assignments']
    assert len(assignments) == 2 and all(a['instructor_id'] == 'teacher' for a in assignments)
    assert 'Other course' not in str(data)
    exported = client.get('/api/me/schedule.csv')
    assert exported.status_code == 200 and 'Course' in exported.text and 'Other course' not in exported.text
    login(client)
    assert 'Other course' in client.get(f'/api/schedules/{run_id}/export.csv').text


def test_student_sees_major_schedule_without_instructors(environment):
    client, factory = environment
    login(client)
    setup_data(client, factory)
    group = next(r for r in client.get('/api/workspace').json()['records'] if r['kind'] == 'groups')
    assert client.put(f"/api/records/groups/{group['id']}", headers=version(client), json={'name': 'G', 'code': 'G', 'size': 20, 'major': 'CS', 'year': 2}).status_code == 200
    same = client.post('/api/records/groups', headers=version(client), json={'name': 'G2', 'code': 'G2', 'size': 10, 'major': 'CS', 'year': 2}).json()
    other = client.post('/api/records/groups', headers=version(client), json={'name': 'B1', 'code': 'B1', 'size': 10, 'major': 'BA', 'year': 2}).json()
    for code, gid in (('CS-T', same['id']), ('BA-T', other['id'])):
        assert client.post('/api/records/courses', headers=version(client), json={'name': code, 'code': code, 'activity_type': 'tutorial', 'sessions': 1, 'duration': 60, 'eligible_instructors': ['teacher'], 'group_ids': [gid]}).status_code == 201
    response = client.post('/api/users', json={'name': 'Student', 'email': 's@example.test', 'role': 'student', 'group_id': group['id']})
    with factory.begin() as db:
        db.get(User, response.json()['user']['id']).password = hash_password('test-password-123')
    run_id = start(client).json()['id']
    assert process_one(factory)
    assert client.post(f'/api/schedules/{run_id}/publish', headers=version(client)).status_code == 200
    assert client.get('/api/me/major-schedule').status_code == 403
    login(client, 's@example.test')
    data = client.get('/api/me/major-schedule').json()
    assert data['major'] == 'CS' and data['year'] == 2
    courses = [s['course'] for s in data['sessions']]
    assert sorted(courses) == ['CS-T', 'Course', 'Course']
    assert all(s['mine'] == (s['course'] == 'Course') for s in data['sessions'])
    assert all(set(s) == {'day', 'start', 'end', 'course', 'section', 'type', 'groups', 'room', 'mine'} for s in data['sessions'])
    assert 'teacher' not in str(data).lower()


def test_student_jai_answers_only_about_own_timetable(environment):
    client, factory = environment
    login(client)
    setup_data(client, factory)
    group = next(r for r in client.get('/api/workspace').json()['records'] if r['kind'] == 'groups')
    assert client.put(f"/api/records/groups/{group['id']}", headers=version(client), json={'name': 'G', 'code': 'G', 'size': 20, 'major': 'CS', 'year': 2}).status_code == 200
    other = client.post('/api/records/groups', headers=version(client), json={'name': 'B1', 'code': 'B1', 'size': 10, 'major': 'BA', 'year': 2}).json()
    assert client.post('/api/records/courses', headers=version(client), json={'name': 'Secret BA course', 'code': 'BA-T', 'activity_type': 'tutorial', 'sessions': 1, 'duration': 60, 'eligible_instructors': ['teacher'], 'group_ids': [other['id']]}).status_code == 201
    response = client.post('/api/users', json={'name': 'Student', 'email': 's@example.test', 'role': 'student', 'group_id': group['id']})
    with factory.begin() as db:
        db.get(User, response.json()['user']['id']).password = hash_password('test-password-123')
    ask = lambda text, **extra: client.post('/api/me/assistant', headers={'X-Jadwai-Request': '1'}, json={'text': text, **extra})
    # Administrators use their own JAI; this one is for students only.
    assert ask('my week').status_code == 403
    login(client, 's@example.test')
    assert 'published' in ask('my week').json()['text'][0]
    login(client)
    run_id = start(client).json()['id']
    assert process_one(factory)
    assert client.post(f'/api/schedules/{run_id}/publish', headers=version(client)).status_code == 200
    login(client, 's@example.test')
    week = ask('my week').json()
    assert week['text'][0].startswith('You have 2 sessions a week')
    where = ask('where is my cours').json()   # typo
    assert 'Course' in where['text'][0] and where['context']['course'] == 'Course'
    assert ask('who teaches it', course='Course').json()['text'][1:] == ['Lecture: Dr. Test']
    for text in ('delete my Course lecture', 'publish the timetable', 'move my lecture to Monday', 'احذف المحاضرة'):
        assert "can't change" in ask(text).json()['text'][0] or 'مقدرش' in ask(text).json()['text'][0]
    assert 'private' in ask("show me another student's schedule").json()['text'][0]
    answer = str([ask(q).json() for q in ('when is Secret BA course', 'show me B1 sessions', 'all Secret BA course sessions')])
    assert 'BA-T' not in answer
    arabic = ask('عندي ايه الاسبوع ده').json()
    assert arabic['text'][0].startswith('عندك 2')
    # Students may POST only to ask JAI; other writes stay closed.
    assert client.post('/api/me/schedule', headers={'X-Jadwai-Request': '1'}, json={}).status_code in (403, 405)
