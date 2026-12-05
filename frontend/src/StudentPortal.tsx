import { useEffect, useState } from "react";
import { api, type User, type DataRecord, type ScheduleRun } from "./api";
import { ScheduleGrid } from "./ScheduleGrid";
import { MyAccount } from "./Accounts";
import { Icon, Modal } from "./components";
import { words, type Word } from "./i18n";
import { StudentJai } from "./StudentJai";

type Exam = { course_code: string; course_name: string; date: string; start_time: string; end_time: string; halls: string[]; role: "student" | "invigilator" | "course" };
type MajorSession = { day: string; start: string; end: string; course: string; section: string; type: string; groups: string[]; room: string; mine: boolean };
type Major = { major: string | null; year: number | null; sessions: MajorSession[] };
type Personal = { group?: DataRecord | null; instructor?: DataRecord | null; run: ScheduleRun | null; exams: Exam[] };

/** Read-only personal timetable for students (their group) and instructors (their sessions and invigilation). */
export function StudentPortal({user, lang, setLang, onSignedOut}: {user: User; lang: "en" | "ar"; setLang: (v: "en" | "ar") => void; onSignedOut: () => void}) {
  const [data, setData] = useState<Personal | null>(null);
  const [error, setError] = useState(false), [busy, setBusy] = useState(false), [account, setAccount] = useState(false);
  const ar = lang === "ar", t = (key: Word) => words[lang][key];
  const teacher = user.role === "instructor";
  const [view, setView] = useState<"mine" | "major">("mine"), [major, setMajor] = useState<Major | null>(null);
  useEffect(() => { if (view === "major" && !major) api<Major>("/me/major-schedule").then(setMajor).catch(() => setError(true)); }, [view]);
  async function load() { setBusy(true); setError(false); try { setData(await api("/me/schedule")); } catch { setError(true); } finally { setBusy(false); } }
  useEffect(() => { void load(); }, [user.id, user.group_id, user.instructor_id]);
  const who = teacher ? (data?.instructor ? [data.instructor.name, data.instructor.position && t(data.instructor.position)].filter(Boolean).join(" · ") : ar ? "لم يتم ربط مدرس" : "No instructor linked")
    : data?.group ? [data.group.year && !data.group.name.toLowerCase().startsWith(`year ${data.group.year}`) && `${ar ? "السنة" : "Year"} ${data.group.year}`, data.group.major, data.group.name].filter(Boolean).join(" · ") : ar ? "لم يتم تعيين مجموعة" : "No group assigned";
  return <div className="student-portal">
    <header className="student-header"><a className="student-brand" href="/">JadwAI ✳</a><div className="student-tools"><button className="btn white" onClick={() => setLang(ar ? "en" : "ar")}>{ar ? "English" : "العربية"}</button><button className="btn white" onClick={() => setAccount(true)}>{user.name}</button><button className="btn white" onClick={() => void api("/auth/logout", "POST").then(onSignedOut).catch(() => setError(true))}>{t("signout")}</button></div></header>
    <main className="student-content"><div className="eyebrow">{teacher ? (ar ? "بوابة المدرس" : "INSTRUCTOR PORTAL") : (ar ? "بوابة الطالب" : "STUDENT PORTAL")}</div><h1>{ar ? "جدولك، في مكان واحد." : "Your week, beautifully arranged."}</h1><p>{ar ? `مرحباً ${user.name} — هذا جدولك المنشور.` : `Welcome, ${user.name}. Here’s your published timetable.`}</p>
    {!teacher && <div className="student-view-switch" role="tablist">
      <button role="tab" aria-selected={view === "mine"} className={`btn ${view === "mine" ? "primary" : "white"}`} onClick={() => setView("mine")}>{t("myTimetable")}</button>
      <button role="tab" aria-selected={view === "major"} className={`btn ${view === "major" ? "primary" : "white"}`} onClick={() => setView("major")}>{ar ? "تخصصي" : "My major"}</button>
    </div>}
    {!teacher && view === "major" ? <section className="panel student-major">
      <h2>{major?.major ? `${major.major}${major.year ? (ar ? ` · السنة ${major.year}` : ` · Year ${major.year}`) : ""}` : (ar ? "تخصصي" : "My major")}</h2>
      <p className="room-type-help">{ar ? "كل محاضرات ومعامل وسكاشن تخصصك وسنتك في الجدول المنشور، بالوقت والمكان فقط. حصص مجموعتك مظللة." : "Every lecture, tutorial and lab of your major and year in the published timetable, with time and place only. Your own group's sessions are highlighted."}</p>
      {!major ? <p>{ar ? "جارٍ التحميل…" : "Loading…"}</p> : !major.sessions.length ? <p>{t("notPublished")}</p> :
        [...new Set(major.sessions.map(x => x.day))].map(day => <div key={day} className="major-day"><h3>{ar ? ({Saturday:"السبت",Sunday:"الأحد",Monday:"الاثنين",Tuesday:"الثلاثاء",Wednesday:"الأربعاء",Thursday:"الخميس",Friday:"الجمعة"} as Record<string,string>)[day] ?? day : day}</h3>
          <table className="source-timetable-table"><thead><tr><th>{ar ? "الوقت" : "Time"}</th><th>{ar ? "المقرر" : "Course"}</th><th>{ar ? "النوع" : "Type"}</th><th>{ar ? "الشعبة" : "Section"}</th><th>{ar ? "المجموعات" : "Groups"}</th><th>{ar ? "القاعة" : "Room"}</th></tr></thead>
          <tbody>{major.sessions.filter(x => x.day === day).map((x, i) => <tr key={i} className={x.mine ? "mine" : ""}><td><bdi>{x.start}–{x.end}</bdi></td><td>{x.course}</td><td>{t(x.type as Word) || x.type}</td><td><bdi>{x.section}</bdi></td><td><bdi>{x.groups.join(", ")}</bdi></td><td><bdi>{x.room}</bdi></td></tr>)}</tbody></table></div>)}
    </section> :
    <section className="panel student-timetable"><div className="student-summary"><div><h2>{t("myTimetable")}</h2><p>{who}</p>{data?.run && <small>{data.run.snapshot.term} · {data.run.snapshot.calendar.timezone}</small>}</div><div className="student-tools">{(data?.run || data?.exams.length) && <a className="btn white" href="/api/me/schedule.csv" download><Icon name="arrow" size={16}/>{t("exportCsv")}</a>}<button className="btn white" disabled={busy} onClick={() => void load()}>{busy ? t("working") : ar ? "تحديث" : "Refresh"}</button></div></div>
    {error && <div className="error" role="alert">{ar ? "تعذر تحميل الجدول. حاول مجدداً." : "Couldn’t load your schedule. Try refreshing or signing in again."}<button onClick={onSignedOut}>{ar ? "تسجيل الدخول" : "Sign in"}</button></div>}
    {data?.run ? <>{data.run.stale && <div className="error" role="status">{ar ? "تغيرت المدخلات منذ نشر هذا الجدول. تحقق مع الإدارة." : "Inputs have changed since this timetable was published. Check with your administrator for an update."}</div>}<div className="student-grid-scroll"><ScheduleGrid run={data.run} assignments={data.run.result?.assignments || []} lang={lang}/></div>{!data.run.result?.assignments.length && <p>{ar ? "لا توجد حصص لك في هذا الجدول." : "You have no sessions in this timetable."}</p>}</> : !busy && !error && <div className="student-empty"><Icon name="calendar" size={36}/><h3>{ar ? "جدولك قريباً" : "Your schedule is on its way"}</h3><p>{t("notPublished")}</p></div>}
    </section>}
    {!!data?.exams.length && <section className="panel"><h2>{teacher ? (ar ? "الامتحانات" : "Exams") : t("myExams")}</h2><table className="source-timetable-table"><thead><tr><th>{ar ? "التاريخ" : "Date"}</th><th>{ar ? "الوقت" : "Time"}</th><th>{ar ? "المقرر" : "Course"}</th><th>{t("examHalls")}</th>{teacher && <th>{ar ? "الدور" : "Role"}</th>}</tr></thead><tbody>
      {data.exams.map(e => <tr key={`${e.course_code}-${e.date}-${e.role}`}><td><bdi>{e.date}</bdi></td><td><bdi>{e.start_time}–{e.end_time}</bdi></td><td>{e.course_name} · {e.course_code}</td><td>{e.halls.join(", ")}</td>{teacher && <td>{e.role === "invigilator" ? t("invigilation") : ar ? "امتحان مقررك" : "Your course"}</td>}</tr>)}
    </tbody></table></section>}
    </main>{!teacher && !account && <StudentJai lang={lang}/>}{account && <Modal title={t("myAccount")} close={() => setAccount(false)} t={t}><MyAccount user={user} t={t} lang={lang} onSignedOut={onSignedOut}/></Modal>}
  </div>;
}
