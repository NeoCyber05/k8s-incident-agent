# AIOps-ITS 🚦🤖
> **Automated Observability, LLM Root Cause Analysis & Incident Dispatch for Intelligent Transportation Systems**

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/docker-compose%20v2-blue.svg)](https://docs.docker.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](#)

---

## 🌟 Giới thiệu tổng quan

**AIOps-ITS** là nền tảng AIOps cho Hệ thống Giao thông Thông minh (ITS) và microservices phân tán. Tích hợp giám sát đa nguồn (Prometheus, Loki, Tempo, MQTT), động cơ suy luận nguyên nhân gốc **GALA+ (Graph + LLM)**, ChatOps Telegram phê duyệt an toàn và bộ benchmark kiểm chuẩn.

---

## ⚡ Tính năng cốt lõi

- **GALA+ RCA Engine**: Định vị nguyên nhân gốc (Patient-0), suy luận đồ thị & LLM, giảm 61.5% cảnh báo nhiễu.
- **ITS Field Gateway & Digital Twin**: Thu thập telemetry cảm biến, camera và tủ đèn giao thông qua MQTT & RTSP.
- **Telegram ChatOps**: Điều phối sự cố, tra cứu mục tiêu và thẻ phê duyệt hành động 2 bước an toàn.
- **Full Observability Stack**: Tích hợp sẵn Prometheus, Alertmanager, Loki, Grafana Tempo và Alloy.

---

## 🚀 Khởi động nhanh (Quick Start)

### 0. Yêu cầu
- Docker Desktop (Compose v2), [uv](https://docs.astral.sh/uv/), Node.js + pnpm.
- Chỉ cho Benchmark AIOpsLab: `kind`, `kubectl`, `helm` trên PATH và `AIOpsLab/.venv`.

### 1. Cài đặt dependencies & cấu hình
```bash
make install                 # = uv sync + pnpm install cho src/web
cp .env.example .env         # biến môi trường cho script chạy trên host (benchmark, CLI)
```
Compose đọc biến từ `infra/local/.env` (gitignored, tùy chọn). Nên đặt sẵn profile ở đó để khỏi gõ `--profile` mỗi lần:
```bash
echo "COMPOSE_PROFILES=its" >> infra/local/.env    # thêm ,tunnel nếu dùng Telegram webhook qua ngrok
```

### 2. Khởi chạy hệ thống
```bash
docker compose -f infra/local/compose.yaml --profile its up -d --build
```
Lệnh này chạy nền tảng lõi (API, Web, workers, MongoDB, observability) **và** simulator thiết bị ITS (`its-simulator`, cổng 9105/9106).

> ⚠️ **Thiếu `--profile its` (hoặc `COMPOSE_PROFILES=its`) thì không có simulator**: Live Map không có telemetry, kịch bản IoT trong trang Mô phỏng và Benchmark ITS đều fail ở bước kiểm tra `simulator unreachable at http://localhost:9106/healthz`.

Các profile tùy chọn:

| Profile | Bật thêm | Khi nào cần |
|---|---|---|
| `its` | `its-simulator` | Mô phỏng ITS/IoT, Live Map, Benchmark ITS |
| `lab` | `aiopslab-runtime` | Kịch bản Cloud (AIOpsLab), Benchmark AIOpsLab — cần kind (xem bên dưới) |
| `field` | `mosquitto`, `its-field-gateway` | Tủ kỹ thuật/ESP32 thật — cần `.env.field` (xem `.env.field.example`) |
| `smart-alerting` | `its-smart-alert-worker` | Smart alerting dự báo/seasonal |
| `tunnel` | `ngrok` + đăng ký Telegram webhook | Telegram ChatOps — cần `NGROK_AUTHTOKEN`, `NGROK_DOMAIN` trong `infra/local/.env` |
| `demo` | `sample-service` (:8001) | `make demo` |

Kiểm tra stack:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/verify-stack.ps1
```
(Các dòng Sample Service / AIOpsLab Runtime báo FAIL là bình thường nếu không bật profile `demo` / `lab`.)

### 3. Cấu hình LLM (bắt buộc cho RCA & Trợ lý AI)
1. Mở http://localhost:3000/settings/ai → **Thêm provider** (Gemini / OpenRouter / Custom Gateway), nhập API key → **Kiểm tra kết nối**.
2. Trong **Model theo chức năng**, gán profile vừa tạo cho **Mặc định** — RCA và Agent kế thừa từ Mặc định.

> Nếu chỉ gán cho Trợ lý AI, RCA vẫn dùng cấu hình legacy và báo `Missing ... API key`. Kiểm tra nhanh:
> ```bash
> curl -s localhost:8000/api/v1/llm/bindings    # rca/agent phải trỏ tới connection vừa tạo
> ```

Chi tiết: [docs/operations/ai-connections.md](docs/operations/ai-connections.md).

### 4. Dừng hệ thống
```bash
docker compose -f infra/local/compose.yaml --profile its --profile lab down
```
Thêm `-v` nếu muốn xóa luôn dữ liệu (MongoDB, Prometheus…) — **không thể hoàn tác**.

---

## 🌐 Cổng dịch vụ

| Dịch vụ | URL | Chức năng |
|---|---|---|
| **AIOps Web Console** | http://localhost:3000 | Giao diện điều hành sự cố & Live Map (bản build, không hot-reload) |
| **Backend API Docs** | http://localhost:8000/docs | Swagger UI API |
| **ITS Simulator** | http://localhost:9106/scenarios | Control API của simulator (profile `its`) |
| **Prometheus** | http://localhost:9090 | Metrics & alerting rules |
| **Alertmanager** | http://localhost:9093 | Quản lý cảnh báo |
| **Loki Gateway** | http://localhost:3100 | Log streaming & LogQL |
| **Grafana Tempo** | http://localhost:3200 | Distributed tracing |
| **AIOpsLab Runtime** | http://localhost:1818/runtime/readiness | Runtime Lab (profile `lab`) |

Phát triển frontend có hot-reload: `pnpm --dir src/web exec vite --port 5179` (proxy `/api` → `localhost:8000`). Muốn :3000 nhận thay đổi UI thì build lại: `docker compose -f infra/local/compose.yaml up -d --build aiops-its-web`.

---

## 🎬 Mô phỏng sự cố

### Cách 1 — Giao diện (trang **Mô phỏng**, http://localhost:3000/lab)

| Suite | Điều kiện | Kịch bản |
|---|---|---|
| **ITS Demo** (`iot-demo`) | profile `its` + LLM đã cấu hình | `power_ups_cascade`, `uplink_isolation`, `camera_stream_hang`, `water_level_rise`, `sensor_sample_stuck`, `collector_gap`, `thermal_forecast_prevention`, `ups_forecast_prevention` |
| **AIOpsLab** (`aiopslab`) | profile `lab` + kind cluster | `misconfig_app_hotel_res`, `k8s_target_port_misconfig`, `revoke_auth_mongodb`, `astronomy_shop_high_cpu`, `pod_failure_hotel_res` |

Chọn kịch bản → Chạy. Hệ thống tiêm lỗi, chờ cảnh báo → sự cố → RCA rồi khôi phục.

### Cách 2 — Điều khiển trực tiếp simulator ITS
```powershell
./scripts/its-scenario.ps1 -List                   # danh sách kịch bản
./scripts/its-scenario.ps1 -Scenario power_fail    # tiêm lỗi
./scripts/its-scenario.ps1 -State                  # trạng thái thiết bị
./scripts/its-scenario.ps1 -Recover                # khôi phục
./scripts/its-scenario.ps1 -Device CAM-02 -Action reset_poe_port
```
Kịch bản simulator: `power_fail`, `lens_degrade`, `overheat`, `camera_fail`, `uplink_cut`, `out_of_order`, `flapping`, `collector_down`, `vms_pixel_fault`, `road_fog`, `signal_controller_fault`, `cabinet_power_maidich`, `ups_drain`, `rtsp_hang`, `water_level_rise`, `sensor_sample_stuck`, `thermal_forecast`.

Không có PowerShell: `curl -s localhost:9106/scenarios` để xem danh sách.

### Cách 3 — Diễn tập từ CLI (có kiểm soát)
```bash
# Preflight (chỉ đọc): in manifest thay đổi + SHA-256
uv run python scripts/rehearse_company_demo.py --suite iot-demo --scenario power_ups_cascade
# Thực thi: phải truyền đúng digest vừa in
uv run python scripts/rehearse_company_demo.py --suite iot-demo --scenario power_ups_cascade \
  --execute --approved-manifest-sha256 <digest>
```

### Khác
```bash
make demo                                          # sample service high_error → Alert → RCA → Telegram (profile demo)
uv run python scripts/lab_fault.py hang CAM-LAB-02     # phần cứng thật (profile field)
uv run python scripts/lab_fault.py recover CAM-LAB-02
```

---

## 🧪 Benchmark & Kiểm thử

```bash
make test                        # unit + integration + e2e + frontend (vitest + typecheck)
make test-unit                   # chỉ unit
make test-web                    # chỉ frontend
make mongo-up && make test-mongo # test cần MongoDB thật
```

### Benchmark 1 — ITS (live)

**Điều kiện** (script tự kiểm tra; thiếu sẽ thoát mã `2` và không ghi báo cáo):
- `http://localhost:9106/healthz` — simulator (profile `its`)
- `http://localhost:8000/health/live` — backend
- `http://localhost:9093/-/healthy` — Alertmanager
- LLM đã cấu hình (mục 3) để RCA ra kết luận.

```bash
make benchmark-its-smoke         # nhanh, 6 case
make benchmark-its               # suite named đầy đủ

# Tùy chọn
uv run python scripts/run_its_benchmark.py --scenarios power_fail uplink_cut --repeats 3
uv run python scripts/run_its_benchmark.py --category timing negative --repeats 5
uv run python scripts/run_its_benchmark.py --mode hardware --hardware-cases rtsp_hang grid_loss --dry-run
```
Báo cáo ghi vào `benchmark/results/`.

### Benchmark 2 — ITS Smart Alerting & IoT telemetry
```bash
# Replay thuật toán (không cần stack)
uv run python scripts/run_its_smart_alerting_benchmark.py --mode replay --seed 7 23 101
# Live (cần stack + profile smart-alerting)
uv run python scripts/run_its_smart_alerting_benchmark.py --mode live

# IoT telemetry 7.000 thiết bị (simulator + exporter in-process)
uv run python scripts/run_iot_7000_telemetry_benchmark.py
uv run python scripts/verify_iot_fleet.py --profile city
```

### Benchmark 3 — AIOpsLab (Hotel Reservation & Social Network)

**Điều kiện**: `kind`, `kubectl`, `helm` trên PATH; `AIOpsLab/.venv` đã cài; Docker Desktop đủ RAM cho cluster.

```powershell
# Bootstrap kind + observation plane + kubeconfig container + bật aiopslab-runtime
powershell -ExecutionPolicy Bypass -File scripts/start-aiops-its.ps1     # = make up
```
Nếu kind và `infra/local/kubeconfig.container` đã sẵn sàng, chỉ cần bật runtime:
```bash
docker compose -f infra/local/compose.yaml --profile lab up -d --build aiopslab-runtime
curl -s localhost:1818/runtime/readiness       # phải trả 200 trước khi chạy
```
Chạy benchmark:
```bash
# Hotel Reservation (detection, localization, analysis)
make benchmark-aiopslab

# Social Network
AIOpsLab\.venv\Scripts\python.exe scripts/run_aiopslab_benchmark.py --problems scale_pod_zero_social_net-detection-1 scale_pod_zero_social_net-localization-1 scale_pod_zero_social_net-analysis-1
```
Tắt Lab: `docker compose -f infra/local/compose.yaml --profile lab stop aiopslab-runtime`.

**Trang Mục tiêu báo "AIOpsLab runtime: Không kết nối được" / "Cụm Kubernetes: Chưa sẵn sàng":**
```bash
docker ps -a --filter name=kind                 # kind-control-plane "Exited" (thường do thiếu RAM/Docker restart)?
docker start kind-control-plane kind-worker && kubectl get nodes
docker port kind-control-plane 6443             # port phải khớp `server:` trong infra/local/kubeconfig.container
docker logs aiops-its-aiopslab-runtime --tail 30   # crash do config/code lệch → build lại image:
docker compose -f infra/local/compose.yaml --profile lab up -d --build aiopslab-runtime
```
Port lệch thì chạy lại `scripts/start-aiops-its.ps1` để sinh lại kubeconfig.

---

## 📖 Tài liệu liên quan

- [Runbook Diễn Tập Mô Phỏng Sự Cố](docs/operations/company-demo.md)
- [GALA+ Operations Runbook](docs/operations/gala-plus-rca.md)
- [Telegram Command Center Runbook](docs/operations/telegram-guided-command-center.md)
- [Kết nối & model AI](docs/operations/ai-connections.md)
- [ITS Field Lab (phần cứng thật)](docs/operations/its-field-lab.md)
- [ITS Smart Alerting](docs/operations/its-smart-alerting.md)
