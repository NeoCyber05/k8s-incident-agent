# AIOps-ITS: Automated Observability, LLM RCA & Incident Dispatch

Hệ thống quan sát sự cố phân tán tự động, suy luận nguyên nhân gốc (RCA) bằng LLM có cơ sở chứng cứ từ telemetry (Prometheus, Loki), điều phối thông báo sự cố (Telegram/On-call) và hỗ trợ mô phỏng benchmark AIOpsLab.

---

## 1. Yêu cầu môi trường

- Docker & Docker Compose (v2)
- Python >= 3.11 & trình quản lý gói `uv`
- Node.js >= 18 & `pnpm`

---

## 2. Cài đặt phụ thuộc

Cài đặt môi trường Python backend và thư viện frontend:

```bash
make install
```

Hoặc thực hiện thủ công:

```bash
uv sync
pnpm --dir src/web install --dangerously-allow-all-builds
```

---

## 3. Khởi chạy toàn bộ hệ thống

Sử dụng Docker Compose để chạy toàn bộ cụm dịch vụ (Sample Service, Prometheus, Alertmanager, Loki, Alloy, Postgres, Backend API, RCA Worker, Notification Worker, Web Frontend):

```bash
make up
```

Hoặc:

```bash
docker compose -f infra/local/compose.yaml up -d --build
```

Kiểm tra trạng thái các container:

```bash
docker compose -f infra/local/compose.yaml ps
```

---

### 3.1. Tự bật ngrok cho Telegram webhook (tùy chọn)

Thêm vào `infra/local/.env` để `make up` / `docker compose up` chạy luôn tunnel ngrok và đăng ký webhook với Telegram:

```env
COMPOSE_PROFILES=its,tunnel
NGROK_AUTHTOKEN=<token từ dashboard.ngrok.com>
NGROK_DOMAIN=<static-domain>.ngrok-free.dev
TELEGRAM_WEBHOOK_URL=https://${NGROK_DOMAIN}/api/v1/telegram/webhook
TELEGRAM_WEBHOOK_SECRET=<chuỗi bí mật>
```

