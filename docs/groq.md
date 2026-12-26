# Cited answers on Groq Free

Search and excerpt mode work without a Groq account. The optional generator is Groq's hosted `openai/gpt-oss-120b`. It runs independently of the machine serving DevSupport. The deployed application uses the same code path as the demo. Visitors only need a DevSupport access key.

## Enable the existing Windows demo

1. Sign in to [Groq Console](https://console.groq.com/keys). Select a dedicated organization on the **Free** plan. Leave billing and auto-recharge off. Check the [billing FAQ](https://console.groq.com/docs/billing-faqs) and [limits](https://console.groq.com/docs/rate-limits) before activation. The server cannot verify a key's billing plan.
2. In the organization's Data Controls, enable [Zero Data Retention](https://console.groq.com/docs/your-data). Create a new API key for DevSupport.
3. Start Docker Desktop. With the [demo running](runbook.md), open PowerShell in the repository root. Run the following command. Type `FREE` to confirm those settings and paste the key at the hidden prompt.

```powershell
.\.venv\Scripts\python.exe .\scripts\configure_groq.py
```

Setup saves the key in the current user's profile at `%LOCALAPPDATA%\DevSupport\groq.key`, outside this repository. The file contains plaintext. Keep the profile private. The script recreates the API alone, then checks that it can read the key. Setup does not test the credential with Groq. Never put this key in the browser, Git, a screenshot or a chat.

4. Open [Ask with diagnostics](http://127.0.0.1:8080/?mode=ask&debug=1). Use your usual **DevSupport** key from `demo.key`. Try “How can I find files owned by a particular user in Linux?” An **AI answer** with `generated` confirms a validated provider response. An **Excerpt** is a direct quote. A valid key can still produce excerpts.

On a restart that recreates the API using only the base Compose file, remote generation switches off. Run `python scripts/configure_groq.py reuse` to remount the existing secret after checking the account settings. Run `python scripts/configure_groq.py disable` to switch back to excerpts and retain the local file. To revoke access permanently, revoke the key in Groq Console. To rotate it, run setup again and revoke the old key.

## Conversational Ask

Use **New chat** to start another topic and the chat selector to return to a conversation on the current page. **Clear chat** deletes its temporary context. The page transcript is in memory only. Its context in Redis expires 30 minutes after the last completed question. Refreshing loses the page transcript. The [saved history plan](chat-history-plan.md) covers persistent storage for a future release.

Turn off **AI answers** to make zero Groq requests. Changing site or AI mode starts fresh retrieval context to avoid sending earlier local-only questions to the provider. Each new question uses local rules to identify a follow-up and combine it with the topic and up to two recent questions, capped at 480 prior characters. Earlier citations are checked against current retrieval and visibility rules. The model never receives the full transcript. Topic detection is heuristic. Restate ambiguous requests or start another chat when switching subjects.

The UI posts a random UUID as `conversation_id` to `/v1/ask`, then sends the last successful `query_id` as `previous_turn`. The API scopes context to the authenticated key. An expired context returns 410 and a stale turn returns 409. A DELETE on the same route with a JSON body containing `conversation_id` clears the context. Omitting both IDs keeps the original single-question behavior. Set `use_ai` to false to bypass provider calls and generated-answer caching. Clearing a thread does not delete the separate query logs or generated-answer cache.

Context handling, switching chats, feedback and clearing consume no generation quota. Each eligible question makes at most one provider request, with up to three passages and a 700-token completion cap. Exact validated cache hits do not consume provider quota. Avoid entering secrets even with screening enabled.

## Limits and failure handling

The server limits all instances sharing Postgres to 80 attempts and 160,000 estimated tokens per rolling day, with 8 attempts and 7,000 tokens per rolling minute. Each DevSupport key can use 20 attempts per day and 4 per minute. The first eligible request creates a small accounting table, `groq_budget`, in the API's database schema. The API role needs permission to create that table. Concurrent requests reserve a conservative estimate under a transaction lock. The server updates it using reported usage when available. A failed call can still consume a reservation.

These are application limits. Groq's organization limits may be lower or shared with other apps. The service has no billing integration, automatic retries or paid fallback. Only use credentials from a Free organization.

| Diagnostic | Meaning |
| --- | --- |
| generated / hit | Validated answer or revalidated cache entry |
| extractive | Remote generation is disabled or the secret file is missing or malformed |
| insufficient_evidence | No passage qualified, so Ask abstained |
| private_input / too_long | Input screening or the estimated request size prevented a call |
| pending / budget | Duplicate request in progress or local limit reached |
| unsupported | Output failed validation or lacked usable support |
| provider_error / rate_limited / cooldown | Provider failure, rejected key or throttling. Check the Free account and wait before retrying |
| unavailable | Check Redis, database permissions and API health |

## Data handling and verification

Search uses local indexes. Ask can send a question, brief earlier question context and up to three selected public answer excerpts to Groq. The API skips common secrets, IPs, email addresses and other sensitive patterns. These heuristics miss some private information. Keep sensitive material out of questions. The application retains scrubbed queries and feedback in Postgres until cleanup. Redis can hold generated text and quotes for one hour. Cache reuse requires the same user, question, index version, passages and generation settings. Revoked or hidden results are filtered before reuse.

The server builds links from the retrieved posts. Citation numbers must be valid, quotes must occur in the cited passage, and displayed code blocks must match source material. A matching quote does not prove the explanation is correct or a command is safe. Read the original post before running commands.

Run `python eval/answer_eval.py PATH_TO_DEVSUPPORT_KEY` to check citation provenance and compare response modes. With Groq enabled this can use Free quota. For a manual quality check, compare directness, command correctness, citation support and abstention against the same questions in excerpt mode. The automated API tests simulate Groq and require no provider key.

## Serving from an existing host

A Groq key supplies generation only. Hosting the application, its database, indexes and TLS endpoint requires a machine and network access. No hosted server or domain is provisioned by these files.

On an existing Docker host, complete the [base setup](runbook.md), change development credentials, keep internal ports private and issue revocable DevSupport keys per user. Configure a hostname you control with DNS pointing at the host. Allow public HTTP and HTTPS only for the edge proxy. After verifying the Groq Free and retention settings, set `DEVSUPPORT_GROQ_FILE` to the absolute path of a private key file readable by container UID 10001 and `PUBLIC_HOST` to the hostname. The Compose secret is a bind mount, so check file ownership and access on Linux. Then run the following.

```sh
docker compose -f deploy/compose.yml -f deploy/groq.yml -f deploy/public.yml up -d --no-deps api edge
```

Caddy serves the UI, readiness and the three authenticated application routes. Metrics, API documentation and internal services remain private. Check HTTPS, access control and a real Ask response before sharing a link. Leave out the Groq override to run with excerpts only.
