import { lazy, Suspense, useState, useRef, useEffect } from "react";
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
const MarkdownAnswer = lazy(() => import("./Answer"));

function Answer({ text }: { text: string }) {
  return (
    <Suspense fallback={<p>Formatting answer…</p>}>
      <MarkdownAnswer text={text} />
    </Suspense>
  );
}

type Hit = {
  site: string;
  label: number;
  title: string;
  url: string;
  snippet: string;
  tags: string[];
  owner_url?: string;
  owner_display_name: string;
  content_license: string;
  license_url: string;
  sources: Record<string, number>;
  highlights?: [number, number][];
};
type Result = {
  query_id: string;
  answer?: string;
  citations?: (Hit & { n: number; evidence: string })[];
  answer_type?: "generated" | "excerpt" | "abstained";
  answer_cache?: string;
  generation_status?: string;
  results: Hit[];
  cache: string;
  index_version: number;
  timings_ms: Record<string, number>;
};
const params = new URLSearchParams(location.search);
const about = location.pathname === "/about";
function Card({ hit: h }: { hit: Hit }) {
  let pos = 0;
  const pieces = (h.highlights || []).map(([start, end]) => {
    const before = h.snippet.slice(pos, start);
    pos = end;
    return (
      <span key={start}>
        {before}
        <mark>{h.snippet.slice(start, end)}</mark>
      </span>
    );
  });
  return (
    <article>
      <div className="source">{h.site} · Stack Exchange</div>
      <h2>
        <a href={h.url} target="_blank" rel="noopener">
          {h.title || "Open original post"} <ArrowUpRight size={17} />
        </a>
      </h2>
      <p>
        {pieces}
        {h.snippet.slice(pos)}
      </p>
      <footer>
        {h.tags.slice(0, 4).map((t) => (
          <span key={t}>{t}</span>
        ))}
        <a href={h.owner_url}>{h.owner_display_name}</a> ·{" "}
        <a href={h.license_url}>{h.content_license || "Source terms"}</a>
      </footer>
      {params.has("debug") && <code>{JSON.stringify(h.sources)}</code>}
    </article>
  );
}
function App() {
  const [key, setKey] = useState(sessionStorage.getItem("key") || "");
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
        ask ? "ask" : "search",
        ask
          ? { question: query, stream: true, site: site || null }
          : {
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
      if (!ask) {
        setData(await r.json());
        return;
      }
      const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += value;
        const events = buffer.split("\n\n");
        buffer = events.pop()!;
        for (const event of events) {
          const [kind, body] = event.split("\n");
          const payload = JSON.parse(body.slice(6));
          if (kind === "event: final") setData(payload);
        }
      }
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
        <button onClick={() => setAccess(!access)}>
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
              if (key.startsWith("gsk_")) {
                setKey("");
                setStatus(
                  "Use a DevSupport key here. Keep Groq keys on the server.",
                );
                return;
              }
              sessionStorage.setItem("key", key);
              setAccess(false);
              setStatus("");
            }}
          >
            <label>
              DevSupport key · saved in this tab
              <input
                type="password"
                autoComplete="off"
                value={key}
                onChange={(e) => setKey(e.target.value.trim())}
              />
            </label>
            <button>Save</button>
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
              reranked. When enabled, Ask sends your question and selected
              passages to Groq to draft a cited answer. Without generation, Ask
              shows an excerpt or related posts. Check the linked sources before
              running commands.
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
              your question. Avoid secrets.
            </p>
            <a href="https://github.com/rajr550/devsupport-search">
              Project repository ↗
            </a>
          </section>
        ) : (
          <>
            <section className={data || busy ? "compact" : "hero"}>
              <div className="source">
                STACK EXCHANGE &nbsp; / &nbsp; UNIX &amp; LINUX + DEVOPS
              </div>
              <h1>{ask ? "Ask a technical question" : "Find a solution"}</h1>
              <div className="modes">
                {["Search", "Ask"].map((name, i) => (
                  <button
                    key={name}
                    disabled={busy}
                    aria-pressed={ask === !!i}
                    onClick={() => {
                      setAsk(!!i);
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
              {ask && (
                <p className="summary">
                  {coverage && !coverage.generation_configured
                    ? "Excerpt mode · Answers come directly from Stack Exchange."
                    : "Ask may send your question and relevant excerpts to Groq. Leave out secrets and private details."}
                </p>
              )}
              {filter && (
                <div className="filters">
                  <select
                    value={site}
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
            {!data && !busy && (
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
            {data && (
              <>
                <div className="summary">
                  {data.results.length} matches ·{" "}
                  {Math.round(data.timings_ms.total)} ms retrieval
                </div>
                {data.answer && (
                  <article className="answer">
                    <strong>
                      {data.answer_type === "generated"
                        ? "AI answer · Check the sources"
                        : data.citations?.length
                          ? "Excerpt from a Stack Exchange answer"
                          : "No verified excerpt"}
                    </strong>
                    <Answer text={data.answer} />
                    {data.citations?.map((h) => (
                      <div className="citation" key={h.label}>
                        <a
                          href={h.url}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          [{h.n}] {h.title}
                        </a>
                        <footer>
                          <a href={h.owner_url}>{h.owner_display_name}</a> ·{" "}
                          {h.site} ·{" "}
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
                )}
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