- `ngrok` chuyển tiếp `https://NGROK_DOMAIN` tới `aiops-its-api:8000` (inspector: http://localhost:4040).
- `telegram-webhook-setup` chạy một lần sau khi ngrok khởi động: gọi `setWebhook` với `TELEGRAM_WEBHOOK_URL` và đặt menu lệnh cho các chat trong `TELEGRAM_ALLOWED_CHAT_IDS`. Xem kết quả: `docker logs aiops-its-telegram-webhook-setup`.
- Khi đã đặt `TELEGRAM_WEBHOOK_URL`, worker chat không gọi `getUpdates` nữa. Nếu bỏ profile `tunnel`, hãy xóa `TELEGRAM_WEBHOOK_URL` và chạy `docker exec aiops-its-api python -m aiops_its.apps.telegram_webhook delete` để quay về chế độ polling.

## 4. Địa chỉ truy cập các dịch vụ

- **AIOps Web Console**: http://localhost:3000
- **Backend API Docs (Swagger)**: http://localhost:8000/docs
- **AIOpsLab Runtime Service**: http://localhost:1818
- **Prometheus Metrics (Platform)**: http://localhost:9090
- **Alertmanager (Platform)**: http://localhost:9093
- **Loki Log Gateway (Platform)**: http://localhost:3100
- **Alloy Dashboard**: http://localhost:12345
- **Sample Service**: http://localhost:8001
- **In-Cluster Prometheus Gateway**: http://localhost:32000
- **In-Cluster Alertmanager Gateway**: http://localhost:32001
- **In-Cluster Loki Gateway**: http://localhost:32002
- **Hotel Reservation Frontend Gateway**: http://localhost:32010
- **Social Network Frontend Gateway**: http://localhost:32011
- **Hotel Reservation In-Cluster Jaeger Traces**: http://localhost:32003/api/services
- **Social Network In-Cluster Jaeger Traces**: http://localhost:32004/api/services

---

## 4.1. GALA+ Graph-Augmented RCA Engine

Hệ thống hỗ trợ engine phân tích nguyên nhân gốc GALA+ (`RCA_ENGINE=gala_plus`) kết hợp đồ thị tô-pô phụ thuộc động, cục bộ hóa đa phương thức (FC-ADL, BARO, STRIX) và suy luận đồ thị có ràng buộc (giới hạn an toàn **240** giây, **80000** tokens, tự động theo dõi cho tới khi cảnh báo `resolved`).

Chi tiết cấu hình, shadow rollout và kiểm thử nghiệm thu trực tiếp xem tại [GALA+ Operations Runbook](docs/operations/gala-plus-rca.md).

## 5. Hướng dẫn chạy mô phỏng sự cố

### Cách 1: Mô phỏng Benchmark AIOpsLab qua giao diện Web (Khuyên dùng)
1. Truy cập http://localhost:3000 trên trình duyệt.
2. Bấm nút **"Mô phỏng Benchmark AIOpsLab"** trên thanh công cụ.
3. Chọn kịch bản mong muốn (Hotel Reservation, Social Network, MongoDB Cluster, Astronomy Shop).
4. Bấm **"Kích hoạt Benchmark"** để tạo sự cố và theo dõi AI Agent tự động thu thập chứng cứ, phân tích nguyên nhân gốc (RCA) và gửi cảnh báo.

### Cách 2: Kích hoạt qua dòng lệnh PowerShell
Kích hoạt lỗi tải cao trên Sample Service:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/demo-trigger-alert.ps1 -Mode high_error
```

Hoặc dùng lệnh ngắn:

```bash
make demo
```

### Cách 3: Kích hoạt trực tiếp qua API

```bash
# Mô phỏng tức thì
curl -X POST "http://localhost:8000/api/v1/demo/simulate?mode=instant"

# Mô phỏng bài toán benchmark AIOpsLab
curl -X POST "http://localhost:8000/api/v1/demo/simulate-benchmark?scenario_id=misconfig_app_hotel_res"
```

---

## 6. Đo chỉ số agent trên AIOpsLab Orchestrator

Đường này gắn AIOps-ITS agent vào vòng `get_action`/`submit` chính thức (Detection / Localization / Analysis). Không dùng Lab UI hay runtime `:1818`.

Yêu cầu: Docker Desktop đang chạy (`docker info` thành công), `kind`, `kubectl`, `helm`, Python 3.11 tại `AIOpsLab/.venv`. Không dùng `.venv` 3.14 của repo.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/bootstrap-aiopslab-kind.ps1
AIOpsLab\.venv\Scripts\python.exe -m pip install -e src/backend pytest
AIOpsLab\.venv\Scripts\python.exe scripts/run_aiopslab_benchmark.py --stub --problems misconfig_app_hotel_res-detection-1 --max-steps 4
AIOpsLab\.venv\Scripts\python.exe scripts/run_aiopslab_benchmark.py
```

Hoặc `make benchmark-aiopslab`. Kết quả: `AIOpsLab/aiopslab/data/results/latest-summary.md` (Detection Accuracy, TTD/TTL/TTA, steps, tokens). Mitigation/`exec_shell` chưa nằm trong slice này.

---

## 7. Chạy kiểm thử

Chạy toàn bộ kiểm thử hệ thống:

```bash
make test
```

Hoặc chạy riêng từng thành phần:

```bash
# Kiểm thử đơn vị backend (73 tests)
uv run pytest tests/unit -q

# Kiểm thử tích hợp backend
uv run pytest tests/integration -q

# Kiểm thử và kiểm tra kiểu dữ liệu frontend
pnpm --dir src/web test --run
pnpm --dir src/web typecheck
```

---

## 8. Dừng hệ thống

Dừng toàn bộ container:

```bash
make down
```

Hoặc:

```bash
docker compose -f infra/local/compose.yaml down
```

---

## AIOpsLab real telemetry runtime

Hotel Reservation and Social Network run through the isolated AIOpsLab runtime API and the durable `aiops-its-lab-worker`. Start `AIOpsLab/service.py` on a machine with a working kubeconfig and expose port `1818`; containers use `http://host.docker.internal:1818` by default.

- Hotel Reservation maps to `misconfig_app_hotel_res-detection-1` in namespace `test-hotel-reservation`.
- Social Network maps to `k8s_target_port-misconfig-detection-1` in namespace `test-social-network`.
- Real telemetry runs wait for Prometheus/Alertmanager ingestion and never manufacture an alert or RCA evidence.
- Scenarios labeled `Offline fixture` are test-only.

The sample service is optional. Start it only for the legacy local demo:

```bash
docker compose -f infra/local/compose.yaml --profile demo up -d --build
```

---

## 9. Chat Sessions & Phối Hợp Xử Lý Sự Cố Liên Kênh (Cross-Channel Collaboration)

Hệ thống Chat Sessions bền vững hợp nhất luồng trao đổi giữa Web Console (`/assistant` và `/alerts/{id}`) cùng kênh Telegram bot:

- **Hai loại phiên hội thoại (Two Session Kinds)**:
  - **Incident-scoped session (`INCIDENT`)**: Tự động khởi tạo đồng thời cùng `IncidentCase` khi có cảnh báo firing đầu tiên, ghim chặt với Incident ID và Primary Target. Khi toàn bộ cảnh báo liên kết hồi phục và hết 600 giây grace period (`INCIDENT_CLOSE_GRACE_SECONDS`), worker bảo trì sẽ tự động chuyển Incident và Session sang `CLOSED` (chỉ đọc, đóng vai trò biên bản kiểm toán sự cố).
  - **Ad-hoc exploration session (`ADHOC`)**: Tạo bởi người dùng qua Web Assistant (`/assistant`) hoặc lệnh Telegram (`/new`), hỗ trợ phạm vi toàn hệ thống (`SYSTEM`) hoặc ứng dụng mục tiêu (`TARGET`). Tự động chuyển sang `ARCHIVED` sau 24 giờ không có hoạt động mới, và tự động kích hoạt lại (`ACTIVE`) ngay khi có tin nhắn mới.
- **Phân nhóm Sidebar Web Console**: Phân định rõ rệt nhóm "Sự cố đang mở (Incident Sessions)" và "Hội thoại ad-hoc (Ad-hoc Sessions)".
- **Định tuyến Telegram chuẩn xác & bất biến (Deterministic Telegram Routing)**:
  - Cảnh báo gửi tới Telegram đi kèm nút inline keyboard **"Thảo luận & Xử lý"** (`callback_data="discuss:<session_id>"`).
  - Khi bấm nút, bot gửi thông điệp Force-Reply yêu cầu trả lời trực tiếp vào đúng phiên sự cố.
  - Phản hồi dạng Reply-To tới tin nhắn cảnh báo hoặc tin nhắn trợ lý được định tuyến chính xác vào đúng Incident Session tương ứng thông qua kênh liên kết (`ChatChannelBinding`).
  - Lệnh `/new` và `/reset` khởi tạo phiên ad-hoc mới cho người dùng Telegram mà vẫn bảo toàn lịch sử các phiên trước.
- **Giới hạn phạm vi & Single Actor**:
  - Web Console hiện tại hoạt động dưới định danh `web-operator`.
  - Phiên phạm vi `SYSTEM` chỉ kích hoạt công cụ khám phá/đọc (liệt kê targets, kiểm tra trạng thái sức khỏe, danh mục runbooks); các công cụ can thiệp sâu (Loki, Prometheus metrics chi tiết, Kubernetes mutations) yêu cầu phạm vi `TARGET` hoặc đề cập rõ ràng tên target.
- **Kiểm toán sự cố đã đóng (Closed Incident Audit Access)**: Truy cập `/assistant/{session_id}` để xem lại toàn bộ dòng thời gian sự kiện, phân tích RCA, và các đề xuất hành động đã thực thi. Mọi nỗ lực ghi thêm tin nhắn mới vào phiên đã đóng đều bị từ chối với lỗi `SESSION_CLOSED`.
- **Lệnh nghiệm thu PostgreSQL Concurrency**:
  ```bash
  AIOPS_TEST_POSTGRES_URL="postgresql+asyncpg://postgres:postgres@localhost:5432/aiops_its" uv run pytest tests/integration/test_chat_session_postgres.py tests/e2e/test_chat_sessions_cross_channel.py -v
  ```

---

## 10. Telegram Guided Command Center & Phê duyệt ACP (Two-Step Approval)

Trung tâm chỉ huy vận hành qua Telegram cho phép người vận hành điều hướng qua các lệnh native tiếng Việt (`/menu`, `/targets`, `/incidents`, `/pending`, `/new`), theo dõi vòng đời hành động ACP trên một thẻ thông điệp duy nhất và thực hiện quy trình phê duyệt hai bước an toàn:

- **Phê duyệt hai bước an toàn (Two-Step Approval)**:
  - Cú nhấp đầu tiên ("Tiếp tục duyệt") không làm thay đổi trạng thái ACP, chỉ mở thông điệp xác nhận.
  - Chỉ người dùng được ủy quyền trong `TELEGRAM_ACTION_APPROVER_USER_IDS` mới có thể nhấn "Xác nhận phê duyệt" để tiêu thụ token callback một lần và chuyển trạng thái sang `APPROVED`.
- **Thẻ hành động bền vững (Durable Action Card)**:
  - Một thông điệp Telegram duy nhất được cập nhật xuyên suốt vòng đời: `AWAITING_APPROVAL` -> `APPROVED` -> `EXECUTING` -> `VERIFYING` -> `SUCCEEDED` / `FAILED`.
  - Phân phối ít nhất một lần (at-least-once) với kiểm soát lease lock (`TELEGRAM_ACTION_CARD_LEASE_SECONDS`), tự động hội tụ về `lock_version` mới nhất của ACP.
- **Biến môi trường mới (New Environment Variables)**:
  - `TELEGRAM_ACTION_APPROVER_USER_IDS`: Danh sách numeric user ID Telegram được phép phê duyệt hành động (phân tách bởi dấu phẩy, phải thuộc `TELEGRAM_ALLOWED_USER_IDS`).
  - `TELEGRAM_ACTION_CARD_LEASE_SECONDS`: Thời gian gia hạn lease lock cho worker xử lý thẻ (mặc định: 60).
  - `TELEGRAM_ACTION_CARD_POLL_INTERVAL_SECONDS`: Khoảng thời gian thăm dò thẻ cần xử lý (mặc định: 1.0).
  - `TELEGRAM_ACTION_CARD_MAX_ATTEMPTS`: Số lần thử tối đa khi gửi/sửa thẻ thất bại (mặc định: 5).
  - `TELEGRAM_WORKER_METRICS_PORT`: Cổng Prometheus metrics của Telegram worker (mặc định: 9103).
- **Kiểm tra không phá hủy**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts/verify-telegram-command-center.ps1
  ```
- **Tài liệu vận hành chi tiết**: Xem [docs/operations/telegram-guided-command-center.md](docs/operations/telegram-guided-command-center.md).
