import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  ArrowUp,
  Plus,
  Bookmark,
  History,
  Trash2,
  ThumbsUp,
  ThumbsDown,
} from "lucide-react";
import { Answer, Card, type Result } from "./Results";
import HistoryPanel from "./HistoryPanel";
import {
  blank,
  eraseChats,
  listChats,
  resumeQuestions,
  saveChat,
  type Turn,
  type Thread,
} from "./history";
import "./chat.css";

type Props = {
  token: string;
  site: string;
  visible: boolean;
  configured?: boolean;
  needsKey: () => void;
  setBusy: (b: boolean) => void;
  setHasTurns: (b: boolean) => void;
};
const examples = [
  "How can I find files owned by a particular user in Linux?",
  "How do I redirect stderr to a file in Bash?",
  "How can I run Jenkins in Docker?",
];
const debug = new URLSearchParams(location.search).has("debug");
const lifetime = 30 * 60 * 1000;

function Reply({
  turn,
  vote,
}: {
  turn: Turn;
  vote: (id: string, rating: number) => Promise<void>;
}) {
  const { data, question } = turn;
  const [voted, setVoted] = useState(false);
  const [sending, setSending] = useState(false);
  async function rate(rating: number) {
    setSending(true);
    try {
      await vote(data.query_id, rating);
      setVoted(true);
    } catch {
      setVoted(false);
    } finally {
      setSending(false);
    }
  }
  return (
    <section className="turn">
      <div className="question">{question}</div>
      <article className="answer">
        <div className="answer-title">
          <strong>
            {data.answer_type === "generated"
              ? "AI answer"
              : data.citations?.length
                ? "Stack Exchange excerpt"
                : "No verified excerpt"}
          </strong>
          {data.context_status === "follow_up" && <span>Follow-up</span>}
          {data.answer_cache === "hit" && <span>Cached</span>}
          {turn.historical && (
            <span>Saved {new Date(turn.time).toLocaleDateString()}</span>
          )}
        </div>
        {data.example_notice && (
          <p className="example-notice">{data.example_notice}</p>
        )}
        <Answer text={data.answer || ""} />
        {data.citations?.map((h) => (
          <div className="citation" key={h.label}>
            <a href={h.url} target="_blank" rel="noopener noreferrer">
              [{h.n}] {h.title} <ArrowUpRight size={14} />
            </a>
            <footer>
              <a href={h.owner_url}>{h.owner_display_name}</a> · {h.site} ·{" "}
              <a href={h.license_url}>{h.content_license}</a>
            </footer>
            {data.answer_type === "generated" && (
              <details>
                <summary>View supporting passage</summary>
                <Answer text={h.evidence} />
              </details>
            )}
          </div>
        ))}
      </article>
      {data.context_status === "isolated" && (
        <p className="summary">
          This question was kept out of chat memory because it was long or
          contained a sensitive pattern.
        </p>
      )}
      {["changed", "unavailable"].includes(data.context_status || "") && (
        <p role="alert">
          Chat memory is unavailable. Start a new chat to continue.
        </p>
      )}
      {["rate_limited", "budget", "cooldown"].includes(
        data.generation_status || "",
      ) && (
        <p className="summary">
          AI is paused to protect the free quota. You can keep using excerpts.
        </p>
      )}
      {debug && (
        <pre>
          {JSON.stringify(
            {
              context: data.context_status,
              generation: data.generation_status,
              cache: data.answer_cache,
              ...data.timings_ms,
            },
            null,
            2,
          )}
        </pre>
      )}
      <div className="turn-footer">
        {!!data.results.length && (
          <details className="matches" open={!data.citations?.length}>
            <summary>{data.results.length} related posts</summary>
            {data.results.map((h) => (
              <Card key={h.label} hit={h} />
            ))}
          </details>
        )}
        {!turn.historical && (
          <div className="vote">
            {voted ? (
              "Thanks for your feedback."
            ) : (
              <>
                Helpful?
                <button
                  aria-label="Yes"
                  disabled={sending}
                  onClick={() => rate(1)}
                >
                  <ThumbsUp size={15} />
                </button>
                <button
                  aria-label="No"
                  disabled={sending}
                  onClick={() => rate(-1)}
                >
                  <ThumbsDown size={15} />
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

export default function Chat({
  token,
  site,
  visible,
  configured,
  needsKey,
  setBusy,
  setHasTurns,
}: Props) {
  const [thread, setThread] = useState<Thread>(blank);
  const [others, setOthers] = useState<Thread[]>([]);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [writing, setWriting] = useState(false);
  const [notice, setNotice] = useState("");
  const [ai, setAi] = useState(
    () => sessionStorage.getItem("ask-ai") !== "off",
  );
  const input = useRef<HTMLInputElement>(null);
  const messages = useRef<HTMLDivElement>(null);
  const cancel = useRef<AbortController | null>(null);
  const busy = !!pending || deleting || writing;
  const last = thread.turns.at(-1);
  const useAI = ai && configured === true;
  useEffect(() => {
    setHasTurns(!!last);
  }, [last, setHasTurns]);
  useEffect(() => () => cancel.current?.abort(), []);
  useEffect(() => {
    if (visible && token) void listChats(token).catch(() => {});
  }, [token, visible]);
  useEffect(() => {
    if (!visible || (!last && !pending)) return;
    const latest = messages.current?.lastElementChild;
    if (!latest) return;
    const align = () => latest.scrollIntoView({ block: "start" });
    align();
    // The Markdown bundle can load after the first answer has been committed.
    if (pending || latest.querySelector(".answer-body")) return;
    const observer = new MutationObserver(() => {
      if (latest.querySelector(".answer-body")) {
        align();
        observer.disconnect();
      }
    });
    observer.observe(latest, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [last, pending, visible]);
  useEffect(() => {
    const timer = window.setInterval(() => {
      const cutoff = Date.now() - lifetime;
      setOthers((old) => old.filter((t) => t.updated > cutoff));
      if (!busy && last && thread.updated <= cutoff) {
        setThread(blank());
        setNotice("Chat expired after 30 minutes. Start with a full question.");
      }
    }, 15000);
    return () => window.clearInterval(timer);
  }, [thread.updated, busy, last]);
  function switchTo(next: Thread) {
    if (next.saved) {
      const active = [thread, ...others].find((t) => t.saved === next.saved);
      if (active && active.revision === next.revision) next = active;
    }
    setHistoryOpen(false);
    if (next.id === thread.id) return;
    setOthers((old) => [
      ...(last && (!next.saved || next.saved !== thread.saved) ? [thread] : []),
      ...old.filter(
        (t) => t.id !== next.id && (!next.saved || t.saved !== next.saved),
      ),
    ]);
    setThread(next);
    setDraft("");
    setNotice("");
    input.current?.focus();
  }
  const headers = {
    "Content-Type": "application/json",
    Authorization: "Bearer " + token,
  };
  async function persist(t: Thread) {
    try {
      const entry = await saveChat(token, t);
      setThread({
        ...t,
        saved: entry.id,
        revision: entry.revision,
        title: entry.title,
      });
      if (entry.count < t.turns.length)
        setNotice(
          "Saved eligible turns only. Private or oversized turns stay temporary.",
        );
    } catch (e) {
      setThread(t);
      setNotice(
        "Not saved. " +
          (e instanceof DOMException
            ? "Browser storage is unavailable or full."
            : (e as Error).message),
      );
    }
  }
  async function save() {
    if (
      !window.confirm(
        "Save eligible turns and future replies in this browser for 30 days after the last save? Avoid shared devices. New chats stay temporary.",
      )
    )
      return;
    setWriting(true);
    setBusy(true);
    setNotice("");
    try {
      await persist(thread);
    } finally {
      setWriting(false);
      setBusy(false);
    }
  }
  async function clearContext(t: Thread) {
    if (t.turns.at(-1)?.historical) return;
    const r = await fetch("/v1/ask", {
      method: "DELETE",
      headers,
      body: JSON.stringify({ conversation_id: t.id }),
    });
    if (!r.ok) throw Error();
  }
  async function erase(id?: string) {
    const match = (t: Thread) => !!t.saved && (!id || t.saved === id);
    await eraseChats(token, id);
    const open = [thread, ...others].filter(match);
    setOthers((old) => old.filter((t) => !match(t)));
    if (match(thread)) {
      setThread(blank());
      setDraft("");
      setNotice("");
    }
    for (const t of open) {
      try {
        await clearContext(t);
      } catch {
        setNotice(
          "Saved copy deleted. Server context expires within 30 minutes.",
        );
      }
    }
  }
  async function clear() {
    if (
      !last ||
      busy ||
      !window.confirm(
        thread.saved
          ? "Delete the saved copy and clear this conversation?"
          : "Clear this conversation and its follow-up context?",
      )
    )
      return;
    setDeleting(true);
    setBusy(true);
    try {
      if (thread.saved) {
        await erase(thread.saved);
        return;
      }
      await clearContext(thread);
      setThread(blank());
      setNotice("");
      setDraft("");
    } catch {
      setNotice("Could not clear this chat. Please try again.");
    } finally {
      setDeleting(false);
      setBusy(false);
    }
  }
  async function vote(query_id: string, rating: number) {
    const r = await fetch("/v1/feedback", {
      method: "POST",
      headers,
      body: JSON.stringify({ query_id, rating }),
    });
    if (!r.ok) {
      setNotice("Couldn't save feedback.");
      throw Error();
    }
  }
  async function send(value: string) {
    const question = value.trim();
    if (!question || busy) return;
    if (!token) {
      setDraft(question);
      needsKey();
      setNotice("Enter your DevSupport key first.");
      return;
    }
    if (/gsk_/i.test(question) || token.startsWith("gsk_")) {
      setNotice("Keep Groq keys on the server.");
      return;
    }
    if (last && Date.now() - thread.updated >= lifetime) {
      setNotice("Chat expired. Choose New chat and restate your question.");
      return;
    }
    const controller = new AbortController();
    cancel.current = controller;
    setPending(question);
    setBusy(true);
    setNotice("");
    setDraft("");
    try {
      const r = await fetch("/v1/ask", {
        method: "POST",
        headers,
        signal: controller.signal,
        body: JSON.stringify({
          question,
          site: site || null,
          conversation_id: thread.id,
          previous_turn: last?.historical ? undefined : last?.data.query_id,
          resume_questions: last?.historical
            ? resumeQuestions(thread, site, useAI)
            : undefined,
          use_ai: useAI,
        }),
      });
      if (r.status === 401) needsKey();
      const data = await r.json();
      if (!r.ok)
        throw Error(data.error?.message || "Ask failed. Please retry.");
      const next = {
        ...thread,
        updated: Date.now(),
        turns: [
          ...thread.turns,
          { question, data, ai: useAI, site, time: Date.now() },
        ],
      };
      if (thread.saved && data.history_allowed) await persist(next);
      else {
        setThread(next);
        if (thread.saved) setNotice("This turn was kept out of saved history.");
      }
    } catch (e) {
      setDraft(question);
      setNotice(
        controller.signal.aborted
          ? "Stopped waiting. A request already sent may still count."
          : (e as Error).message,
      );
    } finally {
      setBusy(false);
      setPending("");
      cancel.current = null;
      input.current?.focus();
    }
  }
  if (!visible) return null;
  return (
    <section className="chat" aria-label="Conversation">
      {historyOpen && (
        <HistoryPanel
          token={token}
          close={() => setHistoryOpen(false)}
          select={switchTo}
          erase={erase}
          rename={(id, title) => {
            setThread((t) => (t.saved === id ? { ...t, title } : t));
            setOthers((old) =>
              old.map((t) => (t.saved === id ? { ...t, title } : t)),
            );
          }}
        />
      )}
      <div className="chat-controls">
        <button disabled={busy || !last} onClick={() => switchTo(blank())}>
          <Plus size={16} />
          New chat
        </button>
        <button
          disabled={busy}
          onClick={() => (token ? setHistoryOpen(true) : needsKey())}
        >
          <History size={16} />
          History
        </button>
        {!thread.saved && last && (
          <button
            disabled={busy || !thread.turns.some((t) => t.data.history_allowed)}
            onClick={save}
          >
            <Bookmark size={15} />
            Save chat
          </button>
        )}
        {!!others.length && (
          <select
            aria-label="Chats in this tab"
            value=""
            disabled={busy}
            onChange={(e) => {
              const t = others.find((x) => x.id === e.target.value);
              if (t) switchTo(t);
            }}
          >
            <option value="" disabled>
              Other chats ({others.length})
            </option>
            {others.map((t) => (
              <option key={t.id} value={t.id}>
                {t.title || t.turns[0].question.slice(0, 50)}
              </option>
            ))}
          </select>
        )}
        <button className="push" disabled={busy || !last} onClick={clear}>
          <Trash2 size={15} />
          Clear chat
        </button>
      </div>
      {thread.saved && (
        <p className="saved-title">
          <Bookmark size={14} />
          Saved on this device · {thread.title}
        </p>
      )}
      {!last && !pending && (
        <aside>
          <h3>Try a question</h3>
          {examples.map((q) => (
            <button key={q} onClick={() => send(q)}>
              {q}
              <ArrowUpRight size={16} />
            </button>
          ))}
        </aside>
      )}
      <div ref={messages} role="log" aria-label="Messages" aria-live="polite">
        {thread.turns.map((t) => (
          <Reply key={t.data.query_id} turn={t} vote={vote} />
        ))}
        {pending && (
          <section className="turn">
            <div className="question">{pending}</div>
            <div className="thinking">
              Checking sources…{" "}
              <button onClick={() => cancel.current?.abort()}>Cancel</button>
            </div>
          </section>
        )}
      </div>
      <div className="composer">
        {notice && <p role="alert">{notice}</p>}
        <form
          className="box"
          onSubmit={(e) => {
            e.preventDefault();
            send(draft);
          }}
        >
          <input
            aria-label="Query"
            ref={input}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            readOnly={busy}
            maxLength={1000}
            autoComplete="off"
            required
            placeholder={
              last ? "Ask a follow-up…" : "Ask about Linux or DevOps…"
            }
          />
          <button disabled={busy || !draft.trim()} aria-label="Submit">
            <ArrowUp size={21} />
          </button>
        </form>
        <div className="chat-policy">
          <label>
            <input
              type="checkbox"
              checked={useAI}
              disabled={busy || !configured}
              onChange={(e) => {
                setAi(e.target.checked);
                sessionStorage.setItem(
                  "ask-ai",
                  e.target.checked ? "on" : "off",
                );
              }}
            />{" "}
            AI answers
          </label>
          <span>
            {useAI
              ? "Groq receives brief question context and excerpts. Avoid secrets."
              : "Local excerpts only · No Groq requests."}
          </span>
        </div>
        <p className="summary">
          {thread.saved
            ? "Saved chats reopen from History for 30 days after the last save."
            : "Temporary until refresh or 30 minutes idle. Save chat to keep eligible turns here."}{" "}
          Changing site or AI mode resets context.
        </p>
      </div>
    </section>
  );
}
