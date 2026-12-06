import { useEffect, useState } from "react";
import { api, ApiError } from "./api";

/** Tally is an attendance system: JadwAI sends it the published teaching timetable as its "planner". */
type Lang = "en" | "ar";
type Staff = { id: string; name: string; code: string; position: string | null; email: string };
type Counts = { created: number; changed: number; ended: number; refused: number; unchanged: number };
export type Summary = { kinds: Record<string, Counts>; refused: { kind: string; row: Record<string, string>; reason: string; summary: string }[] };
export type TallyPublish = {
  id: string; term_code: string; publish_id: string; version: number | null; state: string; note: string | null;
  created_at: string; applied_at: string | null; counts: Record<string, number>;
  summary: Summary;
  outcome: { needsApproval?: boolean; approvalReason?: string | null; notInTally?: string[]; sessions?: unknown; notes?: unknown[] } | null;
  problems?: { missing_emails: { id: string; name: string; code: string }[] };
  ended?: Record<string, number>; rechecked?: boolean;
};
export type TallyStatus = {
  configured: boolean; workspace: string; term: string; start_date: string | null; end_date: string | null;
  link: { university: string; name: string; from_term: string | null; linked_at: string } | null;
  published_run: { id: string; name: string | null; published_at: string } | null;
  staff: Staff[]; publishes: TallyPublish[];
  source: { terms?: { code: string; name?: string; startsOn?: string; started?: boolean }[]; paused?: { at: string; reason: string } | null; keptFrom?: string | null } | null;
  source_error: { code: string; message: string } | null;
};

const say = (lang: Lang) => (en: string, ar: string) => (lang === "ar" ? ar : en);

/** Tally's error codes in plain words; anything else is shown with Tally's own message. */
export function tallyMessage(code: string | undefined, message: string | undefined, lang: Lang) {
  const tr = say(lang);
  const known: Record<string, [string, string]> = {
      UNREACHABLE: ["Tally can't be reached right now. Try again in a few minutes.", "تعذّر الوصول إلى Tally الآن. حاول بعد دقائق."],
      BAD_RESPONSE: ["Tally sent an answer JadwAI could not read. Try again later.", "أرسل Tally رداً تعذّرت قراءته. حاول لاحقاً."],
      HTTP_502: ["Tally is having a problem right now. Try again in a few minutes.", "يواجه Tally مشكلة الآن. حاول بعد دقائق."],
      HTTP_503: ["Tally is having a problem right now. Try again in a few minutes.", "يواجه Tally مشكلة الآن. حاول بعد دقائق."],
      ERR_NOT_FOUND: ["Tally has no term with this code.", "لا يوجد في Tally فصل بهذا الرمز."],
      ERR_CONFLICT: ["Tally already has this, or is busy with another import. Try again in a moment.", "لدى Tally هذا بالفعل أو أنه مشغول باستيراد آخر. حاول بعد لحظة."],
      ERR_AUTH: ["Tally refused JadwAI's partner credentials.", "رفض Tally بيانات اعتماد JadwAI."],
      ERR_CHANGED_SINCE_CHECK: ["Tally changed since the check. Check again.", "تغيّر Tally منذ الفحص. افحص مجدداً."],
      ERR_LINK_INVALID: ["This connect link was already used, cancelled or is older than 7 days. Start again from Tally.", "رابط الربط مستخدم أو ملغى أو أقدم من 7 أيام. ابدأ من جديد في Tally."],
      ERR_NOT_THE_SOURCE: ["Tally does not take this term from JadwAI.", "لا يأخذ Tally هذا الفصل من JadwAI."],
      ERR_SOURCE_PAUSED: ["Tally's administrator has paused updates from JadwAI.", "أوقف مسؤول Tally التحديثات من JadwAI مؤقتاً."],
      ERR_TERM_MANUAL: ["This term is managed by hand in Tally.", "هذا الفصل يُدار يدوياً في Tally."],
      ERR_STALE_VERSION: ["A newer publish exists in Tally. Check again.", "يوجد نشر أحدث في Tally. افحص مجدداً."],
      invalid_client: ["Tally refused JadwAI's partner credentials.", "رفض Tally بيانات اعتماد JadwAI."],
      invalid_grant: ["The university disconnected JadwAI in Tally. Disconnect here, then connect again from Tally.", "فصلت الجامعة JadwAI في Tally. افصل هنا ثم اربط مجدداً من Tally."],
  };
  const k = code ? known[code] : undefined;
  return k ? tr(...k) : `Tally: ${message || code || ""}`.trim();
}

