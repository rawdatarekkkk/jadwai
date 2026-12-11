import { useState } from "react";
import { api, ApiError } from "./api";
import { Icon, Modal } from "./components";
import { errors, type Word } from "./i18n";

type Summary = {
  version: number; sha256: string;
  sheets: { sheet: string; courses: number }[]; unread_sheets: string[];
  courses: number; skipped_courses: string[]; cohorts: { major: string; semester: string; groups: number; size: number }[];
  groups: number; activities: number; weekly_sessions: { lecture: number; tutorial: number; lab: number };
  instructors: number; named_lecturers: number; placeholder_lecturers: number; placeholder_tas: number;
  rooms: { total: number; halls_100: number; labs: number; slots_per_week: number; large_lecture_sessions: number };
  placeholder_rooms: { halls: number; labs: number; hall_seats: number; lab_seats: number };
  warnings: string[];
  existing: { instructors: number; groups: number; courses: number; activities: number; rooms: number; rules: number; advising_students: number; linked_accounts: number };
};

/** Import the university's staff-planning workbook (one sheet per faculty) as it is: preview first, then create
 *  every staff member, student group, course and teaching activity in one step. Rooms and semester settings stay. */
export function StaffPlanningImport({ t, lang, close, onImported }: { t: (key: Word) => string; lang: "en" | "ar"; close: () => void; onImported: () => Promise<void> }) {
  const ar = lang === "ar", say = (en: string, arText: string) => (ar ? arText : en);
  const [data, setData] = useState(""), [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [replace, setReplace] = useState(false), [extraRooms, setExtraRooms] = useState(true);
  const explain = (code: string) => errors[code]?.[ar ? 1 : 0] || t("unsaved");
  const n = (v: number) => v.toLocaleString(ar ? "ar-EG" : "en-GB");
  const s = summary;
  const hasData = !!s && (s.existing.instructors + s.existing.groups + s.existing.courses + s.existing.activities) > 0;
  const extra = s ? s.placeholder_rooms.halls + s.placeholder_rooms.labs : 0;

  async function choose(file: File | undefined) {
    setSummary(null); setError(""); setData(""); setReplace(false);
    if (!file) return;
    if (!/\.xlsx$/i.test(file.name)) { setError(explain("invalid_xlsx")); return; }
    if (file.size > 3_000_000) { setError(explain("import_row_limit")); return; }
    setBusy(true);
    try {
      const bytes = new Uint8Array(await file.arrayBuffer());
      let binary = "";
      for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      const encoded = btoa(binary);
      setSummary(await api<Summary>("/imports/staff-planning/preview", "POST", { data: encoded }));
      setData(encoded);
    } catch (e) { setError(explain(e instanceof ApiError ? e.code : "connection_failed")); }
    finally { setBusy(false); }
  }

  async function commit() {
    if (!s) return;
    setBusy(true); setError("");
    try {
      await api("/imports/staff-planning/commit", "POST", { data, sha256: s.sha256, replace: hasData && replace, placeholder_rooms: extra > 0 && extraRooms }, s.version);
      await onImported();
      close();
    } catch (e) {
      setError(explain(e instanceof ApiError ? e.code : "connection_failed"));
      if (e instanceof ApiError && e.code === "stale_edit") setSummary(null);
    } finally { setBusy(false); }
  }

  return <Modal title={say("Import the university staff planning", "استيراد خطة توزيع أعضاء هيئة التدريس")} close={() => { if (!busy) close(); }} t={t}>
    <p className="modal-description">{say(
      "Choose the staff-planning workbook as the university sends it (.xlsx, one sheet per faculty). JadwAI reads every course, its lecturers, hours and groups, and shows what it will create before anything is saved. Rooms and semester settings stay as they are.",
      "اختر ملف خطة التوزيع كما ترسله الجامعة (‎.xlsx‎، ورقة لكل كلية). يقرأ JadwAI كل مقرر ومحاضريه وساعاته ومجموعاته، ويعرض ما سينشئه قبل الحفظ. القاعات وإعدادات الفصل تبقى كما هي.")}</p>
    <label>{say("Staff planning workbook (.xlsx)", "ملف خطة التوزيع (‎.xlsx‎)")}
      <input type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" disabled={busy} onChange={e => void choose(e.target.files?.[0])} />
    </label>
    {busy && !s && <p role="status" className="room-type-help">{say("Reading the workbook…", "جارٍ قراءة الملف…")}</p>}
    {error && <div className="error" role="alert">{error}</div>}
    {s && <div className="staff-planning-summary">
      <div className="import-summary valid"><Icon name="check" size={17} />{say(`Read ${s.sheets.length} faculty sheets`, `تمت قراءة ${n(s.sheets.length)} أوراق كليات`)}: {s.sheets.map(x => `${x.sheet} (${n(x.courses)})`).join(", ")}</div>
      {!!s.unread_sheets.length && <p className="room-type-help">{say("Not a staff-planning sheet, skipped: ", "ليست أوراق خطة توزيع، تم تخطيها: ")}{s.unread_sheets.join(", ")}</p>}
      <h3>{say("It will create", "سيتم إنشاء")}</h3>
      <ul>
        <li><strong>{n(s.courses)}</strong> {say("courses", "مقرر")}{!!s.skipped_courses.length && say(` (${s.skipped_courses.length} rows skipped: no students or groups planned)`, ` (تم تخطي ${n(s.skipped_courses.length)} صفوف: بدون طلاب أو مجموعات)`)}</li>
        <li><strong>{n(s.groups)}</strong> {say(`student groups in ${s.cohorts.length} cohorts (semester and programme)`, `مجموعة طلاب في ${n(s.cohorts.length)} دفعة (الفصل والبرنامج)`)}</li>
        <li><strong>{n(s.instructors)}</strong> {say(`staff: ${s.named_lecturers} named lecturers, ${s.placeholder_lecturers} placeholder lecturers (“N.N.” or missing), ${s.placeholder_tas} placeholder TAs (TAs aren't named in the planning)`,
          `عضو هيئة تدريس: ${n(s.named_lecturers)} محاضر بالاسم، ${n(s.placeholder_lecturers)} محاضر مؤقت («N.N.» أو غير مذكور)، ${n(s.placeholder_tas)} معيد مؤقت (المعيدون غير مذكورين في الخطة)`)}</li>
        <li><strong>{n(s.activities)}</strong> {say(`teaching activities = ${n(s.weekly_sessions.lecture + s.weekly_sessions.tutorial + s.weekly_sessions.lab)} weekly sessions (${s.weekly_sessions.lecture} lectures, ${s.weekly_sessions.tutorial} tutorials, ${s.weekly_sessions.lab} labs)`,
          `نشاط تدريسي = ${n(s.weekly_sessions.lecture + s.weekly_sessions.tutorial + s.weekly_sessions.lab)} حصة أسبوعيًا (${n(s.weekly_sessions.lecture)} محاضرة، ${n(s.weekly_sessions.tutorial)} سكشن، ${n(s.weekly_sessions.lab)} معمل)`)}</li>
      </ul>
      <p className="room-type-help">{say("How it reads the planning: a session is 90 minutes, so the weekly hours become the nearest whole number of sessions; each cohort gets as many groups as its largest tutorial-group count; courses offered to several cohorts share their groups.",
        "طريقة القراءة: الحصة 90 دقيقة، فتتحول الساعات الأسبوعية لأقرب عدد صحيح من الحصص؛ كل دفعة تأخذ عدد مجموعات يساوي أكبر عدد سكاشن لها؛ المقررات المشتركة بين دفعات تتشارك مجموعاتها.")}</p>
      <details><summary>{say("Cohorts and groups", "الدفعات والمجموعات")}</summary>
        <table className="source-timetable-table"><thead><tr><th>{say("Programme", "البرنامج")}</th><th>{say("Semester", "الفصل")}</th><th>{say("Groups", "المجموعات")}</th><th>{say("Students per group", "طلاب لكل مجموعة")}</th></tr></thead>
          <tbody>{s.cohorts.map(c => <tr key={`${c.major}-${c.semester}`}><td>{c.major}</td><td>{c.semester}</td><td>{c.groups}</td><td>{c.size}</td></tr>)}</tbody></table>
      </details>
      {!!s.skipped_courses.length && <details><summary>{say("Skipped rows", "الصفوف التي تم تخطيها")}</summary><ul>{s.skipped_courses.map(x => <li key={x}>{x}</li>)}</ul></details>}
      <h3>{say("Rooms", "القاعات")}</h3>
      <p>{say(`Your ${s.rooms.total} rooms include ${s.rooms.halls_100} halls with 100+ seats and ${s.rooms.labs} labs, over ${s.rooms.slots_per_week} periods a week. The planning has ${s.rooms.large_lecture_sessions} lecture sessions needing more than 35 seats and ${s.weekly_sessions.lab} lab sessions.`,
        `قاعاتك (${n(s.rooms.total)}) فيها ${n(s.rooms.halls_100)} مدرج بسعة 100+ و${n(s.rooms.labs)} معمل، على ${n(s.rooms.slots_per_week)} فترة أسبوعيًا. الخطة فيها ${n(s.rooms.large_lecture_sessions)} محاضرة تحتاج أكثر من 35 مقعد و${n(s.weekly_sessions.lab)} حصة معمل.`)}</p>
      {extra > 0 && <label className="checkbox-line"><input type="checkbox" checked={extraRooms} onChange={e => setExtraRooms(e.target.checked)} disabled={busy} />
        {say(`Add ${s.placeholder_rooms.halls ? `${s.placeholder_rooms.halls} placeholder halls (${s.placeholder_rooms.hall_seats} seats)` : ""}${s.placeholder_rooms.halls && s.placeholder_rooms.labs ? " and " : ""}${s.placeholder_rooms.labs ? `${s.placeholder_rooms.labs} placeholder labs (${s.placeholder_rooms.lab_seats} seats)` : ""}, so the timetable fits. They are named “(placeholder)” and you can delete them later.`,
          `إضافة ${s.placeholder_rooms.halls ? `${n(s.placeholder_rooms.halls)} مدرج مؤقت (${n(s.placeholder_rooms.hall_seats)} مقعد)` : ""}${s.placeholder_rooms.halls && s.placeholder_rooms.labs ? " و" : ""}${s.placeholder_rooms.labs ? `${n(s.placeholder_rooms.labs)} معمل مؤقت (${n(s.placeholder_rooms.lab_seats)} مقعد)` : ""} ليتسع الجدول. أسماؤها تنتهي بـ «(placeholder)» ويمكنك حذفها لاحقًا.`)}</label>}
      {extra > 0 && !extraRooms && <div className="error" role="status">{say("Without more rooms the timetable can't be built: there aren't enough halls or labs for all sessions.", "بدون قاعات إضافية لن يمكن إنشاء الجدول: المدرجات أو المعامل لا تكفي كل الحصص.")}</div>}
      {hasData && <div className="error staff-planning-replace">
        <p>{say(`The workspace already has ${n(s.existing.instructors)} staff, ${n(s.existing.groups)} groups and ${n(s.existing.courses)} courses (${n(s.existing.activities)} activities). Importing replaces them`,
          `مساحة العمل بها ${n(s.existing.instructors)} عضو هيئة تدريس و${n(s.existing.groups)} مجموعة و${n(s.existing.courses)} مقرر (${n(s.existing.activities)} نشاط). الاستيراد يستبدلها`)}{[
          s.existing.rules && say(`removes ${s.existing.rules} constraints`, `يحذف ${n(s.existing.rules)} قيد`),
          s.existing.advising_students && say(`removes ${s.existing.advising_students} advising students`, `يحذف ${n(s.existing.advising_students)} طالب إرشاد`),
          s.existing.linked_accounts && say(`unlinks ${s.existing.linked_accounts} student and instructor accounts from their group or staff record`, `يفك ربط ${n(s.existing.linked_accounts)} حساب طالب ومحاضر بمجموعته أو سجله`),
        ].filter(Boolean).map(x => say(", and ", "، و") + x).join("")}{say(". Rooms, semester settings and saved timetables are kept.", ". القاعات وإعدادات الفصل والجداول المحفوظة تبقى.")}</p>
        <label className="checkbox-line"><input type="checkbox" checked={replace} onChange={e => setReplace(e.target.checked)} disabled={busy} />{say("Replace the current staff, groups and courses", "استبدال أعضاء هيئة التدريس والمجموعات والمقررات الحالية")}</label>
      </div>}
    </div>}
    <div className="form-actions">
      <button className="btn white" disabled={busy} onClick={close}>{t("cancel")}</button>
      {s && <button className="btn primary" disabled={busy || (hasData && !replace)} onClick={() => void commit()}>{busy ? t("working") : say("Import", "استيراد")}</button>}
    </div>
  </Modal>;
}
