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

## 4. Địa chỉ truy cập các dịch vụ

- **AIOps Web Console**: http://localhost:3000
- **Backend API Docs (Swagger)**: http://localhost:8000/docs
- **Prometheus Metrics**: http://localhost:9090
- **Alertmanager**: http://localhost:9093
- **Loki Log Gateway**: http://localhost:3100
- **Alloy Dashboard**: http://localhost:12345
- **Sample Service**: http://localhost:8001

---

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

Đường này gắn VietOps agent vào vòng `get_action`/`submit` chính thức (Detection / Localization / Analysis). Không dùng Lab UI hay runtime `:1818`.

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
