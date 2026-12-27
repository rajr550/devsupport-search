# Saved chats and privacy

## Decision

Ask stores opt-in saved chats in **IndexedDB in the visitor’s browser**. Redis keeps temporary follow-up context for 30 minutes. This adds no storage service, payment details or Groq calls. Visitors can reopen chats on the same browser profile and device. Clearing site data, switching browsers, private browsing or storage eviction can remove them. Each new chat starts in temporary mode.

| User action | Current behavior | Groq calls |
| --- | --- | --- |
| Start a chat | Choose **Save chat** after a reply. Confirm the shared-device warning once per chat. | 0 |
| Save a response | Append the completed question, answer, citation attribution and time in one browser transaction. Create the title from the first question. | 0 |
| Find or reopen | Show a searchable sidebar grouped by date. Read the selected transcript locally. | 0 |
| Rename, delete, clear all | Update local records. Deletion also attempts to clear open sessions in this tab. | 0 |
| Ask a follow-up | Retrieve current evidence using the topic and recent questions. Only the final answer can use Groq. | 0 or 1 |

## Storage and privacy

1. Use a versioned IndexedDB database with a threads store keyed by random ID and a turns store keyed by conversation ID and position. Index by last activity. Keep title, mode, timestamp, source links, author and license. Skip private turns, credentials, raw search payloads, model reasoning and embeddings.
2. Keep the visual history separate from the short context used for retrieval. Never store Groq keys or DevSupport tokens with chats. Namespace saved chats by a digest derived from the DevSupport key. Same-browser storage does not protect visitors sharing a browser profile. Use temporary mode for shared computers.
3. Allow 50 chats per key. Remove expired records on the next successful history access at least 30 days after their last save. Show the expiry policy before opt-in. Offer deletion and export. If a write fails or space is full, keep the current conversation usable and clearly mark it unsaved.
4. A historical answer is a dated record. On resumption after Redis expiry, create a fresh thread and pass at most the original question and two recent questions through an explicit, bounded resume path. Treat restored content as untrusted input. Reapply sensitive-data screening and source visibility checks. Do not trust saved assistant text or links as evidence. Reopening alone must never send text to Groq.
5. Deleting history leaves downloads, other tabs, separate server query logs, backups and the one-hour answer cache untouched. See [retention](runbook.md#backup-and-privacy). Avoid secrets even with automated screening.

## Cross-device history

If cross-device sync becomes necessary, use the deployment's existing PostgreSQL instance with durable storage and individual authenticated accounts. A shared demo key cannot identify a visitor. Keep anonymous chats browser-only. Require explicit opt-in to import any local conversations.

Store conversations with an owner ID, title and update time. Store turns with a conversation ID, sequence, unique request ID, filtered question, answer and citation metadata. Enforce ownership on list, read, append, rename and delete. Use paginated reads, idempotent writes, cascading deletion and per-user storage limits. Keep Redis disposable. Enable sync only if the existing host has enough free persistent space and backups. There is no dependency on a new paid database.

## Verification

Run `uv run --no-project --with playwright python scripts/history_smoke.py PATH_TO_KEY` against the demo. The test uses a disposable browser profile and disables AI answers. A saved conversation remains local when reopened. Only a new submission contacts the Ask endpoint.

## Release checks

- Verify refresh, reopen, rename, delete, clear all, expiry and recovery after a failed browser write.
- Verify a private chat leaves no conversation history after refresh and a key change hides other profiles.
- Verify a restored question cannot force an old source to be cited after deletion.
- Count provider calls during history operations. Require zero for every action other than submitting a new question.
- For sync, test two separate accounts against every operation, including guessed IDs, revocation and deleting an account.
