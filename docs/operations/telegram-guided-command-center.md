# Telegram Guided Command Center Operations Runbook

## Mục đích và Tổng quan (Purpose & Overview)

Tài liệu này hướng dẫn quy trình vận hành, triển khai, kiểm thử nghiệm thu trực tiếp (live acceptance), và phục hồi sự cố (rollback) cho **Telegram Guided Command Center** trong hệ thống AIOps-ITS.

Hệ thống cho phép người vận hành (operator) điều hướng trung tâm chỉ huy qua các lệnh native tiếng Việt (`/menu`, `/targets`, `/incidents`, `/pending`, `/new`), theo dõi vòng đời hành động kiểm soát (Action Control Plane - ACP) trên một thẻ thông điệp bền vững duy nhất (durable action card), và thực hiện quy trình phê duyệt hai bước an toàn (two-step approval flow).

---

## 1. Cấu hình Môi trường (Configuration)

Cấu hình các biến môi trường trong file `.env` hoặc hệ thống quản lý secrets:

```env
# Telegram Bot API Token & Webhook Endpoint
TELEGRAM_BOT_TOKEN=<your-bot-token>
TELEGRAM_WEBHOOK_URL=https://ops.example.com/api/v1/telegram/webhook
TELEGRAM_WEBHOOK_SECRET=<random-A-Za-z0-9_-secret>

# Quyền truy cập Telegram (Allowlists)
# Cả chat_id và user_id đều được kiểm tra nghiêm ngặt (danh sách phân tách bởi dấu phẩy)
TELEGRAM_ALLOWED_CHAT_IDS=2001,-1001234567890
TELEGRAM_ALLOWED_USER_IDS=3001,3002

# Tập hợp người phê duyệt hành động (Approver Allowlist)
# Phải là tập con hoặc bằng TELEGRAM_ALLOWED_USER_IDS.
# Người dùng thuộc allowed_user_ids nhưng KHÔNG thuộc approver list sẽ KHÔNG THỂ phê duyệt hành động.
TELEGRAM_ACTION_APPROVER_USER_IDS=3002

# Cấu hình worker xử lý thẻ hành động (Action Card Worker Tuning)
TELEGRAM_ACTION_CARD_LEASE_SECONDS=60
TELEGRAM_ACTION_CARD_POLL_INTERVAL_SECONDS=1.0
TELEGRAM_ACTION_CARD_MAX_ATTEMPTS=5
TELEGRAM_WORKER_METRICS_PORT=9103
```

> [!IMPORTANT]
> - `TELEGRAM_ACTION_APPROVER_USER_IDS` tách biệt hoàn toàn với danh sách người dùng thông thường `TELEGRAM_ALLOWED_USER_IDS`. Người dùng trong nhóm chat được cấp quyền hội thoại thông thường sẽ bị từ chối nếu không nằm trong danh sách approver.
> - Mỗi hành động thay đổi trạng thái hệ thống bắt buộc phải có sự phê duyệt độc lập (individual approval) từ người vận hành được ủy quyền.

---

## 2. Áp dụng Migration Cơ sở dữ liệu (Database Migration)

Áp dụng migration Alembic revision `015_telegram_action_cards` để tạo bảng lưu trữ thẻ hành động (`telegram_action_card`) và các token callback bảo mật một lần (`telegram_action_callback`):

```powershell
Set-Location src/backend
..\..\.venv\Scripts\python.exe -m alembic upgrade head
Set-Location ..\..
```

Xác nhận revision hiện tại của cơ sở dữ liệu đã đạt tới `015_telegram_action_cards`:

```powershell
uv run alembic current
```

---

## 3. Đăng ký Webhook và Menu Lệnh Tiếng Việt (Webhook & Command Registration)

Sau khi endpoint HTTPS công khai đã sẵn sàng trỏ vào `POST /api/v1/telegram/webhook`, thực hiện chạy lệnh setup:

```powershell
uv run python -m aiops_its.apps.telegram_webhook setup
```

Lệnh trên sẽ:
1. Đăng ký webhook URL và secret với Telegram Bot API.
2. Đăng ký tập lệnh theo phạm vi chat (`setMyCommands` với scope `{"type": "chat", "chat_id": ...}`) cho cả ngôn ngữ mặc định và `language_code="vi"`. Phạm vi mặc định giúp menu vẫn xuất hiện khi ứng dụng Telegram của người dùng không đặt tiếng Việt.
3. Với mỗi private chat được phép (chat ID dương), cấu hình rõ menu native bằng `setChatMenuButton` với loại `commands`. Telegram không hỗ trợ cấu hình menu button riêng bằng API này cho group chat (chat ID âm); trong group, người dùng vẫn có thể chọn lệnh từ danh sách slash-command.

