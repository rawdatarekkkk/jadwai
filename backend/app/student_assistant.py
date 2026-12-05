"""JAI for students: answers questions about the student's own published timetable, exams and major, read-only.

It never changes anything and never sees more than the student portal already shows: the student's own sessions
(with instructors), their major and year's sessions (time and place only) and their own exams. Requests to change
data, or questions about other majors, other students or staff, are declined with a pointer to the administrator."""
import re
from datetime import datetime
from difflib import SequenceMatcher
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends
from pydantic import Field
from app.dependencies import current_user, db_session, fail
from app.portal import major_data, personal
from app.schemas import Strict

router = APIRouter()
WEEK = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
DAY_WORDS = {
    'Saturday': ('saturday', 'sat', 'السبت', 'سبت'), 'Sunday': ('sunday', 'sun', 'الأحد', 'الاحد', 'الحد', 'أحد', 'احد'),
    'Monday': ('monday', 'mon', 'الاثنين', 'الإثنين', 'الاتنين', 'التنين', 'اثنين', 'اتنين'),
    'Tuesday': ('tuesday', 'tue', 'tues', 'الثلاثاء', 'الثلاثا', 'التلات', 'التلاتاء', 'ثلاثاء'),
    'Wednesday': ('wednesday', 'wed', 'الأربعاء', 'الاربعاء', 'الأربع', 'الاربع', 'أربعاء', 'اربعاء'),
    'Thursday': ('thursday', 'thu', 'thurs', 'الخميس', 'خميس'), 'Friday': ('friday', 'fri', 'الجمعة', 'الجمعه', 'جمعة'),
}
AR_DAY = {'Saturday': 'السبت', 'Sunday': 'الأحد', 'Monday': 'الاثنين', 'Tuesday': 'الثلاثاء', 'Wednesday': 'الأربعاء', 'Thursday': 'الخميس', 'Friday': 'الجمعة'}
AR_TYPE = {'lecture': 'محاضرة', 'tutorial': 'سكشن', 'lab': 'معمل'}
# Words that ask for a change. Students can only read their timetable, so these are declined.
CHANGE = re.compile(r'\b(create|add|delete|remove|publish|unpublish|generate|regenerate|move|swap|change|edit|update|cancel|approve|reset|'
                    r'reschedule|assign|book|reserve|register|enrol|enroll|drop)\b|'
                    r'احذف|امسح|انشر|غيّر|غيرلي|غير لي|غير جدول|عدل|عدّل|انقل|ضيف|أضف|اضف|احجز|سجلني|الغي|ألغي|بدّل|بدللي|اعمل جدول|انشئ|أنشئ')
OTHERS = re.compile(r"\b(other (major|majors|faculty|faculties|programme|programmes|students?)|another (major|student)|"
                    r"(his|her|their|my friend'?s?) (schedule|timetable)|everyone|all students|staff|instructors?'? schedule)\b|"
                    r'تخصص تاني|تخصص آخر|طالب تاني|طلاب تانيين|جدول صاحبي|جدول زميلي|جدول الدكتور')


class Ask(Strict):
    text: str = Field(min_length=1, max_length=500)
    day: str | None = Field(default=None, max_length=12)       # the day the conversation is about, sent back by the page
    course: str | None = Field(default=None, max_length=200)   # the course the conversation is about


def has(text, *words):
    return any(re.search(r'(?<![\w])' + re.escape(w) + r'(?![\w])', text) for w in words)


def clock(m):
    return f'{m // 60:02d}:{m % 60:02d}'


def minutes(hhmm):
    h, m = hhmm.split(':')
    return int(h) * 60 + int(m)


def my_sessions(teaching):
    if not teaching:
        return []
    records = {r['id']: r for r in teaching['snapshot']['records']}
    out = []
    for a in teaching['result']['assignments']:
        act = records.get(a['activity_id'], {})
        out.append({'day': a['day'], 'start': clock(a['start_minute']), 'end': clock(a['end_minute']), 'course': act.get('name', ''),
                    'section': act.get('code', ''), 'type': act.get('activity_type', ''), 'room': records.get(a['room_id'], {}).get('code', ''),
                    'instructor': records.get(a.get('instructor_id'), {}).get('name', '')})
    return out


