# Event-Driven Alert Pipeline & Progressive Notification Architecture Plan

> **Mục tiêu tài liệu:** Cung cấp thiết kế kỹ thuật chi tiết và kế hoạch triển khai từng bước (Task-by-Task) để chuyển đổi luồng xử lý cảnh báo (Alert Ingestion) và suy luận sự cố (AI Agent RCA) sang kiến trúc **Event-Driven Dual-Track**, phục vụ cho việc review, đánh giá và thực thi của Agent.

**Mục tiêu (Goal):** 
1. Giảm thời gian phản hồi cảnh báo tới người trực vận hành (SRE/On-call) từ **15–30s xuống < 100ms** (Instant Triage Alert).
2. Xóa bỏ hoàn toàn cơ chế **polling định kỳ lặp lại (DB polling loop)** gây lãng phí tài nguyên và lock contention trên PostgreSQL khi hệ thống rảnh.
3. Tách biệt hoàn toàn (Decouple) luồng thông báo nhanh (Fast-path Notification) và luồng suy luận AI Agent tải nặng (Heavy-path LangGraph/LiteLLM RCA) theo mô hình **Fan-Out song song**.
4. Cung cấp trải nghiệm cập nhật sự cố động lũy tiến (**Progressive Telegram Enrichment**): từ thông báo sự cố tức thời $\rightarrow$ cập nhật báo cáo nguyên nhân gốc và nút bấm khắc phục khi Agent phân tích xong $\rightarrow$ tự động đóng khi sự cố phục hồi.

**Công nghệ chủ đạo:** Python 3.10+, FastAPI, SQLAlchemy Async, PostgreSQL (LISTEN/NOTIFY + FOR UPDATE SKIP LOCKED), LangGraph, LiteLLM, Telegram Bot API, pytest-asyncio.

---

## 1. So sánh Hiện trạng (Current State) vs Kiến trúc Đề xuất (Target State)

### Hiện trạng (Current State):
```text
Prometheus/Alertmanager
         │ (HTTP POST webhook)
         ▼
[AlertService.ingest_alertmanager_payload]
         │ (Ghi AlertRecord + RcaRun trong cùng DB transaction)
         ▼
[PostgreSQL Database]
    ▲               ▲
    │ (Poll 1s)     │ (Poll 1s)
[RcaWorker]     [NotificationWorker]
    │               ▲
    │ (Mất 10-30s)  │ (Chỉ tạo NotificationAttempt sau khi RCA xong)
    └───────────────┘
```
- **Hạn chế:**
  - On-call kỹ sư phải chờ đợi Agent phân tích xong mới nhận được thông báo đầu tiên.
  - Vòng lặp `while True: sleep(1)` liên tục query DB dù không có cảnh báo mới.
  - Xử lý tuần tự, nghẽn luồng khi gặp bão cảnh báo (Alert storm).

### Kiến trúc Đề xuất (Target Event-Driven Architecture):
```mermaid
flowchart TD
    subgraph Ingest["1. FAST INGESTION & DEDUP (< 20ms)"]
        Prom[Prometheus / Alertmanager] -->|Webhook POST| API[Alert Ingest API]
        API -->|Fingerprint Dedup| API
        API -->|Atomic Commit| DB[(PostgreSQL: AlertRecord + OutboxEvent)]
        API -.->|200 Accepted| Prom
    end

    subgraph Broker["2. EVENT BUS (Postgres LISTEN/NOTIFY hoặc Queue)"]
        DB -->|Notify alert.firing| Bus[Event Bus / Outbox Dispatcher]
    end

    subgraph ParallelConsumers["3. DUAL-TRACK PARALLEL PROCESSING"]
        Bus -->|alert.firing| C_Notify["[Track 1: Fast Path] Instant Notification Consumer"]
        Bus -->|alert.firing| C_RCA["[Track 2: Heavy Path] Event-Driven RCA Worker"]

        C_Notify -->|Gửi ngay < 100ms| TG_Init["Telegram: 🔴 Alert Firing\n(Lưu telegram_message_id)"]

        C_RCA -->|Thu thập Telemetry| Telemetry["Prometheus / Loki / Traces"]
        C_RCA -->|Suy luận LangGraph/LLM| LLM["Multi-Agent RCA Engine"]
        LLM -->|Lưu RcaReport & Trace| DB
        C_RCA -->|Emit rca.completed| Bus
    end

    subgraph Progressive["4. PROGRESSIVE ENRICHMENT"]
        Bus -->|rca.completed| C_Notify
        C_Notify -->|editMessageText / Reply Thread| TG_Update["Telegram: ✅ Bổ sung Root Cause & Remediation Actions"]
    end
```

