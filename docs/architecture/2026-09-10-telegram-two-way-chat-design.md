# Telegram Two-Way Operations Chat Design

## Objective

Add a production-oriented Telegram ingress for the existing read-only Custom StateGraph assistant. Telegram users on an explicit allowlist can continue conversations through the same graph and tools used by the web console while receiving the same public event order: narration, tool start, tool completion, then streamed final answer.

## Boundaries

- Telegram uses an HTTPS webhook; the API never registers the webhook during startup.
- Both `chat_id` and `user_id` must be allowlisted.
- Only ordinary text messages are accepted. Bot-authored, edited, channel-post, media-only, and malformed updates are acknowledged and ignored.
- The webhook validates and durably enqueues an update, then returns immediately. LLM and tool execution happens in a separate worker.
- The graph remains read-only. No Telegram-specific system prompt or alternate agent is introduced.
- Conversation history is keyed by `(chat_id, user_id)` and limited to the latest 20 messages supplied to the graph.

## Architecture

`POST /api/v1/telegram/webhook` validates `X-Telegram-Bot-Api-Secret-Token` with a constant-time comparison, normalizes the update, applies the allowlist, and inserts a unique `update_id` into PostgreSQL. Duplicate and unsupported updates return HTTP 200 without creating work.

`TelegramChatWorker` claims the oldest queued update with a lease, serializes work per conversation, loads persisted history, and consumes structured `ChatEventEnvelope` objects from `ChatRunService`. HTTP SSE encoding remains an adapter around the same structured stream instead of becoming an internal protocol.

The Telegram delivery adapter maps events as follows:

1. `agent_message`: send a compact `Phân tích` message.
2. `tool_started`: send one `Công cụ sử dụng` message and persist its Telegram `message_id` against `tool_call_id`.
3. `tool_completed`: edit that same message with outcome and duration.
4. `answer_started`: send a short answer placeholder.
5. `answer_delta`: accumulate text and edit the answer no more frequently than every 800 ms.
6. Terminal event: force the final edit and persist the assistant turn.

Telegram text is sent as plain text to avoid malformed model-generated markup. Content longer than 4096 characters is split on paragraph/line boundaries; the first segment is edited in place and later segments are sent as new messages.

## Persistence

`telegram_chat_update` is the durable inbox. It stores the normalized text and platform identifiers, state (`QUEUED`, `PROCESSING`, `COMPLETED`, `RETRYING`, `FAILED`), attempts, lease timestamp, error code, and timestamps. `update_id` is unique.

`telegram_chat_message` stores user and assistant conversation turns. It contains the conversation key, role, content, source update, optional run identifier, and timestamp. History queries return the latest 20 rows in chronological order. `/reset` deletes only the caller's conversation rows.

`telegram_tool_message` maps `(update_id, tool_call_id)` to the Telegram message created for that tool so a completion edits the correct timeline item.

## Reliability and Security

- Webhook secrets must use Telegram's allowed token alphabet and are never logged.
- Empty allowlists deny all inbound chat.
- Duplicate `update_id` values are idempotently acknowledged.
- Worker claims use a lease so abandoned work can return to the queue after restart.
- Failures retry with bounded exponential backoff; permanent Telegram 4xx responses fail without retry. HTTP 429 honors `retry_after` within a configured cap.
- Logs carry `update_id` and masked chat/user identifiers, never bot tokens or full message bodies.
- One update per conversation is processed at a time to prevent interleaved timelines.

## Operations

`python -m aiops_its.apps.telegram_webhook setup|info|delete` manages the webhook explicitly. `setup` sends `allowed_updates=["message"]` and `drop_pending_updates=false` unless deliberately changed later.

The Compose stack gains a dedicated `aiops-its-telegram-chat-worker`. API and worker receive only the Telegram settings each needs.

## Verification Boundary

Focused tests cover secret validation, allowlisting, duplicate delivery, queue claiming, persisted history, command handling, event-to-message ordering, in-place tool completion, answer throttling, text splitting, retry semantics, and stale-claim recovery. A fake Telegram HTTP service provides integration coverage. A real Telegram smoke test requires an operator-provided bot token, public HTTPS URL, and allowlisted identifiers and is reported separately from automated verification.
