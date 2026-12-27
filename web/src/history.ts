import type { Result } from "./Results";

export type Turn = {
  question: string;
  data: Result;
  site: string;
  ai: boolean;
  time: number;
  historical?: boolean;
};
export type Thread = {
  id: string;
  turns: Turn[];
  updated: number;
  saved?: string;
  title?: string;
  revision?: string;
};
export type Entry = {
  id: string;
  title: string;
  updated: number;
  count: number;
  revision: string;
};
export const blank = (): Thread => ({
  id: crypto.randomUUID(),
  turns: [],
  updated: Date.now(),
});
const ttl = 30 * 86400000;
const range = (id: string) =>
  IDBKeyRange.bound([id, 0], [id, Number.MAX_SAFE_INTEGER]);

async function open(token: string): Promise<IDBDatabase> {
  if (!token) throw Error("Enter your DevSupport key to access history.");
  const hash = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode("DevSupport history v1/" + token),
  );
  const suffix = Array.from(new Uint8Array(hash), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
  return new Promise((resolve, reject) => {
    const r = indexedDB.open("devsupport-chats-" + suffix, 1);
    r.onupgradeneeded = () => {
      const db = r.result;
      db.createObjectStore("threads", { keyPath: "id" }).createIndex(
        "updated",
        "updated",
      );
      db.createObjectStore("turns");
    };
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}

function request<T>(r: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}

// Both stores share one transaction. Never leave half a saved conversation.
async function transact<T>(
  token: string,
  work: (
    threads: IDBObjectStore,
    turns: IDBObjectStore,
    rows: Entry[],
  ) => Promise<T>,
) {
  const db = await open(token);
  try {
    const tx = db.transaction(["threads", "turns"], "readwrite");
    const done = new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error || Error("History write aborted."));
    });
    try {
      const threads = tx.objectStore("threads"),
        turns = tx.objectStore("turns");
      const rows: Entry[] = await request(threads.index("updated").getAll());
      const cutoff = Date.now() - ttl;
      for (const row of rows)
        if (row.updated <= cutoff) {
          threads.delete(row.id);
          turns.delete(range(row.id));
        }
      const result = await work(
        threads,
        turns,
        rows.filter((r) => r.updated > cutoff).reverse(),
      );
      await done;
      return result;
    } catch (error) {
      try {
        tx.abort();
      } catch {
        /* transaction already closed */
      }
      await done.catch(() => {});
      throw error;
    }
  } finally {
    db.close();
  }
}

export function listChats(token: string) {
  return transact(token, async (_a, _b, rows) => rows);
}

function safeURL(value: string | undefined, license = false) {
  try {
    const url = new URL(value || "");
    if (
      url.protocol === "https:" &&
      !url.username &&
      !url.password &&
      (license
        ? url.hostname === "creativecommons.org"
        : /^(unix|devops)\.stackexchange\.com$/.test(url.hostname))
    )
      return url.href;
  } catch {
    /* Stored links are untrusted. */
  }
  return "";
}

// Save an attribution snapshot, without raw search results, headers or telemetry.
function snapshot({ question, site, ai, time, data }: Turn): Turn {
  return {
    question,
    site,
    ai,
    time,
    historical: true,
    data: {
      query_id: data.query_id,
      answer: data.answer,
      answer_type: data.answer_type,
      context_status: data.context_status,
      history_allowed: true,
      example_notice: data.example_notice,
      citations: data.citations?.map((c) => ({
        n: c.n,
        label: c.label,
        title: c.title,
        site: c.site,
        evidence: c.evidence,
        owner_display_name: c.owner_display_name,
        owner_url: safeURL(c.owner_url) || undefined,
        content_license: c.content_license,
        license_url: safeURL(c.license_url, true),
        url: safeURL(c.url),
        tags: [],
        snippet: "",
        sources: {},
      })),
      results: [],
      cache: "",
      index_version: data.index_version,
      timings_ms: {},
    },
  };
}

export function saveChat(token: string, thread: Thread) {
  return transact(token, async (threads, turns, rows) => {
    const eligible = thread.turns.filter((t) => t.data.history_allowed);
    if (!eligible.length)
      throw Error("This chat has no eligible turns to save.");
    const id = thread.saved || crypto.randomUUID();
    const current = rows.find((r) => r.id === id);
    if (thread.saved && (!current || current.revision !== thread.revision))
      throw Error("Saved chat changed or expired. Reopen it before saving.");
    if (!current && rows.length >= 50)
      throw Error("History is full. Delete a saved chat first.");
    const entry: Entry = {
      id,
      title: current?.title || eligible[0].question.slice(0, 80),
      updated: Date.now(),
      count: eligible.length,
      revision: crypto.randomUUID(),
    };
    threads.put(entry);
    for (let i = current?.count || 0; i < eligible.length; i++)
      turns.put(snapshot(eligible[i]), [id, i]);
    return entry;
  });
}

export function readChat(token: string, id: string) {
  return transact(token, async (_threads, turns, rows): Promise<Thread> => {
    const meta = rows.find((r) => r.id === id);
    if (!meta) throw Error("Saved chat is no longer available.");
    const items: Turn[] = await request(turns.getAll(range(id)));
    if (items.length !== meta.count || !items.length)
      throw Error("Incomplete saved chat.");
    return {
      ...blank(),
      title: meta.title,
      saved: id,
      revision: meta.revision,
      turns: items.map(snapshot),
    };
  });
}

export function renameChat(token: string, id: string, title: string) {
  return transact(token, async (threads, _turns, rows) => {
    const meta = rows.find((r) => r.id === id);
    if (!meta) throw Error("Chat expired.");
    threads.put({ ...meta, title: title.trim().slice(0, 80) });
  });
}

export function eraseChats(token: string, id?: string) {
  return transact(token, async (threads, turns) => {
    if (id) {
      threads.delete(id);
      turns.delete(range(id));
    } else {
      threads.clear();
      turns.clear();
    }
  });
}

export function resumeQuestions(thread: Thread, site: string, ai: boolean) {
  const prior: Turn[] = [];
  for (const t of thread.turns) {
    if (!t.data.history_allowed || t.site !== site || t.ai !== ai) {
      prior.length = 0;
      continue;
    }
    if (t.data.context_status !== "follow_up") prior.length = 0;
    prior.push(t);
  }
  return (prior.length > 3 ? [prior[0], ...prior.slice(-2)] : prior).map(
    (t) => t.question,
  );
}