---

## 2. Các nguyên tắc cốt lõi (Global Constraints & Invariants)

1. **Tính bất biến và chống trùng lặp (Idempotency & Dedup):**
   - Webhook phải dedup theo `fingerprint = sha256(labels)` trước khi kích hoạt bất kỳ sự kiện nào.
   - Các bản tin lặp (duplicate heartbeat từ Alertmanager) chỉ cập nhật `last_seen_at`, không emit sự kiện mới và không gọi Agent phân tích lại.
2. **Đảm bảo tính nhất quán (Transactional Outbox):**
   - Không được phép gọi Message Broker hoặc Notification trước khi DB transaction commit thành công. Tránh tình trạng bắn tin báo động nhưng DB rollback thất bại.
3. **Zero-additional infra runtime (Mặc định):**
   - Driver mặc định sử dụng cơ chế **PostgreSQL `LISTEN/NOTIFY`** kết hợp `SKIP LOCKED`. Không ép buộc người dùng phải cài đặt thêm RabbitMQ hoặc Kafka trong môi trường local/edge, nhưng kiến trúc phải trừu tượng hóa qua `EventBus` interface để sẵn sàng cắm RabbitMQ/Redis Streams adapter khi mở rộng scale.
4. **Không làm hỏng luồng HITL và Action Control Plane:**
   - Các đề xuất hành động từ RCA (Remediation Actions) chỉ được gửi kèm dưới dạng nút tương tác phê duyệt, tuyệt đối không tự ý thực thi thay đổi.

---

## 3. Kế hoạch triển khai chi tiết từng Task (Task-by-Task Implementation)

### Task 1: Thiết kế Outbox Schema & Database Migration
**Tập tin cần tác động:**
- Tạo: `src/backend/aiops_its/migrations/versions/011_alert_outbox_events.py`
- Sửa: `src/backend/aiops_its/alerts/persistence.py`
- Sửa: `src/backend/aiops_its/alerts/domain.py`
- Test: `tests/integration/test_alert_outbox_migration.py`

**Mô tả:**
- Bổ sung bảng `alert_outbox_events` với các trường:
  - `id`: UUID (Primary Key)
  - `event_type`: `VARCHAR(64)` (`alert.firing`, `alert.resolved`, `rca.completed`)
  - `aggregate_id`: `VARCHAR(128)` (chính là `alert_id` hoặc `run_id`)
  - `payload`: `JSONB` (dữ liệu tinh gọn của sự kiện)
  - `status`: `VARCHAR(32)` (`pending`, `published`, `failed`)
  - `created_at`: `TIMESTAMPTZ`
  - `published_at`: `TIMESTAMPTZ` (nullable)
- Cung cấp domain entity `OutboxEvent` và mapping SQLAlchemy.

- [ ] Viết integration test kiểm tra schema migration 011 và rollback sạch sẽ.
- [ ] Định nghĩa `OutboxEvent` domain model và mapping persistence.
- [ ] Kiểm tra tạo bảng và index trên PostgreSQL.

---

### Task 2: Trừu tượng hóa Event Bus & PostgreSQL LISTEN/NOTIFY Driver
**Tập tin cần tác động:**
- Tạo: `src/backend/aiops_its/platform_kernel/bus.py`
- Tạo: `src/backend/aiops_its/platform_kernel/drivers/postgres_bus.py`
- Tạo: `src/backend/aiops_its/platform_kernel/drivers/memory_bus.py`
- Test: `tests/unit/platform/test_event_bus.py`

