# Telegram Two-Way Operations Chat Deployment

## Purpose

This runbook configures the read-only operations assistant for two-way Telegram chat. The API receives authenticated Telegram webhooks and a separate worker runs the same Custom StateGraph used by the web console.

## Prerequisites

- A Telegram bot token created through BotFather.
- A public HTTPS endpoint routing to `POST /api/v1/telegram/webhook` on the API service.
- The numeric `chat_id` and `user_id` values authorized to use the assistant.
- Database migration `009_telegram_two_way_chat` applied.

## Configuration

Set these values in the deployment secret/environment manager:

```env
TELEGRAM_BOT_TOKEN=<bot-token>
TELEGRAM_WEBHOOK_URL=https://ops.example.com/api/v1/telegram/webhook
TELEGRAM_WEBHOOK_SECRET=<random-A-Za-z0-9_-secret>
TELEGRAM_ALLOWED_CHAT_IDS=123456789,-1001234567890
TELEGRAM_ALLOWED_USER_IDS=123456789,987654321
```

Both identifiers are checked. In a group chat, an allowed user is still denied unless the group `chat_id` is also allowed. Empty allowlists deny all inbound messages.

Do not reuse `WEBHOOK_SECRET`; keep the Telegram secret separate and rotate it independently.

## Deploy

Apply migrations, then start the API and Telegram worker:

```powershell
Set-Location src/backend
..\..\.venv\Scripts\python.exe -m alembic upgrade head
Set-Location ..\..
docker compose -f infra/local/compose.yaml up -d aiops-its-api aiops-its-telegram-chat-worker
```

Register the webhook explicitly after the public route is reachable:

```powershell
.\.venv\Scripts\python.exe -m aiops_its.apps.telegram_webhook setup
.\.venv\Scripts\python.exe -m aiops_its.apps.telegram_webhook info
```

The API does not call `setWebhook` during startup.

## Operator Commands

- `/start`: show the assistant's supported operational scope.
- `/help`: show command help.
- `/reset`: clear only the caller's `(chat_id, user_id)` conversation context.

Ordinary text runs through the shared read-only LangGraph. Telegram displays public analysis narration, each tool invocation and completion, then the progressively updated answer.

## Validation

1. Send `/start` from an allowed account and confirm one introduction message.
2. Send an operational question that requires metrics.
3. Confirm the timeline order is `Phân tích`, `Công cụ sử dụng`, tool completion on the same message, then the final answer.
4. Send a follow-up question and confirm it retains prior context.
5. Send `/reset`, then confirm a follow-up no longer uses the previous context.
6. Send from an unlisted account and confirm there is no bot response and no queued database row.

Useful database checks:

```sql
SELECT update_id, state, attempts, last_error_code, created_at
FROM telegram_chat_update
ORDER BY update_id DESC
LIMIT 20;
```

## Troubleshooting

- `401 Unauthorized`: Telegram secret header does not match `TELEGRAM_WEBHOOK_SECRET`.
- Webhook returns `200` with `accepted=false`: update is unsupported, duplicated, or outside the two allowlists.
- Update remains `RETRYING`: inspect `last_error_code`, worker connectivity, Telegram rate limits, and the Bot API endpoint.
- Update remains `PROCESSING` after a worker crash: restart the worker; stale claims are returned to the queue after the lease expires.
- Telegram shows a stale answer placeholder: inspect the worker logs using `update_id`; the next retry will re-enter the durable update.

Never paste the bot token or webhook secret into logs, tickets, screenshots, or CLI arguments.

## Disable and Roll Back

Remove the webhook before stopping the worker:

```powershell
.\.venv\Scripts\python.exe -m aiops_its.apps.telegram_webhook delete
docker compose -f infra/local/compose.yaml stop aiops-its-telegram-chat-worker
```

Deleting the webhook does not delete stored conversation or audit rows. Database downgrade is a separate destructive operation and should only be performed under an approved rollback procedure.
