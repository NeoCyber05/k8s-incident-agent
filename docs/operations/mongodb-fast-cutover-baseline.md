# MongoDB Fast Cutover Baseline & Dependency Inventory

**Thời điểm ghi nhận:** 2026-10-12 02:00:00 (Asia/Saigon)  
**Branch hiện tại:** `feat/migration-to-mongodb`  
**Git HEAD Commit:** `c3b89109083307d20f50e9ed3d5f7a00573e8814`  
**Quy ước kiểm soát mã nguồn:** Giữ nguyên working tree, KHÔNG commit, KHÔNG stash, KHÔNG reset.

---

## 1. Trạng thái Môi trường & Blockers

| Thành phần | Trạng thái | Ghi chú / Chi tiết |
|---|---|---|
| **Docker Engine** | ⚠️ `Stopped` | `com.docker.service` đang dừng trên máy chủ Windows. Lệnh `docker ps` trả về lỗi kết nối pipe. |
| **MongoDB Atlas Local (27017)** | ⚠️ `Unreachable` | `ServerSelectionTimeoutError` khi probe `localhost:27017`. Cần Docker Desktop chạy để start container Mongo. |
| **Đánh giá Blocker** | **BLOCKER cho Integration Test** | Theo quy tắc plan, không tự khởi động lại stack nếu không có quyền điều khiển docker daemon. Các test yêu cầu `REQUIRE_MONGO=1` sẽ tạm hoãn đến khi container Mongo sẵn sàng; các contract/unit test không cần live Mongo chạy bình thường. |

---

## 2. Kết quả Baseline Test Suite

### Web Frontend (`src/web`)
- **TypeScript Typecheck (`pnpm typecheck`):** ✅ **PASS** (Exit code 0, không có lỗi kiểu)
- **Vitest Suite (`pnpm test run`):** ✅ **PASS** (61 test files passed, 439 tests passed, 0 failures)

### Backend Python Suite
- **Unit Tests `platform_kernel` (`pytest tests/unit/platform_kernel`):** ✅ **PASS** (40 passed, 16 skipped do thiếu live MongoDB).
- **Audit Tool Test (`test_mongo_cutover_audit.py`):** ✅ **PASS** (5/5 tests passed).

---

## 3. Tổng hợp Quét AST Dependency (`scripts/audit_mongo_cutover.py`)

- **Tổng số SQL imports phát hiện:** 335 imports (bao gồm `sqlalchemy`, `asyncpg`, `alembic`).
- **Tổng số khai báo SQL table (`__tablename__`):** 39 bảng.
- **Tổng số tham chiếu cấu hình SQL / `DATABASE_URL`:** 15 vị trí (`infra/local/compose.yaml`, `.env.example`, `.env`, scripts).

---

## 4. Ma trận Inventory 39 SQL Tables & Ánh xạ MongoDB Collection