**Mô tả:**
- Thiết kế Interface:
  ```python
  class EventBus(Protocol):
      async def publish(self, topic: str, payload: dict[str, Any]) -> None: ...
      async def subscribe(self, topic: str) -> AsyncIterator[dict[str, Any]]: ...
  ```
- Triển khai `PostgresListenNotifyBus`:
  - Sử dụng kết nối asyncpg chuyên biệt lắng nghe kênh `LISTEN aiops_events`.
  - Trigger hoặc hàm notify của DB tự động phát tín hiệu `NOTIFY aiops_events, payload` ngay khi outbox row được commit.
- Triển khai `InMemoryEventBus` phục vụ chạy unit test độc lập không cần DB.

- [ ] Viết test cho `InMemoryEventBus` và kiểm tra publish/subscribe song song.
- [ ] Hiện thực `PostgresListenNotifyBus` với cơ chế auto-reconnect khi kết nối DB bị ngắt.
- [ ] Chạy test kiểm thử khả năng nhận sự kiện tức thì (< 5ms).

---

### Task 3: Tối ưu hóa Alert Ingestion Service (Atomic Ingestion + Outbox Emission)
**Tập tin cần tác động:**
- Sửa: `src/backend/aiops_its/alerts/service.py`
- Sửa: `src/backend/aiops_its/alerts/api.py`
- Test: `tests/unit/alerts/test_ingestion_outbox.py`

**Mô tả:**
- Trong `AlertService._ingest_alertmanager_payload`:
  - Khi phát hiện alert mới `firing`:
    - Tạo `AlertRecord`.
    - Tạo `OutboxEvent(event_type="alert.firing", payload={...})`.
    - Tạo `RcaRun(state="QUEUED")`.
    - Commit nguyên tử cả 3 thực thể trong 1 transaction duy nhất.
  - Khi alert chuyển sang `resolved`:
    - Cập nhật `AlertRecord`.
    - Tạo `OutboxEvent(event_type="alert.resolved", payload={...})`.
    - Commit transaction.
- Loại bỏ hoàn toàn mọi logic block mạng hoặc tính toán nặng trong request webhook.

- [ ] Viết test xác nhận cả AlertRecord và OutboxEvent đều được lưu nguyên tử.
- [ ] Viết test xác nhận bản tin lặp (duplicate) không sinh thêm OutboxEvent thừa.
- [ ] Đo lường thời gian phản hồi của Webhook API đảm bảo p99 < 30ms.

---

### Task 4: Fast-Track Instant Notification Consumer (Thông báo tức thời)
**Tập tin cần tác động:**
- Sửa: `src/backend/aiops_its/notifications/telegram.py`
- Sửa: `src/backend/aiops_its/notifications/service.py`
- Tạo: `src/backend/aiops_its/apps/event_notification_worker.py`
- Test: `tests/unit/notifications/test_event_notification_worker.py`

**Mô tả:**
- Tạo worker lắng nghe sự kiện `alert.firing`:
  - Lập tức soạn thảo bản tin thông báo ban đầu (Instant Alert Message) gửi lên Telegram.
  - Lưu lại `telegram_message_id` và `telegram_chat_id` tương ứng với `alert_id` vào cơ sở dữ liệu (`alert_notifications`).
  - Giao diện tin nhắn ban đầu:
    ```text
    🔴 [FIRING] HighHttp5xxRate trên service payment-api
    Mức độ: CRITICAL | Môi trường: production
    Thời điểm: 2026-09-12 23:20 UTC
    ⏳ AI Agent đang thu thập telemetry và điều tra RCA...
    ```

- [ ] Viết test cho `event_notification_worker` xử lý sự kiện `alert.firing`.
- [ ] Kiểm tra khả năng lưu trữ và liên kết `telegram_message_id` với `alert_id`.
- [ ] Đo lường độ trễ từ khi phát sinh event đến khi gửi Telegram (< 100ms).