Danh sách lệnh được hiển thị:
   - `/start` - Giới thiệu trợ lý vận hành
   - `/menu` - Mở trung tâm vận hành
   - `/targets` - Chọn mục tiêu vận hành
   - `/incidents` - Xem sự cố đang mở
   - `/pending` - Xem hành động chờ duyệt
   - `/new` - Tạo phiên trao đổi mới
   - `/help` - Xem hướng dẫn sử dụng

Kiểm tra trạng thái đăng ký webhook và command:

```powershell
uv run python -m aiops_its.apps.telegram_webhook info
```

---

## 4. Khởi động các Dịch vụ (Service Startup)

Khởi động các container trong hệ thống bằng Docker Compose:

```powershell
docker compose -f infra/local/compose.yaml up -d aiops-its-api aiops-its-telegram-chat-worker aiops-its-action-worker aiops-its-action-runner
```

Các dịch vụ bao gồm:
- `aiops-its-api`: Tiếp nhận webhook từ Telegram và phục vụ REST API.
- `aiops-its-telegram-chat-worker`: Chạy đồng thời 2 vòng lặp xử lý tin nhắn/callback Telegram và cập nhật thẻ hành động ACP (`TelegramActionCardWorker`). Mở cổng metrics 9103.
- `aiops-its-action-worker`: Thực thi vòng đời ACP (Action Control Plane), chuyển trạng thái `APPROVED` -> `EXECUTING` -> `VERIFYING` -> `SUCCEEDED` / `FAILED`.
- `aiops-its-action-runner`: Môi trường cách ly thực thi các Kubernetes actions.

---

## 5. Kiểm tra Menu Vận hành và Phân quyền (Menu & Authorization Verification)

1. **Kiểm tra `/menu` và `/pending` từ tài khoản hợp lệ:**
   - Mở private chat với bot và xác nhận nút **Menu** xuất hiện cạnh ô nhập; nhấn nút để thấy danh sách lệnh cùng mô tả tiếng Việt.
   - Gửi `/start` và xác nhận lời giới thiệu cùng dashboard `Trung tâm vận hành` được hiển thị trong một thông điệp, kèm bốn nút điều hướng nhanh.
   - Gửi lệnh `/menu` vào chat Telegram được phép.
   - Xác nhận bot hiển thị giao diện trung tâm chỉ huy với các nút inline: `Mục tiêu`, `Sự cố · N`, `Chờ duyệt · M`, `Phiên mới`.
   - Gửi `/pending` để xem danh sách các hành động đang chờ phê duyệt.

2. **Kiểm tra từ chối người dùng không có quyền:**
   - Gửi tin nhắn hoặc nhấn nút callback từ một tài khoản Telegram không có trong `TELEGRAM_ALLOWED_USER_IDS` hoặc gửi trong nhóm không nằm trong `TELEGRAM_ALLOWED_CHAT_IDS`.
   - Xác nhận webhook trả về `accepted=false` hoặc bot từ chối phản hồi, không tạo bản ghi xử lý trong database.
   - Với người dùng thuộc `TELEGRAM_ALLOWED_USER_IDS` nhưng **không** thuộc `TELEGRAM_ACTION_APPROVER_USER_IDS`: khi nhấn nút "Tiếp tục duyệt" trên thẻ hành động, bot trả lời thông báo callback: *"Bạn không có quyền phê duyệt hành động này."* và không thay đổi trạng thái ACP.

---

## 6. Thực thi Hành động Có thể Hoàn nguyên với Phê duyệt Độc lập (Reversible Action & Individual Approval)

Thực hiện quy trình kiểm tra với một hành động có thể hoàn nguyên an toàn (ví dụ: `scale_workload` từ 2 replicas lên 3 replicas, sau đó hạ về 2):

1. **Đề xuất hành động (Proposal):**
   - Đề xuất hành động thông qua phiên hội thoại trợ lý hoặc sự cố liên kết. Thẻ hành động xuất hiện trên Telegram ở trạng thái `AWAITING_APPROVAL` với các nút:
     - `Xem bằng chứng & thay đổi dự kiến`
     - `Tiếp tục duyệt`
     - `Từ chối`
   - Mỗi hành động yêu cầu một phê duyệt độc lập (individual approval) riêng biệt; không hỗ trợ duyệt hàng loạt không kiểm tra.