| # | SQL Table | File khai báo | Model Class | Collection Mongo Đích | Quan hệ & Cardinality | Queue / State / Lease | Transaction Boundary |
|---|---|---|---|---|---|---|---|
| 1 | `action_request` | `actions/models.py` | `ActionRequestModel` | `action_requests` | 1 doc / request, embed approvals | `state`: pending, approved, executing, completed, failed | Cùng `action_executions`, `outbox_events` |
| 2 | `action_approval` | `actions/models.py` | `ActionApprovalModel` | Embed trong `action_requests` | M-to-1 với request | Token / fingerprint, `expires_at` | Cùng `action_requests` |
| 3 | `action_execution` | `actions/models.py` | `ActionExecutionModel` | `action_executions` | Tách collection, compound `(action_request_id, attempt)` | `state`, `worker_id`, `lease_expires_at` | Cùng audit event |
| 4 | `action_audit_event`| `actions/models.py` | `ActionAuditModel` | `action_audit_events` | Tách collection, append-only | N/A | Cùng request / execution |
| 5 | `alert_record` | `alerts/persistence.py`| `AlertRecordModel` | `alerts` | 1 doc / alert, unique `fingerprint` | `status`: firing, resolved | Transaction ingest alert |
| 6 | `incident_case` | `chat_sessions/persistence.py` | `IncidentCaseModel` | `incidents` | 1 doc / incident, unique active key | `status`: open, mitigating, resolved, closed | Cùng `incident_alerts`, `chat_sessions` |
| 7 | `incident_alert` | `chat_sessions/persistence.py` | `IncidentAlertModel` | `incident_alerts` | Tách collection, compound `(incident_id, alert_id)` | Active membership | Cùng `incidents` |
| 8 | `chat_session` | `chat_sessions/persistence.py` | `ChatSessionModel` | `chat_sessions` | 1 doc / session, unique partial `incident_id` | `status`: active, closed | Cùng incident hoặc ad-hoc |
| 9 | `chat_message` | `chat_sessions/persistence.py` | `ChatMessageModel` | `chat_messages` | Tách collection, index `session_id`, `created_at` | N/A | Append message |
| 10 | `chat_run` | `chat_sessions/persistence.py` | `ChatRunModel` | `chat_runs` | Tách collection, index `session_id` | `state`: queued, running, completed | Queue claim worker |
| 11 | `chat_session_event`| `chat_sessions/persistence.py`| `ChatSessionEventModel` | `chat_session_events` | Tách collection, unique `(session_id, sequence)` | Sequence monotonic | Append event SSE |
| 12 | `chat_channel_binding`| `chat_sessions/persistence.py`| `ChatChannelBindingModel`| `chat_channel_bindings` | Tách collection, unique channel/thread | Binding active | Gắn channel |
| 13 | `smart_monitor_state` | `detection/smart/persistence.py` | `SmartMonitorStateModel` | `smart_monitor_state` | Compound monitor/node/revision | State monitor | Cùng snapshot |
| 14 | `smart_monitor_snapshot`| `detection/smart/persistence.py`| `SmartMonitorSnapshotModel` | `smart_monitor_snapshots` | Tách collection, sequence unique, TTL 14d | Sequence | Record snapshot |
| 15 | `provider_catalog_entries` | `integrations/models.py` | `ProviderCatalogEntryModel` | `provider_catalog_entries` | Catalog singleton/version | N/A | Bootstrap catalog |
| 16 | `provider_installations` | `integrations/models.py` | `ProviderInstallationModel` | `provider_installations` | Unique provider ID | `status`: active, disabled | Cùng connection |
| 17 | `provider_connections` | `integrations/models.py` | `ProviderConnectionModel` | `provider_connections` | Unique connection name | Encrypted credentials | Cùng binding |
| 18 | `provider_bindings` | `integrations/models.py` | `ProviderBindingModel` | `provider_bindings` | Unique service/target binding | Active binding | Cùng operation |
| 19 | `provider_operations` | `integrations/models.py` | `ProviderOperationModel` | `provider_operations` | Operation queue/history | `status`, `claim_token`, `lease_expires_at` | Queue claim worker |
| 20 | `provider_audit_events`| `integrations/models.py` | `ProviderAuditEventModel` | `provider_audit_events` | Append-only audit | N/A | Cùng operation |
| 21 | `its_inventory` | `its/inventory/models.py`| `ItsInventoryModel` | `its_inventory` (Mongo Phase 1) | Retire SQL model | Geo-indexed (2dsphere) | Bootstrap / update |
| 22 | `lab_run` | `lab/models.py` | `LabRunModel` | `lab_runs` | Unique partial active run | `state`: queued, running, completed | Queue claim worker |
| 23 | `llm_settings` | `llm/models.py` | `LlmSettingsModel` | `llm_settings` | Singleton settings | Config revision | Save settings |
| 24 | `llm_connection` | `llm/models.py` | `LlmConnectionModel` | `llm_connections` | Unique connection name | Encrypted API keys | Save connection |
| 25 | `llm_binding` | `llm/models.py` | `LlmBindingModel` | `llm_bindings` | Unique purpose binding | Purpose route | Save binding |
| 26 | `notification_attempt`| `notifications/persistence.py`| `NotificationAttemptModel`| `notification_attempts` | Dedupe attempt `(run_id, channel)` | `state`: pending, sent, failed | Notification worker |
| 27 | `notification_thread` | `notifications/persistence.py`| `NotificationThreadModel` | `notification_threads` | Unique `(incident_id, channel)` | Thread tracking | Link thread |
| 28 | `outbox_event` | `platform_kernel/database.py`| `OutboxEventModel` | `outbox_events` | Unique event ID | `status`: pending, published, claimed | Outbox relay claim |
| 29 | `inbox_event` | `platform_kernel/database.py`| `InboxEventModel` | `inbox_events` | Unique `(consumer, event_id)`, TTL 30d | Deduplication | Consumer transaction |
| 30 | `rca_trace_event` | `rca/live_trace.py` | `RcaTraceEventModel` | `rca_trace_events` | Tách collection, unique `(run_id, sequence)` | Append-only sequence | RCA execution trace |
| 31 | `rca_run` | `rca/persistence.py` | `RcaRunModel` | `rca_runs` | Unique `(alert_id, analysis_version)` | `state`: queued, running, completed | RCA worker claim |
| 32 | `evidence_reference`| `rca/persistence.py` | `EvidenceReferenceModel` | `rca_evidence` | Tách collection, index `run_id` | Evidence payload | Cùng RCA run |
| 33 | `rca_report` | `rca/persistence.py` | `RcaReportModel` | Embed trong `rca_runs` | 1 report / run | Terminal report | Cùng RCA run completion |
| 34 | `telegram_action_card`| `telegram_chat/action_models.py`| `TelegramActionCardModel`| `telegram_action_cards` | Unique `(action_request_id, chat_id)` | Card state | Telegram bot message |
| 35 | `telegram_action_callback`| `telegram_chat/action_models.py`| `TelegramActionCallbackModel`| `telegram_action_callbacks`| Unique callback token, expiry | Callback consume | Token consume |
| 36 | `telegram_chat_update`| `telegram_chat/persistence.py`| `TelegramChatUpdateModel`| `telegram_chat_updates` | Unique `update_id` (integer) | Ingest dedupe | Telegram webhook/poll |
| 37 | `telegram_chat_message`| `telegram_chat/persistence.py`| `TelegramChatMessageModel`| `telegram_chat_messages` | Unique `(chat_id, message_id)` | Message history | Ingest message |
| 38 | `telegram_tool_message`| `telegram_chat/persistence.py`| `TelegramToolMessageModel`| `telegram_tool_messages` | Unique `(update_id, tool_call_id)` | Tool output | Ingest tool output |
| 39 | `telegram_chat_target` | `telegram_chat/persistence.py`| `TelegramChatTargetModel`| `telegram_chat_targets` | Unique `(chat_id, user_id)` | Target registry | Save target |

---

## 5. Kế hoạch chuyển đổi tiếp theo (Đợt A: Task 1–5)

1. **Task 1: Schema registry & collection specs** (`schema.py` cho các module + cập nhật `mongo_collections.py`).
2. **Task 2: Transaction helper** (`platform_kernel/mongo_transactions.py` với `run_transaction`).
3. **Task 3: Claim, renew, reclaim** (`platform_kernel/mongo_queue.py` với `claim_one`, `renew_claim`, `fenced_update`).
4. **Task 4: Transactional outbox/inbox** (`platform_kernel/mongo_messaging.py`).
5. **Task 5: Mongo wake & live SSE relay** (`platform_kernel/mongo_wake.py`, `platform_kernel/live_events.py`, `bff/sse.py`).
