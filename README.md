# AIOps-ITS 🚦🤖
> **Automated Observability, LLM Root Cause Analysis & Incident Dispatch for Intelligent Transportation Systems**

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/docker-compose%20v2-blue.svg)](https://docs.docker.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](#)
[![Alert Noise Reduction](https://img.shields.io/badge/Noise%20Reduction-61.5%25-success.svg)](benchmark/results/latest-offline/summary.md)
[![IoT benchmark](https://img.shields.io/badge/IoT%20benchmark-synthetic%20replay-blue.svg)](docs/operations/iot-domain-benchmark.md)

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

### 1. Cài đặt dependencies
```bash
uv sync
pnpm --dir src/web install --dangerously-allow-all-builds
```

### 2. Khởi chạy hệ thống
```bash
docker compose -f infra/local/compose.yaml up -d --build
```
Lệnh này chạy nền tảng lõi (API, Web, workers, MongoDB, observability). Mô phỏng ITS/IoT hoạt động bình thường. Runtime AIOpsLab (`aiopslab-runtime`) nằm sau profile `lab` nên **không** được khởi chạy; khi đó kịch bản Cloud (AIOpsLab) trong Mô phỏng và trang Mục tiêu vận hành sẽ báo runtime không khả dụng — xem mục [Benchmark](#-benchmark--kiểm-thử).

### 3. Dừng hệ thống
```bash
docker compose -f infra/local/compose.yaml --profile lab down
```

---

## 🌐 Cổng dịch vụ

| Dịch vụ | URL | Chức năng |
|---|---|---|
| **AIOps Web Console** | http://localhost:3000 | Giao diện điều hành sự cố & Live Map |
| **Backend API Docs** | http://localhost:8000/docs | Swagger UI API |
| **Prometheus** | http://localhost:9090 | Metrics & alerting rules |
| **Alertmanager** | http://localhost:9093 | Quản lý cảnh báo |
| **Loki Gateway** | http://localhost:3100 | Log streaming & LogQL |
| **Grafana Tempo** | http://localhost:3200 | Distributed tracing |

---

## 🧪 Benchmark & Kiểm thử

```bash
# Kiểm thử tự động
make test
```

### Benchmark 1 — AIOpsLab (Hotel Reservation & Social Network)

Cần kind cluster và Lab runtime. Khởi động Lab (bootstrap kind, observation plane, kubeconfig cho container, rồi bật `aiopslab-runtime`):
```powershell
powershell -ExecutionPolicy Bypass -File scripts/start-aiops-its.ps1
```
Nếu kind và `infra/local/kubeconfig.container` đã sẵn sàng, chỉ cần bật riêng runtime:
```bash
docker compose -f infra/local/compose.yaml up -d --build aiopslab-runtime
```
Chạy benchmark:
```bash
# Hotel Reservation (mặc định: detection, localization, analysis)
make benchmark-aiopslab

# Social Network
AIOpsLab\.venv\Scripts\python.exe scripts/run_aiopslab_benchmark.py --problems scale_pod_zero_social_net-detection-1 scale_pod_zero_social_net-localization-1 scale_pod_zero_social_net-analysis-1
```
Tắt Lab: `docker compose -f infra/local/compose.yaml --profile lab stop aiopslab-runtime`.

### Benchmark 2 — ITS (offline, không cần Lab)

```bash
# Smoke benchmark
make benchmark-its-smoke

# Full benchmark
make benchmark-its

# IoT challenge: 300 ca, mỗi ca một lượt; --repeats là tùy chọn
make benchmark-iot
```

### Kết quả lịch sử ITS named (06/10/2026, bộ chấm v1)

Replay offline 14 ca, 12 ca chấm định vị node và 2 ca chấm phục hồi.
Các điểm dưới đây dùng ranking sau hội tụ; không đại diện cho challenge IoT
300 ca, RCA đầy đủ hay pipeline live. Bộ chấm v2 tách phát hiện đúng lỗi khỏi
có sự kiện và chấm quyết định đầu; xem [định nghĩa](docs/operations/iot-domain-benchmark.md).

| Chỉ số | Baseline | Rule Correlation | AIOps-ITS |
|---|:---:|:---:|:---:|
| **Số cảnh báo** | 39 | 19 | **15** |
| **Giảm nhiễu** | 0.0% | 51.3% | **61.5%** |
| **Top-1 định vị node sau hội tụ** | 91.7% | 100.0% | **100.0%** |
| **MTTR trung bình** | — | — | **10.0s** |
| **Phục hồi thành công** | — | — | **100.0%** |

---

## 📖 Tài liệu liên quan

- [Runbook Diễn Tập Mô Phỏng Sự Cố](docs/operations/company-demo.md)
- [GALA+ Operations Runbook](docs/operations/gala-plus-rca.md)
- [Telegram Command Center Runbook](docs/operations/telegram-guided-command-center.md)
- [Báo cáo Benchmark chi tiết](benchmark/results/latest-offline/summary.md)