2. **Quy trình hai bước (Two-step approval):**
   - Nhấn `Tiếp tục duyệt`: Bot gửi tin nhắn xác nhận kèm nút `Xác nhận phê duyệt` và `Hủy`.
   - **Đảm bảo tính an toàn:** cú nhấp chuột phê duyệt đầu tiên không làm thay đổi trạng thái (first approval click does not mutate). Hành động vẫn giữ nguyên trạng thái `AWAITING_APPROVAL`.
   - Chỉ khi người dùng được chỉ định (`bound_user_id`) nhấn nút `Xác nhận phê duyệt`, token callback một lần (`APPROVE_CONFIRM`) mới được tiêu thụ (`consume_callback`), và trạng thái ACP chuyển thành `APPROVED`.

---

## 7. Kiểm chứng Telemetry Thật và Cập nhật Thẻ Gốc (Real Telemetry & Card Convergence)

1. **Cập nhật thẻ gốc duy nhất:**
   - `TelegramActionCardWorker` giám sát sự thay đổi trạng thái ACP và biên tập lại (edit) chính tin nhắn thẻ ban đầu, lần lượt phản ánh các trạng thái:
     - `APPROVED` -> `Đang chờ thực thi`
     - `EXECUTING` -> `Đang thực thi`
     - `VERIFYING` -> `Đang kiểm chứng`
     - `SUCCEEDED` -> `Đã kiểm chứng`
   - Trên thẻ hoàn tất (terminal state), toàn bộ nút phê duyệt/từ chối bị gỡ bỏ, chỉ còn tùy chọn xem kiểm toán và tiếp tục thảo luận.

2. **Kiểm chứng telemetry thật (real telemetry):**
   - Hành động sau khi thực thi được `ActionWorker` kiểm chứng dựa trên telemetry thật từ Prometheus/Kubernetes (như số lượng pods sẵn sàng, tỷ lệ lỗi HTTP).
   - Hệ thống không chấp nhận telemetry giả lập hay hoàn thành trạng thái mà không qua xác minh số liệu thực tế.

---

## 8. Kiểm tra Replay và Tính Bền vững At-Least-Once (Replay Protection & At-Least-Once Delivery)

1. **Bảo vệ chống Replay (Replay Protection):**
   - Nhấn lại nút `Xác nhận phê duyệt` đã tiêu thụ: Bot trả về thông báo lỗi hoặc thông báo trạng thái hiện tại; token callback không thể tái sử dụng.
   - Thao tác replay không kích hoạt lệnh thực thi lần 2 trong ACP.

2. **Cơ chế At-Least-Once Delivery:**
   - Quá trình gửi và biên tập thông điệp Telegram hoạt động theo nguyên lý phân phối ít nhất một lần (at-least-once).
   - Nếu mạng gặp sự cố hoặc Telegram trả lời lỗi tạm thời (429, 5xx), worker sẽ retry với backoff.
   - Worker sử dụng cơ chế lease lock (`claim_token` và `lease_expires_at`) để đảm bảo các worker cạnh tranh không ghi đè dữ liệu cũ (fencing) và nội dung thẻ luôn hội tụ về phiên bản khóa mới nhất (`lock_version`).

---

## 9. Quy trình Rollback An toàn (Safe Rollback Procedure)

Trong trường hợp cần ngừng tính năng phê duyệt qua Telegram hoặc khôi phục trạng thái an toàn:

1. **Thu hồi quyền phê duyệt khẩn cấp (Revoke Approvals):**
   - Đặt `TELEGRAM_ACTION_APPROVER_USER_IDS=""` trong cấu hình môi trường và khởi động lại container `aiops-its-telegram-chat-worker`:
     ```powershell
     docker compose -f infra/local/compose.yaml restart aiops-its-telegram-chat-worker
     ```
   - Mọi nỗ lực phê duyệt qua Telegram sẽ lập tức bị từ chối mà không ảnh hưởng tới dữ liệu lịch sử.

2. **Tắt hoàn toàn Telegram Worker (Disable Worker):**
   - Dừng container worker mà không làm mất dữ liệu:
     ```powershell
     docker compose -f infra/local/compose.yaml stop aiops-its-telegram-chat-worker
     ```
   - Xóa đăng ký webhook nếu cần:
     ```powershell
     uv run python -m aiops_its.apps.telegram_webhook delete
     ```

3. **Bảo toàn dữ liệu kiểm toán (Preserve Audit Trail):**
   - Tuyệt đối không xóa bảng hay rollback migration trong cơ sở dữ liệu khi có sự cố vận hành thông thường.
   - Dữ liệu `telegram_action_card`, `telegram_action_callback`, `action_request`, và `action_audit_entry` phải được giữ nguyên vẹn để phục vụ công tác điều tra và kiểm toán hệ thống.