---

### Task 5: Event-Driven RCA Worker (Kích hoạt phân tích sự kiện)
**Tập tin cần tác động:**
- Sửa: `src/backend/aiops_its/apps/rca_worker.py`
- Sửa: `src/backend/aiops_its/rca/service.py`
- Test: `tests/unit/rca/test_event_driven_rca_worker.py`

**Mô tả:**
- Thay đổi `RcaWorker`:
  - Chuyển từ cơ chế `while True: sleep(1)` polling sang lắng nghe sự kiện `alert.firing` từ Event Bus.
  - Vẫn giữ cơ chế lease-recovery định kỳ (chạy mỗi 30s hoặc lúc khởi động) để vét các tác vụ bị crash giữa chừng (fail-safe fallback).
  - Khi hoàn thành phân tích RCA:
    - Lưu `RcaReport`.
    - Tạo và phát sự kiện `rca.completed` kèm tóm tắt nguyên nhân gốc và đề xuất hành động.

- [ ] Viết test xác nhận `RcaWorker` thức dậy ngay khi có event thay vì đợi chu kỳ poll.
- [ ] Kiểm tra sự kiện `rca.completed` được phát đi với đầy đủ thông tin báo cáo.
- [ ] Đảm bảo cơ chế phục hồi lease cũ (stale lease recovery) vẫn hoạt động an toàn.

---

### Task 6: Progressive Telegram Enrichment (Làm giàu báo cáo lũy tiến)
**Tập tin cần tác động:**
- Sửa: `src/backend/aiops_its/notifications/telegram.py`
- Sửa: `src/backend/aiops_its/apps/event_notification_worker.py`
- Test: `tests/unit/notifications/test_telegram_progressive_update.py`

**Mô tả:**
- `event_notification_worker` lắng nghe sự kiện `rca.completed`:
  - Tìm kiếm `telegram_message_id` đã lưu từ Task 4.
  - Gọi Telegram API `editMessageText` để cập nhật trực tiếp nội dung tin nhắn ban đầu (hoặc gửi reply trong thread):
    - Đính kèm bảng phân tích nguyên nhân gốc (Root Causes).
    - Đính kèm dẫn chứng metrics/logs/traces.
    - Tạo các Inline Keyboard Buttons tương tác để người vận hành có thể bấm phê duyệt hành động đề xuất (Action Control Plane).
- Lắng nghe sự kiện `alert.resolved`:
  - Cập nhật trạng thái tin nhắn sang `🟢 [RESOLVED]`.

- [ ] Viết test cho phương thức cập nhật tin nhắn động `editMessageText`.
- [ ] Kiểm tra định dạng Markdown và bảo vệ không làm đứt gãy nếu Telegram API trả về lỗi rate-limit.
- [ ] Viết test kiểm tra trạng thái chuyển đổi sang resolved.

---

### Task 7: Kiểm thử tải, bão cảnh báo (Storming) & Tích hợp đầu-cuối (E2E)
**Tập tin cần tác động:**
- Tạo: `tests/e2e/test_event_driven_alert_flow.py`
- Tạo: `tests/unit/alerts/test_alert_storm_coalescing.py`

**Mô tả:**
- Giả lập kịch bản bão cảnh báo: Gửi 100 alert webhooks liên tiếp trong 2 giây.
  - Đảm bảo Ingestion API xử lý mượt mà, không nghẽn connection pool.
  - Đảm bảo việc khử trùng lặp (Dedup) lọc chính xác các bản tin trùng.
  - Đảm bảo các tác vụ RCA không bị spawn tràn lan vượt quá hạn ngạch cho phép.
  - Đảm bảo toàn bộ luồng thông báo gửi đúng 1 thông báo gốc và cập nhật kết quả tương ứng.

- [ ] Chạy toàn bộ test suites `uv run pytest`.
- [ ] Kiểm chứng độ trễ p95 end-to-end.
