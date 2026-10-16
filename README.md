# AIOps-ITS

**Nền tảng AIOps cho Hệ thống Giao thông Thông minh: giám sát hợp nhất, phân tích nguyên nhân gốc bằng LLM và điều phối xử lý sự cố có kiểm soát.**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-Vite-61DAFB?logo=react&logoColor=black)
![MongoDB](https://img.shields.io/badge/MongoDB-47A248?logo=mongodb&logoColor=white)
![Docker Compose](https://img.shields.io/badge/Docker-Compose%20v2-2496ED?logo=docker&logoColor=white)

---

## Mục lục

- [Tổng quan](#tổng-quan)
- [Tính năng chính](#tính-năng-chính)
- [Kiến trúc](#kiến-trúc)
- [Công nghệ](#công-nghệ)
- [Cấu trúc thư mục](#cấu-trúc-thư-mục)
- [Bắt đầu](#bắt-đầu)
- [Mô phỏng sự cố](#mô-phỏng-sự-cố)

---

## Tổng quan

AIOps-ITS hợp nhất tín hiệu từ thiết bị hiện trường ITS (camera, cảm biến, tủ kỹ thuật, bộ điều khiển tín hiệu) và từ hạ tầng microservices vào một luồng xử lý sự cố duy nhất:

1. **Phát hiện**: cảnh báo từ Prometheus/Alertmanager và smart alerting dự báo được gom thành sự cố.
2. **Điều tra**: engine **GALA+** kết hợp đồ thị phụ thuộc với LLM để kiểm chứng giả thuyết trên metrics, logs và traces, rồi đưa ra kết luận kèm chứng cứ và độ tin cậy.
3. **Phối hợp**: kỹ sư trao đổi với Agent ngay trong workspace sự cố hoặc qua Telegram. Mọi hành động khắc phục đều cần phê duyệt trước khi thực thi.

## Tính năng chính

| Năng lực | Mô tả |
|---|---|
| **GALA+ RCA** | Định vị nguyên nhân gốc (patient-zero) bằng suy luận đồ thị và LLM, điều tra đa giả thuyết song song, trích dẫn chứng cứ có kiểm chứng. |
| **Workspace điều tra** | Sơ đồ điều tra trực quan, báo cáo RCA và trao đổi với Agent trên cùng một màn hình. |
| **ITS Field Gateway** | Thu thập telemetry thiết bị qua MQTT và RTSP, bản đồ vận hành và kho thiết bị theo vị trí. |
| **Smart Alerting** | Cảnh báo dự báo và theo mùa vụ, giảm cảnh báo nhiễu trước khi tạo sự cố. |
| **Hành động có kiểm soát** | Đề xuất khắc phục kèm điều kiện tiên quyết, phê duyệt hai bước và kiểm chứng sau thực thi. |
| **Telegram ChatOps** | Nhận sự cố, tra cứu mục tiêu và phê duyệt hành động trực tiếp từ Telegram. |
| **Quan sát đầy đủ** | Tích hợp sẵn Prometheus, Alertmanager, Loki, Grafana Tempo và Alloy. |

## Kiến trúc

```mermaid
flowchart LR
    subgraph Sources[Nguồn tín hiệu]
        F[Thiết bị ITS<br/>MQTT / RTSP]
        K[Microservices<br/>Kubernetes]
    end
    subgraph Obs[Quan sát]
        P[Prometheus<br/>Alertmanager]
        L[Loki]
        T[Tempo]
    end
    subgraph Core[AIOps-ITS]
        A[Alert & Incident<br/>Correlation]
        G[GALA+ RCA<br/>LangGraph + LLM]
        C[Incident Assistant]
        X[Controlled Actions]
    end
    F --> P
    K --> P & L & T
    P --> A --> G --> C
    L & T --> G
    C --> X
    C <--> W[Web Console]
    C <--> TG[Telegram]
```

## Công nghệ

| Lớp | Thành phần |
|---|---|
| Backend | Python, FastAPI, Pydantic, LangGraph, LiteLLM |
| Dữ liệu | MongoDB |
| Frontend | React, TypeScript, Vite, TanStack Query, React Flow, Leaflet |
| Quan sát | Prometheus, Alertmanager, Loki, Grafana Tempo, Alloy |
| Hiện trường | MQTT (Mosquitto), firmware ESP32 và STM32 |
| Hạ tầng | Docker Compose, kind (Kubernetes), Helm |

## Cấu trúc thư mục

```text
.
├── src/
│   ├── backend/        # API, workers, GALA+ RCA, agent, chat sessions
│   ├── web/            # Web console (React + Vite)
│   └── sample_service/ # Dịch vụ mẫu để diễn tập sự cố
├── firmware/           # Firmware thiết bị hiện trường (ESP32, STM32)
├── infra/              # Docker Compose, cấu hình quan sát, AIOpsLab
├── config/             # Cấu hình lab, Prometheus, chính sách hành động
├── skills/             # Kỹ năng điều tra và khắc phục cho Agent
├── scripts/            # Khởi chạy, kiểm tra stack, kịch bản sự cố
├── docs/               # Runbook và tài liệu vận hành
└── tests/              # Unit, integration, contract, e2e
```

---

## Bắt đầu

### Yêu cầu

- Docker Desktop (Compose v2), [uv](https://docs.astral.sh/uv/), Node.js và pnpm.
- Kịch bản AIOpsLab cần thêm `kind`, `kubectl`, `helm` trên PATH và `AIOpsLab/.venv`.

### 1. Cài đặt

```bash
make install            # uv sync + pnpm install cho src/web
cp .env.example .env    # biến môi trường cho script chạy trên host
```

Compose đọc biến từ `infra/local/.env` (không commit). Đặt sẵn profile để không phải truyền `--profile` mỗi lần:

```bash
echo "COMPOSE_PROFILES=its" >> infra/local/.env
```

### 2. Khởi chạy

```bash
docker compose -f infra/local/compose.yaml --profile its up -d --build
```

Lệnh trên chạy nền tảng lõi (API, Web, workers, MongoDB, observability) cùng simulator thiết bị ITS. Web console có tại http://localhost:3000.

> [!IMPORTANT]
> Thiếu profile `its` thì không có simulator: bản đồ không có telemetry và các kịch bản IoT báo lỗi `simulator unreachable`.

| Profile | Bật thêm | Dùng khi |
|---|---|---|
| `its` | `its-simulator` | Mô phỏng ITS/IoT, bản đồ vận hành |
| `lab` | `aiopslab-runtime` | Kịch bản Cloud trên AIOpsLab (cần kind) |
| `field` | `mosquitto`, `its-field-gateway` | Tủ kỹ thuật và ESP32 thật (cần `.env.field`) |
| `smart-alerting` | `its-smart-alert-worker` | Cảnh báo dự báo và theo mùa vụ |
| `tunnel` | `ngrok` | Telegram webhook (cần `NGROK_AUTHTOKEN`, `NGROK_DOMAIN`) |
| `demo` | `sample-service` | `make demo` |

Kiểm tra stack:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/verify-stack.ps1
```

### 3. Cấu hình LLM

RCA và Trợ lý AI cần ít nhất một kết nối LLM.

1. Mở http://localhost:3000/settings/ai, chọn **Thêm provider** (Gemini, OpenRouter hoặc Custom Gateway), nhập API key rồi **Kiểm tra kết nối**.
2. Trong **Model theo chức năng**, gán kết nối vừa tạo cho **Mặc định**. RCA và Agent kế thừa từ mục này.

Chi tiết: [docs/operations/ai-connections.md](docs/operations/ai-connections.md).

### 4. Dừng hệ thống

```bash
docker compose -f infra/local/compose.yaml --profile its --profile lab down
```

> [!WARNING]
> Thêm `-v` sẽ xoá toàn bộ dữ liệu (MongoDB, Prometheus…) và không thể hoàn tác.

---

## Mô phỏng sự cố

### Từ giao diện

Mở trang **Mô phỏng** (http://localhost:3000/lab), chọn kịch bản và chạy. Hệ thống tiêm lỗi, chờ cảnh báo, tạo sự cố, chạy RCA rồi khôi phục.

| Suite | Điều kiện | Kịch bản |
|---|---|---|
| **ITS Demo** | profile `its`, đã cấu hình LLM | `power_ups_cascade`, `uplink_isolation`, `camera_stream_hang`, `water_level_rise`, `sensor_sample_stuck`, `collector_gap`, `thermal_forecast_prevention`, `ups_forecast_prevention` |
| **AIOpsLab** | profile `lab`, kind cluster | `misconfig_app_hotel_res`, `k8s_target_port_misconfig`, `revoke_auth_mongodb`, `astronomy_shop_high_cpu`, `pod_failure_hotel_res` |

### Điều khiển simulator trực tiếp

```powershell
./scripts/its-scenario.ps1 -List                   # danh sách kịch bản
./scripts/its-scenario.ps1 -Scenario power_fail    # tiêm lỗi
./scripts/its-scenario.ps1 -State                  # trạng thái thiết bị
./scripts/its-scenario.ps1 -Recover                # khôi phục
```

Không dùng PowerShell: `curl -s localhost:9106/scenarios`.

### Diễn tập có kiểm soát từ CLI

```bash
# Preflight (chỉ đọc): in manifest thay đổi kèm SHA-256
uv run python scripts/rehearse_company_demo.py --suite iot-demo --scenario power_ups_cascade

# Thực thi: bắt buộc truyền đúng digest vừa in
uv run python scripts/rehearse_company_demo.py --suite iot-demo --scenario power_ups_cascade \
  --execute --approved-manifest-sha256 <digest>
```

Quy trình chi tiết: [docs/operations/company-demo.md](docs/operations/company-demo.md).
