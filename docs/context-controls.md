# Context controls: first runtime increment

Owner-only `/context/{session_id}` GET/POST saves strict, revisioned session instructions, per-message policies and an estimated budget. Initial expected revision is zero. Foreign-message selectors are rejected. `/context/{session_id}/turns/{turn_id}` reads the policy captured atomically when that turn was created; changes never replace an earlier turn's policy.

The model loop now inserts session instructions separately from transcript history and omits explicitly excluded messages. Retrieve blocks dispatch until an authorized retrieval selection is available. Token accounting uses UTF-8 bytes divided by four plus framing, not a provider tokenizer or upper bound; provider limits remain authoritative. Overflow never silently drops pins.

## Compaction

Reviewed compaction folds selected messages into the summary. When the owner compacts, covered messages with `allow-summary` rule are no longer sent to the model; the summary stands for them. Compaction is reviewed, never silent. Pinned messages (`keep-exact`) are never folded. Folding is undone by pinning a message, clearing its rule, or restoring a summary version that did not cover it.

Existing unconfigured conversations retain their prior behavior. A chat with a saved policy is never summarized unasked: it keeps answering until its own budget is full, then refuses and says what to do. Decisions and open questions that still hold are copied into the chat that continues it, after an automatic or a reviewed fork. Owner-only POST `/context/{session_id}/fork` accepts a reviewed summary, exact context revision, last-message boundary and idempotency request ID. It closes the parent and creates the child atomically, preserving session instructions and keep-exact selectors as references to original messages. Pins are never copied into the transcript or memory outbox. Active turns and stale review boundaries reject the fork. Existing parent summaries remain untrusted summary context and are not yet individually editable here. Model-role summarization, retrieval selection, inherited agent/project layers and effective input snapshots remain open requirements.

Offline forgetting clears both current instructions and per-turn policy payloads inside the existing exclusive redaction transaction, followed by the existing WAL/vacuum cleanup. The browser gateway allowlist and frontend are unchanged.

Validation: actual loop recorder observes excluded content absent and exact pins/instructions present; selectors/revisions/retrieval/overflow prevent invalid dispatch; policy snapshots survive later edits; raw temporary database inspection confirms forgotten instruction text is removed. Context, loop, submissions and forgetting suites: 54 passed.

Reviewed-fork validation: 56 context/loop/forgetting/submission tests passed, including original pin identity, no duplicated memory delivery, atomic stale-boundary rejection and a real subsequent model turn.

## Owner reads through the gateway (2026-10-17)

The owner-control credential may read `GET /context/{session_id}` and `GET /context/{session_id}/summary`
(browser path `/api/control/pi/context/...`), which feed the dashboard's Context view. Every context
write (`POST /context/{id}`, `/fork`, `/summary`, `/summary/restore`) and the turn snapshot and
selection reads stay with the recovery credential until their UI exists. Forgotten or unknown
conversations return 404. Tests: `tests/test_owner_context_read.py`.