def find_day(text, now):
    for day, words in DAY_WORDS.items():
        if has(text, *words):
            return day
    if has(text, 'today', 'tonight', 'النهارده', 'النهاردة', 'اليوم', 'انهارده'):
        return WEEK[now.weekday()]
    if has(text, 'tomorrow', 'بكرة', 'بكره', 'غدا', 'غداً', 'بكرا'):
        return WEEK[(now.weekday() + 1) % 7]
    return None


def words_of(text):
    return re.findall(r'[\w]+', text.lower())


def find_course(text, sessions):
    """The course the text names: by code (BSAD501), by name, or by a close spelling of the name's words."""
    low = text.lower()
    names = {}
    for s in sessions:
        names.setdefault(s['course'], set()).add(s['section'])
    for name, sections in names.items():
        for code in sections:
            stem = code.split('-')[0].lower()
            if code.lower() in low or (len(stem) >= 4 and re.search(r'(?<![\w])' + re.escape(stem) + r'(?![\w])', low)):
                return name
    if not names:
        return None
    said = [w for w in words_of(text) if len(w) >= 3]
    best, score = None, 0.0
    for name in names:
        parts = [w for w in words_of(name) if len(w) >= 3 and w not in ('and', 'the', 'for', 'introduction', 'principles')]
        if not parts:
            continue
        hits = sum(max((SequenceMatcher(None, p, w).ratio() for w in said), default=0) >= 0.8 for p in parts)
        value = hits / len(parts) + (0.5 if name.lower() in low else 0)
        if hits and value > score:
            best, score = name, value
    return best if score >= 0.5 else None


def kind_of(text):
    if has(text, 'lecture', 'lectures', 'محاضرة', 'المحاضرة', 'محاضرات'):
        return 'lecture'
    if has(text, 'tutorial', 'tutorials', 'section', 'sections', 'tut', 'سكشن', 'السكشن', 'سكاشن', 'تمارين'):
        return 'tutorial'
    if has(text, 'lab', 'labs', 'معمل', 'المعمل', 'لاب'):
        return 'lab'
    return None


class Reply:
    def __init__(self, ar):
        self.ar, self.text, self.choices, self.day, self.course = ar, [], [], None, None

    def say(self, en, ar):
        self.text.append(ar if self.ar else en)

    def choice(self, en_label, en_text, ar_label, ar_text):
        self.choices.append({'label': ar_label if self.ar else en_label, 'text': ar_text if self.ar else en_text})

    def kind(self, s):
        return AR_TYPE.get(s['type'], s['type']) if self.ar else s['type'].capitalize()

    def line(self, s, show=('course', 'room', 'instructor'), with_day=False, with_type=True):
        """One session: its type first, so lectures, tutorials and labs are told apart at a glance."""
        parts = [self.kind(s)] if with_type else []
        if with_day:
            parts.append(AR_DAY[s['day']] if self.ar else s['day'])
        parts.append(f"{s['start']}–{s['end']}")
        parts.append(f"{s['course']} ({s['section']})" if 'course' in show else s['section'])
        whole = False
        if 'groups' in show and s.get('groups'):
            whole = len(s['groups']) > 2 and set(s['groups']) >= getattr(self, 'cohort', set())
            parts.append(('كل المجموعات' if self.ar else 'all groups') if whole else ', '.join(s['groups']))
        if 'room' in show and s['room']:
            parts.append(('قاعة ' if self.ar else 'room ') + s['room'])
        if 'instructor' in show and s.get('instructor'):
            parts.append(s['instructor'])
        if s.get('mine') and 'groups' in show and not whole:
            parts.append('مجموعتك' if self.ar else 'your group')
        return ' · '.join(parts)

    def grouped(self, rows, show, rank):
        """Sessions under a heading per type (lectures, then tutorials, then labs), each in week order."""
        heads = {'lecture': ('Lectures', 'المحاضرات'), 'tutorial': ('Tutorials', 'السكاشن'), 'lab': ('Labs', 'المعامل')}
        for kind in sorted({s['type'] for s in rows}, key=lambda k: (list(heads).index(k) if k in heads else 9, k)):
            part = sorted((s for s in rows if s['type'] == kind), key=lambda s: (rank.get(s['day'], 9), s['start']))
            en, ar = heads.get(kind, (kind.capitalize(), kind))
            self.text.append(f"{ar if self.ar else en} ({len(part)}):")
            self.text += [self.line(s, show=show, with_day=True, with_type=False) for s in part]

    def data(self):
        return {'text': self.text, 'choices': self.choices[:4], 'context': {'day': self.day, 'course': self.course}}


