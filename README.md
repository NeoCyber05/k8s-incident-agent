# AIOps-ITS 🚦🤖
> **Automated Observability, LLM Root Cause Analysis & Incident Dispatch for Intelligent Transportation Systems**

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](#)
[![Docker](https://img.shields.io/badge/docker-compose%20v2-blue.svg)](https://docs.docker.com/)
[![Benchmark named cũ: Top-1 RCA 100%](https://img.shields.io/badge/Historical%20named%20Top--1-100%25-blue.svg)](benchmark/results/latest-offline/summary.md)
[![Alert Noise Reduction](https://img.shields.io/badge/Alert%20Noise%20Reduction-61.5%25-success.svg)](benchmark/results/latest-offline/summary.md)

---

## 🌟 Giới thiệu tổng quan

**AIOps-ITS** là nền tảng AIOps toàn diện dành cho hệ thống giao thông thông minh (ITS) và dịch vụ IT phân tán. Nền tảng kết hợp khả năng quan sát đa nguồn (Prometheus, Loki, Tempo Traces, MQTT Field Gateway), động cơ suy luận nguyên nhân gốc **GALA+ Graph-Augmented LLM**, trung tâm chỉ huy Telegram ChatOps với quy trình phê duyệt hành động hai bước (Two-Step Approval), và bộ kiểm chuẩn khoa học **ITS Scientific Benchmark Suite**.

---

## 📊 Kết quả Benchmark Khoa học (Scientific Benchmark)

**Kết quả lịch sử của suite `named` bên dưới không áp dụng cho IoT challenge mới
300 ca / 1.500 lượt hoặc topology City 7.000 thiết bị.** Chưa có kết quả đầy đủ của suite
`iot`; xem [phạm vi và bằng chứng kiểm tra hiện tại](docs/operations/iot-domain-benchmark.md).

Hệ thống cung cấp bộ đo lường và đánh giá độc lập so sánh trực tiếp **AIOps-ITS** với hai hệ thống tham chiếu trên cùng luồng cảnh báo:

👉 **[Xem toàn bộ báo cáo kết quả Benchmark chi tiết](benchmark/results/latest-offline/summary.md)** *(chạy offline trên 14 kịch bản chuẩn `named`, mô hình `gemini-2.5-flash`)*

### Bảng tóm tắt so sánh chỉ số

| Chỉ số đánh giá | Baseline (Alertmanager) | Rule Correlation (Inhibit) | AIOps-ITS (Deterministic) | AIOps-ITS (LLM Agent) |
|---|:---:|:---:|:---:|:---:|
| **Số cảnh báo phát ra** | 39 | 19 | **15** | **15** |
| **Giảm nhiễu cảnh báo** | 0.0% | 51.3% | **61.5%** | **61.5%** |
| **Top-1 RCA Accuracy** | 91.7% | 100.0% | **100.0%** | **100.0%** |
| **Top-3 RCA Accuracy** | 100.0% | 100.0% | **100.0%** | **100.0%** |
| **Root Recall (Tìm thấy gốc)** | 100.0% | 100.0% | **100.0%** | **100.0%** |
| **Đúng số incident / triệu chứng** | 54.5% | 100.0% | **100.0%** | **100.0%** |
| **MTTR trung bình** | — | — | **10.0s** | **10.0s** |
| **Tỷ lệ phục hồi thành công** | — | — | **100.0%** | **100.0%** |
| **Chi phí trung bình / ca RCA** | $0 | $0 | $0 | **$0.0105** *(~3.6k in / 3.8k out tokens)* |

### Biểu đồ trực quan hóa

| Phân tích Radar đa chiều | So sánh số lượng cảnh báo & giảm nhiễu |
|:---:|:---:|
| ![Radar Chart](benchmark/results/latest-offline/radar.png) | ![Bars Chart](benchmark/results/latest-offline/bars.png) |

> 📁 Xem thêm biểu đồ nhiệt phân tích theo nhóm lỗi tại [benchmark/results/latest-offline/heatmap.png](benchmark/results/latest-offline/heatmap.png) và tập tin dữ liệu thô [results.json](benchmark/results/latest-offline/results.json).

---

## ⚡ Tính năng cốt lõi

1. **GALA+ Graph-Augmented RCA Engine**:
   - Kết hợp đồ thị tô-pô phụ thuộc động, cục bộ hóa lỗi đa phương thức (FC-ADL, BARO, STRIX) và suy luận LLM có ràng buộc an toàn (timeout 240s, budget token rõ ràng).
   - Truy vết sự cố ngược dòng (Upstream RCA / Patient-0) từ tủ điều khiển, switch mạng đến camera & cảm biến hiện trường.

2. **ITS Field Hardware Gateway & Digital Twin**:
   - Kết nối trực tiếp phần cứng thực nghiệm qua MQTT & RTSP probe (ESP32/STM32 tủ CB-LAB-01, camera VDT, bộ điều khiển tín hiệu đèn giao thông).
   - Chế độ Digital Twin chạy song song mô phỏng và phần cứng thực để đối chiếu sai khác.

3. **Telegram Guided Command Center & ChatOps liên kênh**:
   - Tương tác qua bot Telegram tiếng Việt (`/menu`, `/targets`, `/incidents`, `/pending`).
   - Thẻ hành động bền vững (Durable Action Card) với cơ chế phê duyệt 2 bước an toàn (Two-Step Approval) trước khi kích hoạt hành động can thiệp (Reset PoE, cô lập mạng, khởi động lại dịch vụ).
   - Đồng bộ thời gian thực giữa Web Console và Telegram qua Incident-scoped session.

---

## 🚀 Khởi động nhanh (Quick Start)

### Yêu cầu tiên quyết
- Docker & Docker Compose v2
- Python >= 3.11 và trình quản lý gói [uv](https://docs.astral.sh/uv/)
- Node.js >= 18 và `pnpm`

### 1. Cài đặt môi trường
```bash
make install
# Hoặc: uv sync && pnpm --dir src/web install --dangerously-allow-all-builds
```

### 2. Khởi chạy toàn bộ hệ thống
```bash
make up
# Hoặc: docker compose -f infra/local/compose.yaml up -d --build
```

### 3. Cổng dịch vụ chính

| Dịch vụ | URL truy cập | Mô tả |
|---|---|---|
| **AIOps Web Console** | http://localhost:3000 | Giao diện điều hành sự cố, Live Map & Chat Assistant |
| **Backend API Docs** | http://localhost:8000/docs | FastAPI Swagger UI |
| **Prometheus** | http://localhost:9090 | Metrics & alerting rules |
| **Alertmanager** | http://localhost:9093 | Quản lý và gom nhóm cảnh báo |
| **Loki Gateway** | http://localhost:3100 | Log streaming & LogQL |
| **Grafana Tempo / Jaeger**| http://localhost:32003 | Distributed Traces |

---

## 🧪 Chạy Benchmark & Kiểm thử

### Chạy Benchmark ITS
```bash
# Chạy suite smoke kiểm tra nhanh (không cần Docker)
uv run python scripts/run_its_benchmark.py --suite smoke

# Chạy full offline benchmark (3 lần lặp)
make benchmark-its

# IoT challenge: 300 kịch bản khác nhau × 5 seed = 1.500 lượt offline
make benchmark-iot
# Hoặc: uv run python scripts/run_its_benchmark.py --suite iot
# Mặc định City: 5.000 camera + 2.000 thiết bị khác; cùng inventory bản đồ ITS.
# Fixture nhỏ: thêm --fleet-profile small; stress: thêm --fleet-profile stress.
uv run python scripts/verify_iot_fleet.py --profile city

# Chạy benchmark với LLM agent thật
uv run python scripts/run_its_benchmark.py --llm --suite named
```

Suite `iot` có 150 ca hard, 90 medium và 60 ca đối chứng, bao phủ camera giao thông,
camera giám sát, tủ điều khiển đèn, VMS và cảm biến môi trường. Điểm RCA tại quyết định
đầu tiên được tách khỏi điểm sau hội tụ; chỉ chấm các lỗi đã xảy ra ở thời điểm đó.
Đây là replay mô phỏng, chưa phải kết quả thiết bị thật. Xem
[phạm vi, giả định và cách cập nhật inventory đã lưu](docs/operations/iot-domain-benchmark.md).

### Chạy kiểm thử tự động
```bash
# Toàn bộ test suite
make test

# Unit tests Backend & Benchmark suite
uv run pytest tests/unit -q
uv run pytest tests/unit/benchmarks -q

# Frontend tests & Typecheck
pnpm --dir src/web test --run
pnpm --dir src/web typecheck
```

---

## 🛑 Dừng hệ thống
```bash
make down
# Hoặc: docker compose -f infra/local/compose.yaml down
```

---

## 📖 Tài liệu liên quan
- [Runbook Diễn Tập & Trình Diễn Mô Phỏng Sự Cố (Company Simulation Demo)](docs/operations/company-demo.md)
- [Báo cáo chi tiết Benchmark ITS](benchmark/results/latest-offline/summary.md)
- [GALA+ Operations Runbook](docs/operations/gala-plus-rca.md)
- [Telegram Guided Command Center Runbook](docs/operations/telegram-guided-command-center.md)
