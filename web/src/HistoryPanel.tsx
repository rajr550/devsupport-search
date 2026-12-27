import { useEffect, useRef, useState } from "react";
import { Download, Pencil, Trash2, X } from "lucide-react";
import "./history.css";
import {
  listChats,
  readChat,
  renameChat,
  type Thread,
  type Entry,
} from "./history";

type Props = {
  token: string;
  close: () => void;
  select: (t: Thread) => void;
  erase: (id?: string) => Promise<void>;
  rename: (id: string, title: string) => void;
};

export default function HistoryPanel({
  token,
  close,
  select,
  erase,
  rename,
}: Props) {
  const modal = useRef<HTMLDialogElement>(null);
  const [rows, setRows] = useState<Entry[]>([]);
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const d = modal.current!;
    d.showModal();
    listChats(token)
      .then(setRows)
      .catch(() =>
        setError("Browser history is unavailable. Temporary chat still works."),
      );
    return () => d.close();
  }, [token]);
  async function action(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
      setRows(await listChats(token));
    } catch {
      setError(
        "Could not complete that action. Check browser storage and try again.",
      );
    } finally {
      setBusy(false);
    }
  }
  function remove(id?: string) {
    if (
      window.confirm(
        id
          ? "Delete this saved chat and any open copy?"
          : "Delete all saved chats for this key on this browser?",
      )
    ) {
      void action(() => erase(id));
    }
  }
  async function exportChat(id: string) {
    const t = await readChat(token, id);
    const data = JSON.stringify({ title: t.title, turns: t.turns }, null, 2);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([data], { type: "application/json" }),
    );
    a.download = "devsupport-chat-" + id + ".json";
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(a.href), 3000);
  }
  const filtered = rows.filter((r) =>
    r.title.toLowerCase().includes(search.trim().toLowerCase()),
  );
  const day = (n: number) =>
    new Date(n).toLocaleDateString(undefined, {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  return (
    <dialog
      ref={modal}
      className="history-panel"
      aria-label="Saved chats"
      onCancel={close}
    >
      <div className="history-head">
        <h2>Saved chats</h2>
        <button aria-label="Close history" onClick={close}>
          <X size={19} />
        </button>
      </div>
      <p>
        On this browser only. Up to 50 chats, kept for 30 days after the last
        save. Anyone with this browser profile may be able to read them.
      </p>
      <input
        type="search"
        aria-label="Search saved chats"
        placeholder="Search by title"
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />
      {error && <p role="alert">{error}</p>}
      {!error && !filtered.length && (
        <p>
          {rows.length
            ? "No titles match your search."
            : "Use Save chat to keep a conversation after refresh."}
        </p>
      )}
      <fieldset disabled={busy}>
        {filtered.map((r, i) => (
          <div key={r.id}>
            {(!i || day(filtered[i - 1].updated) !== day(r.updated)) && (
              <h3>{day(r.updated)}</h3>
            )}
            <div className="history-row">
              <button
                className="history-open"
                onClick={() =>
                  action(async () => {
                    select(await readChat(token, r.id));
                  })
                }
              >
                <span>{r.title}</span>
                <small>
                  {r.count} {r.count === 1 ? "turn" : "turns"}
                </small>
              </button>
              <button
                aria-label="Rename chat"
                title="Rename"
                onClick={() => {
                  const title = window
                    .prompt("Chat title (up to 80 characters)", r.title)
                    ?.trim()
                    .slice(0, 80);
                  if (title && !/gsk_/i.test(title))
                    void action(async () => {
                      await renameChat(token, r.id, title);
                      rename(r.id, title);
                    });
                }}
              >
                <Pencil size={16} />
              </button>
              <button
                aria-label="Export chat"
                title="Export JSON"
                onClick={() => action(() => exportChat(r.id))}
              >
                <Download size={16} />
              </button>
              <button
                aria-label="Delete chat"
                title="Delete"
                onClick={() => remove(r.id)}
              >
                <Trash2 size={16} />
              </button>
            </div>
          </div>
        ))}
        {!!rows.length && (
          <button className="erase-all" onClick={() => remove()}>
            Clear saved history
          </button>
        )}
      </fieldset>
    </dialog>
  );
}