def order(calendar):
    return {d: i for i, d in enumerate(calendar.get('days', []))}


def help_choices(r):
    r.choice("What do I have today?", "What do I have today?", "عندي إيه النهارده؟", "عندي إيه النهارده؟")
    r.choice("My next class", "What is my next class?", "المحاضرة الجاية", "إيه المحاضرة الجاية؟")
    r.choice("My days off", "Which days am I free?", "أيام الإجازة", "أنهي أيام أنا فاضي؟")
    r.choice("My exams", "When are my exams?", "امتحاناتي", "امتى امتحاناتي؟")


def answer(text, ctx_day, ctx_course, owner, teaching, exams, major, now, ar):
    r = Reply(ar)
    # "والاثنين" (and Monday): drop the joined "and" so the day is found.
    low = re.sub(r'(?<![\w])و(?=ال)', '', text.lower().strip())
    mine = my_sessions(teaching)
    calendar = teaching['snapshot']['calendar'] if teaching else {}
    rank = order(calendar)
    sort = lambda xs: sorted(xs, key=lambda s: (rank.get(s['day'], 9), s['start']))
    if CHANGE.search(low):
        r.say("I can only answer questions about your own timetable and exams; I can't change anything. For a change, such as another group, a clash or a missing course, please contact your administrator.",
              "أقدر أجاوب بس على أسئلة عن جدولك وامتحاناتك، ومقدرش أغير أي حاجة. لو محتاج تغيير زي مجموعة تانية أو تعارض أو مقرر ناقص، كلم الإدارة.")
        help_choices(r)
        return r
    if OTHERS.search(low):
        r.say("I can only show your own timetable and the sessions of your own major and year (time and place only). Other students', majors' and staff timetables are private.",
              "أقدر أعرض جدولك بس وحصص تخصصك وسنتك (الوقت والمكان بس). جداول الطلاب التانيين والتخصصات التانية والدكاترة خاصة.")
        return r
    if owner is None:
        r.say("Your account isn't linked to a student group yet, so I can't find your timetable. Please ask your administrator to link it.",
              "حسابك لسه مش مربوط بمجموعة، فمش لاقي جدولك. اطلب من الإدارة تربطه.")
        return r
    if not low or has(low, 'hi', 'hello', 'hey', 'help', 'مرحبا', 'اهلا', 'أهلا', 'سلام', 'ازيك', 'مساعدة') and len(words_of(low)) <= 3:
        r.say("Hi! I'm JAI. I can tell you about your own timetable: what you have on a day, your next class, where and when a course is, who teaches it, your free days and your exams. I can't change anything.",
              "أهلاً! أنا JAI. أقدر أقولك عن جدولك: عندك إيه في يوم معين، المحاضرة الجاية، مكان وميعاد أي مقرر، مين بيدرسه، أيامك الفاضية وامتحاناتك. مقدرش أغير أي حاجة.")
        help_choices(r)
        return r

    day = find_day(low, now)
    named = find_course(text, mine + (major or {}).get('sessions', []))
    # "where is it?", "who teaches it?": the course talked about before.
    course = named or (ctx_course if not day and has(low, 'it', 'its', "it's", 'that', 'this course', 'هو', 'هي', 'ده', 'دي', 'المادة دي') else None)
    kind = kind_of(low)
    r.course = course or ctx_course
    r.day = day or ctx_day

    # Exams
    if has(low, 'exam', 'exams', 'midterm', 'midterms', 'final', 'finals', 'quiz', 'quizzes', 'امتحان', 'امتحانات', 'الامتحان', 'الامتحانات', 'امتحاني', 'امتحاناتي', 'ميدترم', 'فاينال', 'كويز', 'اختبار'):
        rows = [e for e in exams if not course or e['course_name'] == course or course.lower() in e['course_name'].lower()]
        if has(low, 'final', 'finals', 'فاينال'):
            rows = [e for e in rows if 'final' in e.get('label', '').lower()] or rows
        if not exams:
            r.say("No exam timetable has been published for you yet.", "لسه مفيش جدول امتحانات منشور ليك.")
        elif not rows:
            r.say(f"I couldn't find a published exam for {course}.", f"مش لاقي امتحان منشور لـ {course}.")
        else:
            r.say("Your exams:" if len(rows) > 1 else "Your exam:", "امتحاناتك:" if len(rows) > 1 else "امتحانك:")
            for e in rows:
                halls = ', '.join(e['halls'])
                r.text.append(f"{e['date']} · {e['start_time']}–{e['end_time']} · {e['course_name']} ({e.get('label', '')})" + (f" · {'قاعة' if ar else 'hall'} {halls}" if halls else ''))
        return r

    if not teaching:
        r.say("Your timetable hasn't been published yet. Check back once your administrator publishes it.",
              "جدولك لسه ما اتنشرش. ارجع تاني بعد ما الإدارة تنشره.")
        return r

    # Another group of the student's own major and year: time and place only.
    cohort = {g for s in (major or {}).get('sessions', []) for g in s['groups']}
    r.cohort = cohort
    asked_group = next((g for g in sorted(cohort, key=len, reverse=True) if re.search(r'(?<![\w-])' + re.escape(g.lower()) + r'(?![\w-])', low)), None)
    if asked_group and asked_group != owner.data.get('code'):
        rows = [s for s in major['sessions'] if asked_group in s['groups'] and (not course or s['course'] == course) and (not day or s['day'] == day) and (not kind or s['type'] == kind)]
        if not rows:
            r.say(f"{asked_group} has no matching sessions.", f"{asked_group} مالهاش حصص بالشكل ده.")
        else:
            r.say(f"{asked_group} (time and place only):", f"{asked_group} (الوقت والمكان بس):")
            r.grouped(rows, ('course', 'room'), rank)
        return r
    if re.search(r'(?<![\w])[a-z]{2,5}\d*-g\d+(?![\w])', low) and not asked_group:
        r.say("I can only show groups of your own major and year.", "أقدر أعرض مجموعات تخصصك وسنتك بس.")
        return r

    # Other sections of a course in the student's major (e.g. to know when other tutorials are).
    if course and has(low, 'other', 'others', 'all', 'every', 'تانية', 'تاني', 'التانية', 'كل', 'باقي', 'major', 'تخصص'):
        rows = [s for s in (major or {}).get('sessions', []) if s['course'] == course and (not kind or s['type'] == kind) and (not day or s['day'] == day)]
        if rows:
            r.say(f"All {course} sessions in your major and year (time and place only):", f"كل حصص {course} في تخصصك وسنتك (الوقت والمكان بس):")
            r.grouped(rows, ('groups', 'room'), rank)
            return r

    # Who teaches
    if has(low, 'who', 'teacher', 'instructor', 'doctor', 'professor', 'dr', 'ta', 'مين', 'الدكتور', 'دكتور', 'المعيد', 'معيد', 'بيدرس', 'بيشرح'):
        rows = [s for s in mine if (not course or s['course'] == course) and (not kind or s['type'] == kind)]
        if not course:
            r.say("Which course? For example: “who teaches " + (mine[0]['course'] if mine else 'Mathematics') + "?”",
                  "أنهي مقرر؟ مثلاً: «مين بيدرس " + (mine[0]['course'] if mine else 'Mathematics') + "؟»")
            for name in sorted({s['course'] for s in mine})[:4]:
                r.choice(name, f"Who teaches {name}?", name, f"مين بيدرس {name}؟")
            return r
        teachers = sorted({(s['type'], s['instructor']) for s in rows if s['instructor']})
        if not teachers:
            r.say(f"The published timetable doesn't name an instructor for {course}.", f"الجدول المنشور مش مكتوب فيه مين بيدرس {course}.")
        else:
            r.say(f"{course}:", f"{course}:")
            r.text += [f"{AR_TYPE.get(t, t) if ar else t.capitalize()}: {who}" for t, who in teachers]
        return r

    # Next / current class
    if has(low, 'next', 'now', 'current', 'right now', 'الجاية', 'الجايه', 'دلوقتي', 'دلوقت', 'التالية', 'الحالية', 'الجاي'):
        today, minute = WEEK[now.weekday()], now.hour * 60 + now.minute
        if has(low, 'now', 'current', 'right now', 'دلوقتي', 'دلوقت', 'الحالية') and not has(low, 'next', 'الجاية', 'الجايه', 'الجاي', 'التالية'):
            current = [s for s in mine if s['day'] == today and minutes(s['start']) <= minute < minutes(s['end'])]
            if current:
                r.say("Right now you have:", "عندك دلوقتي:")
                r.text += [r.line(s) for s in current]
                return r
        for step in range(8):
            d = WEEK[(now.weekday() + step) % 7]
            rows = sorted((s for s in mine if s['day'] == d and (step or minutes(s['start']) > minute) and (not course or s['course'] == course)), key=lambda s: s['start'])
            if rows:
                when = ('today' if step == 0 else 'tomorrow' if step == 1 else f'on {d}') if not ar else ('النهارده' if step == 0 else 'بكرة' if step == 1 else f'يوم {AR_DAY[d]}')
                r.say(f"Your next class is {when}:", f"المحاضرة الجاية {when}:")
                r.text.append(r.line(rows[0]))
                r.day = d
                return r
        r.say("You have no upcoming classes in your timetable.", "مفيش محاضرات جاية في جدولك.")
        return r

    # Free days and free time
    if has(low, 'free', 'off', 'day off', 'days off', 'break', 'gap', 'gaps', 'empty', 'فاضي', 'فاضية', 'إجازة', 'اجازة', 'أجازة', 'راحة', 'فراغ', 'بريك'):
        if day:
            rows = sorted((s for s in mine if s['day'] == day), key=lambda s: s['start'])
            name = AR_DAY[day] if ar else day
            if not rows:
                r.say(f"You have no classes on {day}; the whole day is free.", f"مفيش محاضرات يوم {name}؛ اليوم كله فاضي.")
                return r
            gaps = [(a['end'], b['start']) for a, b in zip(rows, rows[1:]) if minutes(b['start']) - minutes(a['end']) >= 30]
            r.say(f"On {day} your classes run {rows[0]['start']}–{rows[-1]['end']}.", f"يوم {name} محاضراتك من {rows[0]['start']} لـ {rows[-1]['end']}.")
            if gaps:
                r.say("Free time between classes: " + ', '.join(f'{a}–{b}' for a, b in gaps) + '.', "وقت فاضي بين المحاضرات: " + '، '.join(f'{a}–{b}' for a, b in gaps) + '.')
            else:
                r.say("There are no breaks of 30 minutes or more between them.", "مفيش بريك 30 دقيقة أو أكتر بينهم.")
            return r
        busy = {s['day'] for s in mine}
        free = [d for d in calendar.get('days', []) if d not in busy]
        if free:
            r.say("Teaching days with no classes for you: " + ', '.join(free) + '.', "أيام مفيهاش محاضرات ليك: " + '، '.join(AR_DAY[d] for d in free) + '.')
        else:
            r.say("You have classes on every teaching day.", "عندك محاضرات كل أيام الدراسة.")
        return r

    # A course: when and where
    if course:
        rows = sort([s for s in mine if s['course'] == course and (not kind or s['type'] == kind) and (not day or s['day'] == day)])
        if not rows:
            others = [s for s in (major or {}).get('sessions', []) if s['course'] == course]
            if others:
                r.say(f"{course} isn't in your own timetable, but your major has it. Ask “all {course} sessions” to see its times and places.",
                      f"{course} مش في جدولك، بس موجود في تخصصك. اسأل «كل حصص {course}» عشان تشوف مواعيدها وأماكنها.")
                r.choice(f"All {course} sessions", f"all {course} sessions", f"كل حصص {course}", f"كل حصص {course}")
            else:
                r.say(f"You have no {course} sessions" + (f" on {day}." if day else "."), f"مفيش حصص {course} عندك" + (f" يوم {AR_DAY[day]}." if day else "."))
            return r
        r.say(f"Your {course} sessions:", f"حصص {course} بتاعتك:")
        r.grouped(rows, ('course', 'room', 'instructor'), rank)
        r.choice("Other sections", f"all other {course} sessions", "سكاشن تانية", f"كل حصص {course} التانية")
        return r

    # A day
    if day:
        rows = sorted((s for s in mine if s['day'] == day and (not kind or s['type'] == kind)), key=lambda s: s['start'])
        name = AR_DAY[day] if ar else day
        if not rows:
            r.say(f"You have no classes on {day}." if day in calendar.get('days', []) else f"{day} isn't a teaching day.",
                  f"مفيش محاضرات يوم {name}." if day in calendar.get('days', []) else f"يوم {name} مش يوم دراسة.")
        else:
            first = 'first' if has(low, 'first', 'start', 'earliest', 'أول', 'اول', 'بدري') else 'last' if has(low, 'last', 'end', 'finish', 'latest', 'آخر', 'اخر', 'بخلص') else None
            if first:
                s = rows[0] if first == 'first' else rows[-1]
                r.say(f"Your {first} class on {day}:", f"{'أول' if first == 'first' else 'آخر'} محاضرة يوم {name}:")
                r.text.append(r.line(s))
            else:
                r.say(f"On {day} you have {len(rows)} session{'s' if len(rows) != 1 else ''}:", f"يوم {name} عندك {len(rows)} حصص:")
                r.text += [r.line(s) for s in rows]
        nxt = calendar.get('days', [])
        if day in nxt and nxt.index(day) + 1 < len(nxt):
            after = nxt[nxt.index(day) + 1]
            r.choice(f"And {after}?", f"and {after}?", f"و{AR_DAY[after]}؟", f"و{AR_DAY[after]}؟")
        return r

    # The week
    if has(low, 'week', 'schedule', 'timetable', 'how many', 'count', 'total', 'summary', 'all my', 'الأسبوع', 'الاسبوع', 'جدولي', 'جدول', 'كام', 'كل محاضراتي', 'ملخص'):
        by_day = {}
        for s in mine:
            by_day.setdefault(s['day'], []).append(s)
        r.say(f"You have {len(mine)} sessions a week on {len(by_day)} days:", f"عندك {len(mine)} حصة في الأسبوع على {len(by_day)} أيام:")
        for d in sorted(by_day, key=lambda d: rank.get(d, 9)):
            rows = sorted(by_day[d], key=lambda s: s['start'])
            r.text.append(f"{AR_DAY[d] if ar else d}: {len(rows)} · {rows[0]['start']}–{rows[-1]['end']}")
        return r

    r.say("I'm not sure what you mean. I can tell you what you have on a day, your next class, where and when a course is, who teaches it, your free days and your exams.",
          "مش متأكد قصدك إيه. أقدر أقولك عندك إيه في يوم معين، المحاضرة الجاية، مكان وميعاد أي مقرر، مين بيدرسه، أيامك الفاضية وامتحاناتك.")
    help_choices(r)
    return r


@router.post('/api/me/assistant')
def ask(body: Ask, user=Depends(current_user), db=Depends(db_session)):
    if user.role != 'student':
        fail(403, 'permission_denied')
    owner, teaching, exams = personal(db, user)
    major = major_data(db, user) if owner else None
    zone = (teaching or {}).get('snapshot', {}).get('calendar', {}).get('timezone') or 'Africa/Cairo'
    try:
        now = datetime.now(ZoneInfo(zone))
    except Exception:
        now = datetime.now(ZoneInfo('UTC'))
    ar = bool(re.search(r'[؀-ۿ]', body.text))
    ctx_day = body.day if body.day in WEEK else None
    return answer(body.text, ctx_day, body.course, owner, teaching, exams, major, now, ar).data()
