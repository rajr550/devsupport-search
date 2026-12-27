import { lazy, Suspense } from "react";
import { ArrowUpRight } from "lucide-react";
const MarkdownAnswer = lazy(() => import("./Answer"));

export function Answer({ text }: { text: string }) {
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
export type Result = {
  query_id: string;
  answer?: string;
  context_status?: string;
  history_allowed?: boolean;
  example_notice?: string;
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

export function Card({ hit: h }: { hit: Hit }) {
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
