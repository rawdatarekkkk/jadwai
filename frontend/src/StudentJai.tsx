import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { BidiLine, textDir } from "./bidi";
import { Icon } from "./components";

type Choice = { label: string; text: string };
type Reply = { text: string[]; choices: Choice[]; context: { day: string | null; course: string | null } };
type Message = { id: number; from: "you" | "jai"; text: string[]; choices?: Choice[]; error?: boolean };

const KEPT = "jadwai-student-jai";
let next = 1;
const load = (): Message[] => { try { return JSON.parse(sessionStorage.getItem(KEPT) || "[]"); } catch { return []; } };
const keep = (m: Message[]) => { try { sessionStorage.setItem(KEPT, JSON.stringify(m.slice(-40))); } catch { /* storage unavailable */ } };

/** JAI for students: read-only answers about their own timetable, major and exams. It cannot change anything. */
export function StudentJai({ lang }: { lang: "en" | "ar" }) {
  const ar = lang === "ar", say = (en: string, arText: string) => (ar ? arText : en);
  const [open, setOpen] = useState(false), [busy, setBusy] = useState(false), [text, setText] = useState("");
  const [messages, setMessages] = useState<Message[]>(load);
  const context = useRef<Reply["context"]>({ day: null, course: null });
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => { keep(messages); if (list.current) list.current.scrollTop = list.current.scrollHeight; }, [messages, open]);

  async function send(q: string) {
    q = q.trim();
    if (!q || busy) return;
    setText("");
    setMessages(m => [...m, { id: next++, from: "you", text: [q] }]);
    setBusy(true);
    try {
      const { day, course } = context.current;
      const reply = await api<Reply>("/me/assistant", "POST", { text: q, ...(day ? { day } : {}), ...(course ? { course } : {}) });
      context.current = reply.context;
      setMessages(m => [...m, { id: next++, from: "jai", text: reply.text, choices: reply.choices }]);
    } catch {
      setMessages(m => [...m, { id: next++, from: "jai", error: true, text: [say("I couldn't answer just now. Try again, or sign in again if your session ended.", "مقدرتش أرد دلوقتي. حاول تاني، أو سجل دخول تاني لو الجلسة انتهت.")] }]);
    } finally { setBusy(false); }
  }

  const examples = ar ? ["عندي إيه النهارده؟", "إيه المحاضرة الجاية؟", "أنهي أيام أنا فاضي؟", "امتى امتحاناتي؟"]
    : ["What do I have today?", "What is my next class?", "Which days am I free?", "When are my exams?"];
  const last = messages.at(-1);
  if (!open) return <button className="jai-launcher" onClick={() => setOpen(true)} aria-expanded={false}>
    <span className="jai-avatar" aria-hidden="true">J<span>✦</span></span>
    <span>{say("Ask JAI", "اسأل JAI")}<small>{say("About your timetable and exams", "عن جدولك وامتحاناتك")}</small></span>
    <Icon name="spark" size={16} />
  </button>;
  return <aside className="jai-chat student-jai" aria-label={say("Chat with JAI", "محادثة مع JAI")} dir={ar ? "rtl" : "ltr"}>
    <header>
      <span className="jai-avatar" aria-hidden="true">J<span>✦</span></span>
      <div><strong>JAI</strong><small>{say("Your timetable · read-only", "جدولك · للقراءة فقط")}</small></div>
      {!!messages.length && <button type="button" className="jai-head-btn" onClick={() => { setMessages([]); context.current = { day: null, course: null }; }}>{say("Clear", "مسح")}</button>}
      <button type="button" className="jai-close" onClick={() => setOpen(false)} aria-label={say("Close chat", "إغلاق المحادثة")}>×</button>
    </header>
    <div className="jai-messages" ref={list} aria-live="polite">
      {!messages.length && <div className="jai-welcome">
        <p>{say("Ask about your classes: what you have on a day, your next class, where and when a course is, who teaches it, other sections in your major, your free days and your exams.",
          "اسأل عن محاضراتك: عندك إيه في يوم معين، المحاضرة الجاية، مكان وميعاد أي مقرر، مين بيدرسه، السكاشن التانية في تخصصك، أيامك الفاضية وامتحاناتك.")}</p>
        <div className="jai-examples">{examples.map(x => <button type="button" key={x} onClick={() => void send(x)}>{x}</button>)}</div>
      </div>}
      {messages.map((m, i) => m.from === "you"
        ? <div key={m.id} className="jai-msg you" dir={textDir(m.text[0])}><BidiLine text={m.text[0]} /></div>
        : <div key={m.id} className={`jai-msg jai ${m.error ? "failed" : ""}`} dir={textDir(m.text.join(" "))}>
            {m.text.map((line, j) => <p key={j} dir={textDir(line)} className={/\(\d+\):$/.test(line) ? "jai-type-head" : undefined}><BidiLine text={line} /></p>)}
            {!!m.choices?.length && i === messages.length - 1 && <div className="jai-choices" role="group" aria-label={say("Suggestions", "اقتراحات")}>
              {m.choices.map(c => <button type="button" key={c.text} disabled={busy} onClick={() => void send(c.text)}>{c.label}</button>)}
            </div>}
          </div>)}
      {busy && <div className="jai-msg jai pending"><p role="status">…</p></div>}
    </div>
    <form className="jai-input" onSubmit={e => { e.preventDefault(); void send(text); }}>
      <textarea rows={2} value={text} maxLength={500} aria-label={say("Message to JAI", "رسالة إلى JAI")}
        placeholder={last?.from === "jai" && last.choices?.length ? say("Pick a suggestion, or type your question…", "اختار اقتراح أو اكتب سؤالك…") : say("Ask JAI about your timetable…", "اسأل JAI عن جدولك…")}
        onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(text); } }} />
      <button className="btn primary" disabled={busy || !text.trim()}>{busy ? "…" : say("Send", "إرسال")}</button>
    </form>
  </aside>;
}