function problem(e: unknown, lang: Lang) {
  const tr = say(lang);
  if (!(e instanceof ApiError)) return tr("Something went wrong. Please try again.", "حدث خطأ. حاول مجدداً.");
  const d = e.details as { tally_code?: string; message?: string };
  if (e.code === "tally_error") return tallyMessage(d.tally_code, d.message, lang);
  const own: Record<string, [string, string]> = {
    tally_not_configured: ["Tally is not set up on this server.", "Tally غير مُعدّ على هذا الخادم."],
    tally_not_linked: ["No Tally university is connected.", "لا توجد جامعة مربوطة في Tally."],
    not_published: ["Publish a validated teaching timetable first.", "انشر جدول تدريس متحققاً منه أولاً."],
    invalid_emails: ["Some emails are not valid.", "بعض عناوين البريد غير صالحة."],
    invalid_dates: ["The end date must be after the start date.", "يجب أن يكون تاريخ النهاية بعد البداية."],
    permission_denied: ["Only an administrator can do this.", "هذا للمسؤول فقط."],
  };
  return own[e.code] ? tr(...own[e.code]) : tr("Something went wrong. Please try again.", "حدث خطأ. حاول مجدداً.");
}

/** Shown at /connect/tally?code=..&university=.. when Tally sends a university administrator here. */
export function TallyConnect({ lang, workspace, administrator, close }: { lang: Lang; workspace: string; administrator: boolean; close: () => void }) {
  const tr = say(lang);
  const query = new URLSearchParams(window.location.search);
  const code = query.get("code") || "", university = query.get("university") || "";
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const valid = code && /^[A-Za-z0-9._-]{1,100}$/.test(university);
  return (
    <div className="tally-connect">
      <p className="modal-description">
        {tr("Tally, an attendance system, wants to receive the teaching timetable of", "يريد Tally، وهو نظام للحضور، استلام جدول التدريس الخاص بـ")} <strong>{workspace}</strong>{" "}
        {tr("for the university", "للجامعة")} <strong dir="ltr">{university || "?"}</strong>.
      </p>
      <p className="modal-description">
        {tr("Nothing is sent now. After connecting, the published teaching timetable goes to Tally only when an administrator presses “Send to Tally” on the Timetable page. Exams, rules and student data are never sent.",
          "لن يُرسل شيء الآن. بعد الربط، يُرسل جدول التدريس المنشور إلى Tally فقط عندما يضغط المسؤول «إرسال إلى Tally» في صفحة الجدول. لا تُرسل الامتحانات ولا القواعد ولا بيانات الطلاب.")}
      </p>
      {!administrator && <p className="error">{tr("Only an administrator can connect JadwAI to Tally.", "يمكن للمسؤول فقط ربط JadwAI بـ Tally.")}</p>}
      {!valid && <p className="error">{tr("This link is incomplete. Start again from Tally.", "هذا الرابط غير مكتمل. ابدأ من جديد في Tally.")}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="form-actions">
        <button className="btn white" disabled={busy} onClick={close}>{tr("Cancel", "إلغاء")}</button>
        <button className="btn primary" disabled={busy || !administrator || !valid} onClick={async () => {
          setBusy(true); setError("");
          try {
            const answer = await api<{ returnTo: string }>("/tally/link", "POST", { code, university });
            window.location.assign(answer.returnTo);
          } catch (e) { setError(problem(e, lang)); setBusy(false); }
        }}>{busy ? tr("Connecting…", "جارٍ الربط…") : tr("Connect", "ربط")}</button>
      </div>
    </div>
  );
}

/** Fill empty emails with plus-addresses of one mailbox: me@x.com -> me+d-ss@x.com (for demo accounts). */
export function plusAddress(base: string, code: string) {
  const at = base.indexOf("@");
  if (at < 1) return "";
  const tag = code.toLowerCase().replace(/[^a-z0-9.-]+/g, "-").replace(/^-+|-+$/g, "");
  return `${base.slice(0, at)}+${tag}${base.slice(at)}`;
}

export function summarise(summary: Summary | null | undefined) {
  return Object.entries(summary?.kinds || {}).map(([kind, k]) => ({ kind, ...k }))
    .filter((r) => r.created + r.changed + r.ended + r.refused + r.unchanged > 0);
}

/** What identifies a refused row to a person: the email for staff, the group for groups, the time for classes. */
export function refusedLabel(kind: string, row: Record<string, string>) {
  if (kind === "assignments") return [row.email, row.course_code, row.tutorial_label || row.lecture_label].filter(Boolean).join(" ");
  if (kind === "timetable") return [row.course_code, row.lecture_group || row.tutorial_labels, row.weekday, row.start_time, row.room].filter(Boolean).join(" ");
  return [row.course_code, row.tutorial_label || row.lecture_label].filter(Boolean).join(" ");
}

const KIND_NAMES: Record<string, [string, string]> = {
  offerings: ["Courses", "المقررات"], tutorial_groups: ["Groups", "المجموعات"], lecture_groups: ["Lecture groups", "مجموعات المحاضرات"],
  assignments: ["Staff assignments", "تكليفات الهيئة"], timetable: ["Weekly classes", "الحصص الأسبوعية"], term: ["Term", "الفصل"], days_off: ["Days off", "العطل"],
};
const STATE_NAMES: Record<string, [string, string]> = {
  checked: ["Checked, not sent", "مفحوص، لم يُرسل"], applied: ["Sent", "أُرسل"], held: ["Waiting for Tally's approval", "بانتظار موافقة Tally"],
  approved: ["Approved in Tally", "وافق عليه Tally"], declined: ["Declined in Tally", "رفضه Tally"], failed: ["Failed", "فشل"],
};

export function TallyPanel({ lang }: { lang: Lang }) {
  const tr = say(lang);
  const [status, setStatus] = useState<TallyStatus | null>(null);
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const [term, setTerm] = useState(""), [newTerm, setNewTerm] = useState({ code: "", name: "", startsOn: "", endsOn: "" });
  const [emails, setEmails] = useState<Record<string, string>>({}), [showStaff, setShowStaff] = useState(false), [mailbox, setMailbox] = useState("");
  const [check, setCheck] = useState<TallyPublish | null>(null), [done, setDone] = useState<TallyPublish | null>(null);
  const load = async () => {
    try {
      const s = await api<TallyStatus>("/tally");
      setStatus(s);
      setEmails(Object.fromEntries(s.staff.map((p) => [p.id, p.email])));
      setTerm((current) => current || s.publishes[0]?.term_code || s.source?.terms?.[0]?.code || "");
    } catch (e) { setError(problem(e, lang)); }
  };
  useEffect(() => { void load(); }, []);
  const run = async (work: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await work(); } catch (e) { setError(problem(e, lang)); } finally { setBusy(false); }
  };
  if (!status) return <p className="modal-description">{error || tr("Loading…", "جارٍ التحميل…")}</p>;
  if (!status.configured)
    return <p className="modal-description">{tr("Tally is not set up on this server yet. The server needs Tally's address and JadwAI's partner credentials.", "لم يُعدّ Tally على هذا الخادم بعد. يحتاج الخادم إلى عنوان Tally وبيانات اعتماد JadwAI.")}</p>;
  if (!status.link)
    return <p className="modal-description">{tr("Not connected. A connection starts in Tally: its administrator chooses JadwAI as the planner and is sent here to confirm.", "غير مربوط. يبدأ الربط من Tally: يختار مسؤوله JadwAI كمخطط ثم يُحوَّل إلى هنا للتأكيد.")}</p>;
  const missing = status.staff.filter((p) => !(emails[p.id] || "").trim());
  const terms = status.source?.terms || [];
  const reachable = !!status.source;
  const known = terms.some((t) => t.code.toLowerCase() === term.trim().toLowerCase());
  const rows = summarise(check?.summary);
  const refused = check?.summary?.refused || [];
  return (
    <div className="tally-panel">
      <p className="modal-description">
        {tr("Connected to", "مربوط بـ")} <strong>{status.link.name || status.link.university}</strong> (<span dir="ltr">{status.link.university}</span>).{" "}
        {status.published_run
          ? <>{tr("Tally will receive the published teaching timetable", "سيستلم Tally جدول التدريس المنشور")} <strong>{status.published_run.name || status.published_run.id.slice(0, 8)}</strong>.</>
          : <span className="error">{tr("Publish a validated teaching timetable first.", "انشر جدول تدريس متحققاً منه أولاً.")}</span>}
      </p>
      {status.source_error && <p className="error" role="alert">{tallyMessage(status.source_error.code, status.source_error.message, lang)}</p>}
      {status.source?.paused && <p className="error">{tr("Tally has paused updates:", "أوقف Tally التحديثات:")} {status.source.paused.reason}</p>}

      <h3>{tr("1. Term", "1. الفصل")}</h3>
      <div className="form-grid">
        <label>{tr("Term code in Tally", "رمز الفصل في Tally")}
          <input list="tally-terms" maxLength={40} value={term} dir="ltr" onChange={(e) => { setTerm(e.target.value); setCheck(null); }} placeholder="2027S" />
          <datalist id="tally-terms">{terms.map((t) => <option key={t.code} value={t.code}>{t.name}</option>)}</datalist>
        </label>
      </div>
      {reachable && term.trim() && !known && (
        <div className="tally-new-term">
          <p className="modal-description">{tr("Tally has no term with this code. Create it (it must start after today and cannot be deleted):", "لا يوجد في Tally فصل بهذا الرمز. أنشئه (يجب أن يبدأ بعد اليوم ولا يمكن حذفه):")}</p>
          <div className="form-grid">
            <label>{tr("Name", "الاسم")}<input maxLength={80} value={newTerm.name} onChange={(e) => setNewTerm({ ...newTerm, name: e.target.value })} placeholder={status.term} /></label>
            <label>{tr("Starts", "يبدأ")}<input type="date" value={newTerm.startsOn} onChange={(e) => setNewTerm({ ...newTerm, startsOn: e.target.value })} /></label>
            <label>{tr("Ends", "ينتهي")}<input type="date" value={newTerm.endsOn} onChange={(e) => setNewTerm({ ...newTerm, endsOn: e.target.value })} /></label>
          </div>
          <div className="form-actions">
            <button className="btn white" disabled={busy || !newTerm.name.trim() || !newTerm.startsOn || !newTerm.endsOn} onClick={() => run(async () => {
              await api("/tally/terms", "POST", { code: term.trim(), name: newTerm.name.trim(), startsOn: newTerm.startsOn, endsOn: newTerm.endsOn });
              await load();
            })}>{tr("Create term in Tally", "أنشئ الفصل في Tally")}</button>
          </div>
        </div>
      )}

      <h3>{tr("2. Staff emails", "2. بريد أعضاء الهيئة")}</h3>
      <p className="modal-description">
        {tr("Tally knows staff only by email.", "يعرف Tally أعضاء الهيئة بالبريد فقط.")}{" "}
        {missing.length
          ? tr(`${missing.length} of ${status.staff.length} teaching staff have no email; their classes are sent without them.`, `${missing.length} من ${status.staff.length} بلا بريد؛ تُرسل حصصهم بدونهم.`)
          : tr(`All ${status.staff.length} teaching staff have an email.`, `لكل ${status.staff.length} من أعضاء الهيئة بريد.`)}
      </p>
      <div className="form-actions">
        <button className="btn white" onClick={() => setShowStaff(!showStaff)}>{showStaff ? tr("Hide staff", "إخفاء الهيئة") : tr("Edit emails", "تعديل البريد")}</button>
        <a className="btn white" href="/api/tally/staff.csv" download>{tr("Download staff list for Tally", "تنزيل قائمة الهيئة لـ Tally")}</a>
      </div>
      {showStaff && (
        <div className="tally-staff">
          <div className="form-grid">
            <label>{tr("Fill empty emails with plus-addresses of", "املأ البريد الفارغ بعناوين + من")}
              <input type="email" dir="ltr" value={mailbox} onChange={(e) => setMailbox(e.target.value)} placeholder="you@gmail.com" />
            </label>
          </div>
          <div className="form-actions">
            <button className="btn white" disabled={!mailbox.includes("@")} onClick={() => setEmails(Object.fromEntries(status.staff.map((p) => [p.id, (emails[p.id] || "").trim() || plusAddress(mailbox.trim(), p.code || p.name)])))}>
              {tr("Fill empty", "املأ الفارغ")}
            </button>
          </div>
          <table className="source-timetable-table">
            <thead><tr><th>{tr("Name", "الاسم")}</th><th>{tr("Code", "الرمز")}</th><th>{tr("Role in Tally", "الدور في Tally")}</th><th>{tr("Email", "البريد")}</th></tr></thead>
            <tbody>{status.staff.map((p) => (
              <tr key={p.id}><td>{p.name}</td><td dir="ltr">{p.code}</td><td>{p.position === "doctor" ? "supervisor" : "instructor"}</td>
                <td><input type="email" dir="ltr" aria-label={`${p.name} email`} value={emails[p.id] || ""} onChange={(e) => setEmails({ ...emails, [p.id]: e.target.value })} /></td></tr>
            ))}</tbody>
          </table>
          <div className="form-actions">
            <button className="btn primary" disabled={busy} onClick={() => run(async () => {
              const changed = Object.fromEntries(status.staff.filter((p) => (emails[p.id] || "").trim() !== p.email).map((p) => [p.id, (emails[p.id] || "").trim() || null]));
              if (Object.keys(changed).length) await api("/tally/staff-emails", "PUT", { emails: changed });
              await load(); setCheck(null); setShowStaff(false);
            })}>{tr("Save emails", "احفظ البريد")}</button>
          </div>
        </div>
      )}

      <h3>{tr("3. Check, then send", "3. افحص ثم أرسل")}</h3>
      <p className="modal-description">{tr("Checking uploads the whole term to Tally as a draft and shows what would change. Nothing changes in Tally until you press Send.", "يرفع الفحص الفصل كاملاً إلى Tally كمسودة ويعرض ما سيتغير. لا يتغير شيء في Tally حتى تضغط إرسال.")}</p>
      <div className="form-actions">
        <button className="btn white" disabled={busy || !reachable || !status.published_run || !known} onClick={() => run(async () => {
          setDone(null);
          setCheck(await api<TallyPublish>("/tally/check", "POST", { term_code: term.trim() }));
        })}>{busy && !check ? tr("Checking…", "جارٍ الفحص…") : tr("Check with Tally", "افحص مع Tally")}</button>
      </div>
      {check && (
        <div className="tally-check" aria-live="polite">
          {check.rechecked && <p className="error">{tr("Tally changed since the check; this is the fresh result. Send again to confirm it.", "تغيّر Tally منذ الفحص؛ هذه النتيجة الجديدة. أرسل مجدداً للتأكيد.")}</p>}
          <table className="source-timetable-table">
            <thead><tr><th></th><th>{tr("New", "جديد")}</th><th>{tr("Changed", "تغيّر")}</th><th>{tr("Ended", "انتهى")}</th><th>{tr("Refused", "مرفوض")}</th><th>{tr("Unchanged", "بلا تغيير")}</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.kind}><td>{tr(...(KIND_NAMES[r.kind] || [r.kind, r.kind]))}</td><td>{r.created}</td><td>{r.changed}</td><td>{r.ended}</td><td>{r.refused}</td><td>{r.unchanged}</td></tr>)}</tbody>
          </table>
          {!!check.outcome?.notInTally?.length && <p className="error">{tr(`Tally has no account for ${check.outcome.notInTally.length} email(s); their assignments are skipped until Tally's administrator creates them:`, `لا يملك Tally حساباً لـ ${check.outcome.notInTally.length} بريد؛ تُتخطى تكليفاتهم حتى ينشئها مسؤول Tally:`)} <span dir="ltr">{check.outcome.notInTally.slice(0, 10).join(", ")}{check.outcome.notInTally.length > 10 ? "…" : ""}</span></p>}
          {!!check.problems?.missing_emails.length && <p className="error">{tr(`${check.problems.missing_emails.length} instructor(s) have no email and were left out of the staff assignments.`, `${check.problems.missing_emails.length} بلا بريد وتُركوا خارج التكليفات.`)}</p>}
          {!!refused.length && (
            <details><summary>{tr(`Refused rows (${refused.length})`, `صفوف مرفوضة (${refused.length})`)}</summary>
              <ul className="tally-refused">{refused.slice(0, 50).map((r, i) => <li key={i}>{tr(...(KIND_NAMES[r.kind] || [r.kind, r.kind]))}: <span dir="ltr">{refusedLabel(r.kind, r.row)} — {r.reason}{r.summary ? ` (${r.summary})` : ""}</span></li>)}</ul>
            </details>
          )}
          {check.outcome?.needsApproval && <p className="modal-description">{tr("Tally's administrator must approve this publish because:", "يجب أن يوافق مسؤول Tally على هذا النشر لأن:")} {check.outcome.approvalReason}</p>}
          <div className="form-actions">
            <button className="btn white" disabled={busy} onClick={() => setCheck(null)}>{tr("Cancel", "إلغاء")}</button>
            <button className="btn primary" disabled={busy || check.state !== "checked"} onClick={() => run(async () => {
              const answer = await api<TallyPublish>("/tally/apply", "POST", { id: check.id });
              if (answer.rechecked) setCheck(answer); else { setCheck(null); setDone(answer); }
              await load();
            })}>{tr("Send to Tally", "أرسل إلى Tally")}</button>
          </div>
        </div>
      )}
      {done && <p className="modal-description" role="status"><strong>{tr(...(STATE_NAMES[done.state] || [done.state, done.state]))}</strong>{done.state === "held" ? tr(" — Tally's administrator will approve or decline it.", " — سيوافق مسؤول Tally أو يرفض.") : ""}</p>}
      {error && <p className="error" role="alert">{error}</p>}

      {!!status.publishes.length && (
        <>
          <h3>{tr("Recent publishes", "آخر عمليات النشر")}</h3>
          <table className="source-timetable-table">
            <thead><tr><th>{tr("Term", "الفصل")}</th><th>{tr("Version", "الإصدار")}</th><th>{tr("State", "الحالة")}</th><th>{tr("When", "متى")}</th></tr></thead>
            <tbody>{status.publishes.map((p) => <tr key={p.id}><td dir="ltr">{p.term_code}</td><td>{p.version ?? ""}</td><td>{tr(...(STATE_NAMES[p.state] || [p.state, p.state]))}{p.note ? ` (${p.note})` : ""}</td><td>{new Date(p.applied_at || p.created_at).toLocaleString(lang === "ar" ? "ar-EG" : "en-GB")}</td></tr>)}</tbody>
          </table>
          {status.publishes.some((p) => p.state === "held") && (
            <div className="form-actions">
              <button className="btn white" disabled={busy} onClick={() => run(async () => {
                for (const code of new Set(status.publishes.filter((p) => p.state === "held").map((p) => p.term_code))) await api("/tally/refresh", "POST", { term_code: code });
                await load();
              })}>{tr("Update from Tally", "حدّث من Tally")}</button>
            </div>
          )}
        </>
      )}

      <div className="form-actions tally-disconnect">
        <button className="btn white" disabled={busy} onClick={() => {
          if (!window.confirm(tr("Disconnect from Tally? Everything already sent stays in Tally.", "قطع الربط مع Tally؟ يبقى كل ما أُرسل في Tally."))) return;
          void run(async () => { await api("/tally/link", "DELETE"); await load(); });
        }}>{tr("Disconnect", "قطع الربط")}</button>
      </div>
    </div>
  );
}
