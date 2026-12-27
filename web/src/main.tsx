import { useState, useRef, useEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  Terminal,
  ArrowUpRight,
  ArrowRight,
  Search,
  KeyRound,
  ThumbsUp,
  ThumbsDown,
  MessageSquareText,
  SlidersHorizontal,
} from "lucide-react";
import "./styles.css";
import { Card, type Result } from "./Results";
import Chat from "./Chat";
const params = new URLSearchParams(location.search);
const about = location.pathname === "/about";
function App() {
  const [key, setKey] = useState(sessionStorage.getItem("key") || "");
  const [draftKey, setDraftKey] = useState(key);
  const [access, setAccess] = useState(false);
  const [q, setQ] = useState(params.get("q") || "");
  const [site, setSite] = useState(params.get("site") || "");
  const [tags, setTags] = useState(params.get("tags") || "");
  const [ask, setAsk] = useState(params.get("mode") === "ask");
  const [rerank, setRerank] = useState(params.get("rerank") === "1");
  const [mode, setMode] = useState(params.get("retriever") || "hybrid");
  const [filter, setFilter] = useState(Boolean(site || tags));
  const [data, setData] = useState<Result>();
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [chatBusy, setChatBusy] = useState(false);
  const [hasTurns, setHasTurns] = useState(false);
  const [voted, setVoted] = useState(false);
  const [degraded, setDegraded] = useState("");
  const [coverage, setCoverage] = useState<{
    lexical: number;
    vectors: number;
    generation_configured: boolean;
  }>();
  const field = useRef<HTMLInputElement>(null);
  const cancel = useRef<AbortController | null>(null);
  useEffect(() => {
    const update = () =>
      fetch("/readyz")
        .then((r) => (r.ok ? r.json() : undefined))
        .then(setCoverage)
        .catch(() => setCoverage(undefined));
    update();
    const interval = window.setInterval(update, 60000);
    function focus(e: KeyboardEvent) {
      if (e.key === "/" && !(e.target instanceof HTMLInputElement)) {
        e.preventDefault();
        field.current?.focus();
      }
    }
    document.addEventListener("keydown", focus);
    return () => {
      document.removeEventListener("keydown", focus);
      window.clearInterval(interval);
      cancel.current?.abort();
    };
  }, []);
  const post = (path: string, payload: object, signal?: AbortSignal) =>
    fetch("/v1/" + path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + key,
      },
      body: JSON.stringify(payload),
      signal,
    });
  async function vote(rating: number) {
    try {
      const r = await post("feedback", { query_id: data?.query_id, rating });
      if (!r.ok) throw Error();
      setVoted(true);
    } catch {
      setStatus("Could not save feedback. Please retry.");
    }
  }
  async function submit(query: string) {
    if (!query.trim() || busy) return;
    if (key.startsWith("gsk_") || query.includes("gsk_")) {
      setStatus("Keep Groq keys on the server. Use your DevSupport key here.");
      return;
    }
    setQ(query);
    if (!key) {
      setAccess(true);
      setStatus("Enter your access key to search.");
      return;
    }
    setData(undefined);
    setBusy(true);
    setStatus("");
    setVoted(false);
    setDegraded("");
    cancel.current = new AbortController();
    const url = new URLSearchParams({
      mode: ask ? "ask" : "search",
      retriever: mode,
    });
    if (!ask) url.set("q", query);
    if (rerank) url.set("rerank", "1");
    if (site) url.set("site", site);
    if (tags && !ask) url.set("tags", tags);
    if (params.has("debug")) url.set("debug", "1");
    history.replaceState(null, "", "/?" + url);
    try {
      const r = await post(
        "search",
        {
          query,
          mode,
          rerank,
          site: site || null,
          filters: {
            tags: tags
              .split(",")
              .map((t) => t.trim())
              .filter(Boolean),
          },
        },
        cancel.current.signal,
      );
      if (!r.ok) {
        if (r.status === 401) setAccess(true);
        throw Error((await r.json()).error?.message || "Search failed");
      }
      setDegraded(r.headers.get("X-Degraded") || "");
      setData(await r.json());
    } catch (e) {
      if ((e as Error).name !== "AbortError") setStatus((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <header>
        <a href="/" className="brand">
          <b>
            <Terminal size={20} />
          </b>
          DevSupport
        </a>
        <a href="/about">About</a>
        <button
          disabled={chatBusy || busy}
          onClick={() => {
            setDraftKey(key);
            setAccess(!access);
          }}
        >
          <KeyRound size={15} />
          {key ? "Access" : "Add key"}
        </button>
      </header>
      <main>
        {access && (
          <form
            className="access"
            onSubmit={(e) => {
              e.preventDefault();
              if (draftKey.startsWith("gsk_")) {
                setDraftKey("");
                setStatus(
                  "Use a DevSupport key here. Keep Groq keys on the server.",
                );
                return;
              }
              if (draftKey !== key) {
                setHasTurns(false);
                setData(undefined);
              }
              setKey(draftKey);
              sessionStorage.setItem("key", draftKey);
              setAccess(false);
              setStatus("");
            }}
          >
            <label>
              DevSupport key · saved in this tab
              <input
                type="password"
                autoComplete="off"
                value={draftKey}
                onChange={(e) => setDraftKey(e.target.value.trim())}
              />
            </label>
            <button disabled={busy || chatBusy}>Save</button>
          </form>
        )}
        {about ? (
          <section>
            <h1>About this index</h1>
            <p>
              Search public Stack Exchange questions and answers from the 2024
              dump for Unix &amp; Linux and DevOps. This is a local collection,
              so newly published posts and other websites are outside its
              coverage. Keyword and vector rankings can be combined and
              reranked. When enabled, Ask sends your question, brief prior
              question context and selected passages to Groq to draft a cited
              answer. Without generation, Ask shows an excerpt or related posts.
              Check the linked sources before running commands.
            </p>
            <p>
              Posts remain under the linked CC BY-SA license. Cite the author,
              original post and license when sharing. Text may be shortened or
              redacted.
            </p>
            <p>
              Search text is scrubbed for common sensitive patterns before
              logging. Queries and feedback stay in the local database until its
              operator runs cleanup. Shared URLs and browser history can include
              your search. Chats stay temporary unless you save a copy on this
              device. Short context in Redis expires after 30 minutes of
              inactivity. Clearing a chat does not delete the separate query log
              or cached answers. Avoid secrets.
            </p>
            <a href="https://github.com/rajr550/devsupport-search">
              Project repository ↗
            </a>
          </section>
        ) : (
          <>
            <section
              className={data || busy || (ask && hasTurns) ? "compact" : "hero"}
            >
              <div className="source">
                STACK EXCHANGE &nbsp; / &nbsp; UNIX &amp; LINUX + DEVOPS
              </div>
              <h1>{ask ? "Ask a technical question" : "Find a solution"}</h1>
              <div className="modes">
                {["Search", "Ask"].map((name, i) => (
                  <button
                    key={name}
                    disabled={busy || chatBusy}
                    aria-pressed={ask === !!i}
                    onClick={() => {
                      setAsk(!!i);
                      setDegraded("");
                      const u = new URLSearchParams(location.search);
                      u.set("mode", i ? "ask" : "search");
                      u.delete("q");
                      history.replaceState(null, "", "/?" + u);
                      setData(undefined);
                      setStatus("");
                    }}
                  >
                    {i ? <MessageSquareText size={16} /> : <Search size={16} />}
                    {name}
                  </button>
                ))}
                <button
                  className="push"
                  aria-expanded={filter}
                  onClick={() => setFilter(!filter)}
                >
                  <SlidersHorizontal size={16} />
                  Filters
                </button>
              </div>
              {!ask && (
                <form
                  className="box"
                  onSubmit={(e) => {
                    e.preventDefault();
                    submit(q);
                  }}
                >
                  <input
                    autoFocus
                    required
                    ref={field}
                    aria-label="Query"
                    maxLength={1000}
                    placeholder="How do I deploy a Docker container?"
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                  />
                  <button disabled={busy} aria-label="Submit">
                    <ArrowRight />
                  </button>
                </form>
              )}
              {filter && (
                <div className="filters">
                  <select
                    value={site}
                    disabled={busy || chatBusy}
                    aria-label="Site"
                    onChange={(e) => setSite(e.target.value)}
                  >
                    <option value="">All indexed sites</option>
                    <option value="devops">DevOps</option>
                    <option value="unix">Unix &amp; Linux</option>
                  </select>
                  {!ask && (
                    <>
                      <select
                        value={mode}
                        aria-label="Retriever"
                        onChange={(e) => setMode(e.target.value)}
                      >
                        {["hybrid", "bm25", "vector"].map((m) => (
                          <option key={m}>{m}</option>
                        ))}
                      </select>
                      <label>
                        <input
                          type="checkbox"
                          checked={rerank}
                          onChange={(e) => setRerank(e.target.checked)}
                        />{" "}
                        Rerank
                      </label>
                      <input
                        value={tags}
                        aria-label="Tags"
                        onChange={(e) => setTags(e.target.value)}
                        placeholder="Tags, comma separated"
                      />
                    </>
                  )}
                </div>
              )}
            </section>
            <div aria-live="polite">
              {status && <p role="alert">{status}</p>}
              {busy && (
                <p>
                  {ask ? "Checking sources…" : "Searching the index…"}{" "}
                  <button onClick={() => cancel.current?.abort()}>
                    Cancel
                  </button>
                </p>
              )}
              {degraded && <p>Limited results · {degraded} unavailable</p>}
            </div>
            <div hidden={!ask}>
              <Chat
                key={key}
                token={key}
                site={site}
                visible={ask}
                configured={coverage?.generation_configured}
                needsKey={() => {
                  setDraftKey(key);
                  setAccess(true);
                  window.scrollTo(0, 0);
                }}
                setBusy={setChatBusy}
                setHasTurns={setHasTurns}
              />
            </div>
            {!ask && !data && !busy && (
              <aside>
                <h3>Try a search</h3>
                {[
                  "Docker networking",
                  "Find large files in Linux",
                  "Bash redirect stderr to a file",
                  "Continuous integration with Jenkins",
                  "Ansible configuration",
                ].map((x) => (
                  <button key={x} onClick={() => submit(x)}>
                    {x}
                    <ArrowUpRight size={16} />
                  </button>
                ))}
              </aside>
            )}
            {!ask && data && (
              <>
                <div className="summary">
                  {data.results.length} matches ·{" "}
                  {Math.round(data.timings_ms.total)} ms retrieval
                </div>
                {params.has("debug") && (
                  <pre>
                    {JSON.stringify(
                      {
                        cache: data.cache,
                        generation: data.generation_status,
                        answerCache: data.answer_cache,
                        version: data.index_version,
                        degraded,
                        ...data.timings_ms,
                      },
                      null,
                      2,
                    )}
                  </pre>
                )}
                {data.results.map((h) => (
                  <Card key={h.label} hit={h} />
                ))}
                {!data.results.length && (
                  <p>Try fewer tags or a broader question.</p>
                )}
                <div className="vote">
                  {voted ? (
                    "Thanks for your feedback."
                  ) : (
                    <>
                      Helpful?
                      <button aria-label="Yes" onClick={() => vote(1)}>
                        <ThumbsUp size={16} />
                      </button>
                      <button aria-label="No" onClick={() => vote(-1)}>
                        <ThumbsDown size={16} />
                      </button>
                    </>
                  )}
                </div>
              </>
            )}
          </>
        )}
        {!about && coverage && (
          <p className="summary">
            {coverage.lexical.toLocaleString("en-US")} passages available for
            keyword search
            {" · "}
            {coverage.vectors.toLocaleString("en-US")} indexed for vector search
            {coverage.vectors < coverage.lexical &&
              ". Vector coverage is partial."}
          </p>
        )}
      </main>
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
