# Chat history for public deployment

## Decision

Use **IndexedDB in the visitor's browser** for opt-in saved chats in the first public demo. Keep Redis for short-lived context. This adds no storage service, payment details or Groq calls. Visitors can reopen chats on the same browser profile and device. Clearing site data, switching browsers, private browsing or storage eviction can remove them. This is a plan. The current app keeps the transcript only in page memory.

| User action | First public release | Groq calls |
| --- | --- | --- |
| Start a chat | Default to temporary. Offer “Save chats on this device” with a shared-device warning. | 0 |
| Save a response | Append the completed question, answer, citation attribution and time in one browser transaction. Create the title from the first question. | 0 |
| Find or reopen | Show a searchable sidebar grouped by date. Read the selected transcript locally. | 0 |
| Rename, delete, clear all | Update local records and clear any active Redis context on deletion. | 0 |
| Ask a follow-up | Retrieve current evidence using the topic and recent questions. Only the final answer can use Groq. | 0 or 1 |

## Storage and privacy

1. Use a versioned IndexedDB database with a conversations store keyed by random ID and a turns store keyed by conversation ID and position. Index by last activity. Keep title, mode, timestamp, source links, author and license. Skip private turns, credentials, raw search payloads, model reasoning and embeddings.
2. Keep the visual history separate from the short context used for retrieval. Never store Groq keys or DevSupport tokens with chats. Namespace saved chats by an opaque local profile identifier. Same-browser storage does not protect visitors sharing a browser profile. Use temporary mode for shared computers.
3. Start with a proposed limit of 50 chats and 30 days since last activity. Show the expiry policy before opt-in. Offer deletion and export. If a write fails or space is full, keep the current conversation usable and clearly mark it unsaved.
4. A historical answer is a dated record. On resumption after Redis expiry, create a fresh thread and pass at most the original question and two recent questions through an explicit, bounded resume path. Treat restored content as untrusted input. Reapply sensitive-data screening and source visibility checks. Do not trust saved assistant text or links as evidence. Reopening alone must never send text to Groq.
5. The existing query log and one-hour generated-answer cache have separate lifetimes. Before public launch, minimize logged text, set a cleanup schedule, and explain exactly what deleting a conversation removes.

## Cross-device history

If cross-device sync becomes necessary, use the deployment's existing PostgreSQL instance with durable storage and individual authenticated accounts. A shared demo key cannot identify a visitor. Keep anonymous chats browser-only. Require explicit opt-in to import any local conversations.

Store conversations with an owner ID, title and update time. Store turns with a conversation ID, sequence, unique request ID, filtered question, answer and citation metadata. Enforce ownership on list, read, append, rename and delete. Use paginated reads, idempotent writes, cascading deletion and per-user storage limits. Keep Redis disposable. Enable sync only if the existing host has enough free persistent space and backups. There is no dependency on a new paid database.

## Release checks

- Verify refresh, reopen, rename, delete, clear all, expiry and recovery after a failed browser write.
- Verify a private chat leaves no conversation history after refresh and a key change hides other profiles.
- Verify a restored question cannot force an old source to be cited after deletion.
- Count provider calls during history operations. Require zero for every action other than submitting a new question.
- For sync, test two separate accounts against every operation, including guessed IDs, revocation and deleting an account.
