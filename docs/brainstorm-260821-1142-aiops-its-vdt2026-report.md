# AIOps ITS Platform — Brainstorm Report (VDT 2026 Phase 2)

> Generated: 2026-08-21 | Context: Viettel Digital Talent 2026, Phase 2, final-year students, 3 months

## 1. Project Identity

**Project name**: aiops-its — AIOps Platform for Intelligent Transport Systems

**Tagline**: "Từ hàng trăm alert → 1 incident có nguyên nhân, có giải pháp, có dự báo"

**Elevator pitch**: Platform AIOps 2 module (IT generic + ITS custom) giám sát hạ tầng giao thông thông minh — tự phát hiện bất thường, gom context xung quanh sự kiện, gọi AI phân tích root cause, DỰ BÁO sự cố trước khi xảy ra, và hiển thị trên bản đồ real-time với ChatOps interface.

## 2. Problem Statement

Đội vận hành ITS Viettel quản lý hàng ngàn thiết bị trường (camera RTSP, IoT sensor MQTT, tủ điều khiển HTTP). Pain points:

1. **Alert fatigue** — quá nhiều cảnh báo riêng lẻ, SRE bỏ sót alert thật
2. **Chậm phát hiện** — camera offline chỉ biết khi cần xem lại → mất dữ liệu
3. **Không context** — alert đơn thuần, SRE phải tự tìm nguyên nhân (MTTD ~30 phút)
4. **Không dự báo** — chỉ reactive (lỗi rồi mới biết), không predictive
5. **Tool IT generic** — Zabbix/Nagios không hiểu domain ITS (intersection, corridor, cabinet)

## 3. Solution: 3 Điểm Nhấn Innovation + Creativity

### 3.1 Predictive Intelligence (Nâng Innovation 7→8.5)

**Không chỉ reactive (lỗi → alert) mà PREDICTIVE (trend → cảnh báo TRƯỚC khi lỗi).**

| Feature | Cách hoạt động | Demo scenario |
|---|---|---|
| **Trend-based prediction** | Time-series cabinet temp trending +2°C/ngày → "Cabinet CB-03 sẽ quá nhiệt trong 3 ngày" | Simulator tăng temp từ từ → system cảnh báo 72h trước |
| **Health score decay** | Camera health score giảm 15%/tuần (bitrate dropping) → "Lens degradation, schedule cleaning" | Simulator giảm bitrate dần → predictive alert |
| **Seasonal pattern** | Cùng giờ cao điểm hàng ngày, sensor X hay mất heartbeat → "Sensor X unreliable 7-9 AM, check power" | Replay 7 ngày data → pattern detected |
| **Maintenance window** | Dựa trên MTBF device class → "Camera model A trung bình 180 ngày, CAM-05 đã 165 ngày → lên lịch kiểm tra" | Dashboard hiện countdown maintenance |

**Implementation (đơn giản cho sinh viên):**

```
Health Score per device = weighted_average(
  availability_7d,        // % uptime 7 ngày qua
  response_time_trend,    // xu hướng latency (tăng = xấu)
  error_rate_trend,       // xu hướng lỗi
  env_condition,          // nhiệt độ, độ ẩm cabinet
  age_factor              // tuổi thiết bị vs MTBF trung bình
)

Khi score < threshold HOẶC trend giảm > X%/ngày:
  → Predictive alert + AI giải thích tại sao
```

Không cần ML phức tạp — linear regression trên sliding window 7 ngày đủ cho demo. AI (Ollama) diễn giải trend thành ngôn ngữ tự nhiên.

### 3.2 Map-Based Visualization + ChatOps (Nâng Creativity 6.5→8.5)

**Thay vì dashboard bảng biểu truyền thống → bản đồ real-time + Telegram bot.**

#### Map Visualization (Leaflet.js — free, nhẹ)

```
┌──────────────────────────────────────────────────────┐
│  aiops-its — Live Infrastructure Map                    │
│                                                       │
│  [Bản đồ Hà Nội]                                     │
│                                                       │
│    🟢 CAM-01 (OK, health 92%)                        │
│         🔴 CAM-02 (OFFLINE 5m)                       │
│              🟡 IOT-03 (health dropping)             │
│                   🟢 CB-04 (OK, 45°C)               │
│                                                       │
│  ┌─ Khi incident xảy ra ─────────────────────┐      │
│  │                                             │      │
│  │    🔴🔴🔴  ← Blast radius trên map         │      │
│  │    ╔═══════════════════════════╗            │      │
│  │    ║ INCIDENT INC-001         ║            │      │
│  │    ║ 4 devices affected       ║            │      │
│  │    ║ Root cause: fiber cut    ║            │      │
│  │    ║ AI confidence: 87%       ║            │      │
│  │    ╚═══════════════════════════╝            │      │
│  └─────────────────────────────────────────────┘      │
│                                                       │
│  Legend: 🟢 OK  🟡 Warning  🔴 Critical  ⚫ Unknown │
└──────────────────────────────────────────────────────┘
```

Features:
- Device markers color-coded by health score (green/yellow/red)
- Click marker → popup with metrics + AI health summary
- Incident → vẽ circle "blast radius" quanh affected devices
- Heatmap layer: device density + failure frequency
- Filter by device type (camera/IoT/controller)

#### ChatOps — Telegram Bot

```
SRE (Telegram):
  "Tình trạng tuyến Nguyễn Trãi?"

aiops-its Bot:
  📊 Tuyến Nguyễn Trãi (km 3.0 - 8.5)
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✅ 12/15 camera online (80%)
  ⚠️ 2 camera health < 70% (CAM-05, CAM-11)
  🔴 1 camera offline 25 phút (CAM-08)

  📈 Dự báo: CAM-05 health giảm 3%/ngày
  → Lens degradation. Lên lịch cleaning trong 5 ngày.

  🌧️ Thời tiết: Mưa nhẹ, 28°C
  → Không ảnh hưởng thiết bị.

  [Xem trên Map] [Chi tiết CAM-08]
```

```
SRE: "Tại sao CAM-08 offline?"

aiops-its Bot:
  🔍 Phân tích CAM-08 (Nguyễn Trãi km 6.2)
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ⏰ Offline từ: 11:17 AM (25 phút)
  📡 RTSP timeout, ping failed

  🔗 Context:
  - IoT sensor IOT-14 (cùng tủ CB-07) → OK
  - Cabinet CB-07 → temp 42°C, power OK
  - Network switch SW-03 → OK
  - Các camera lân cận → OK

  🤖 AI Analysis (confidence: 72%):
  "CAM-08 offline đơn lẻ, hạ tầng chung (tủ, mạng) OK.
   Có thể lỗi phần cứng camera hoặc lỏng cáp POE.
   Khuyến nghị: kiểm tra vật lý camera + jack RJ45."

  Severity: P3 (single device, no cascade)
```

Implementation: Telegram Bot API (`node-telegram-bot-api` npm) — 1 file, ~200 LOC.

### 3.3 Scope Reduction (Nâng Feasibility 6.5→8)

**Cắt bớt để hoàn thành chắc chắn trong 3 tháng:**

| Giữ | Bỏ | Lý do bỏ |
|---|---|---|
| RTSP probe (ffprobe) | ~~HTTP polling protocol~~ | MQTT + RTSP đủ cover IoT + camera |
| MQTT subscriber | ~~FTP integration~~ | FTP legacy, MQTT đủ |
| Prometheus webhook | ~~Custom Prometheus exporter~~ | Dùng alertmanager webhook, không cần build exporter |
| Ollama local | ~~Multi-LLM fallback chain~~ | 1 model đủ cho demo |
| TimescaleDB (PostgreSQL) | ~~Elasticsearch~~ | 1 DB, SQL quen |
| Leaflet.js map | ~~3D visualization~~ | 2D map đủ ấn tượng |
| Telegram bot | ~~Slack + Discord + Email~~ | 1 channel đủ cho demo |
| 8 containers | ~~16 containers~~ | Gộp simulator, giảm tải máy |

**Docker Compose tối ưu (8 containers):**

```yaml
services:
  # ── Platform ──
  aiops-core:        # Node.js/Spring Boot backend
  aiops-web:         # React dashboard + map
  timescaledb:       # PostgreSQL + TimescaleDB
  ollama:            # AI engine

  # ── IT Simulation ──
  prometheus:        # Scrape metrics
  alertmanager:      # Webhook → aiops-core
  sample-app:        # Express app with /metrics (target để kill)

  # ── ITS Simulation ──
  its-simulator:     # RTSP (mediamtx) + MQTT (mosquitto) + mock devices
                     # 1 container chạy cả 3 service (supervisord)
```

## 4. Kiến Trúc Hệ Thống (Sau Tối Ưu)

```
┌─────────────────────────────────────────────────────────────┐
│                    aiops-its Platform                          │
│                                                              │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────────┐    │
│  │ AI Engine   │  │ Context     │  │ Correlation      │    │
│  │ (Ollama)    │  │ Builder     │  │ Engine           │    │
│  │ - RCA       │  │ - Metrics   │  │ - Temporal       │    │
│  │ - Predict   │  │ - Logs      │  │ - Topology       │    │
│  │ - Chat Q&A  │  │ - Weather   │  │ - Geographic     │    │
│  └──────┬──────┘  └──────┬──────┘  └────────┬─────────┘    │
│         │                │                   │               │
│  ┌──────┴────────────────┴───────────────────┴──────────┐   │
│  │              Unified Event Bus                        │   │
│  └──────┬──────────────────────────────────┬────────────┘   │
│         │                                  │                 │
│  ┌──────┴────────┐              ┌──────────┴──────────┐     │
│  │ IT Module     │              │ ITS Module          │     │
│  │               │              │                     │     │
│  │ Prometheus    │              │ RTSP Probe          │     │
│  │ AlertManager  │              │ (ffprobe)           │     │
│  │ Webhook ─→    │              │                     │     │
│  │               │              │ MQTT Subscriber     │     │
│  │ Health Score  │              │ (mosquitto)         │     │
│  │ + Prediction  │              │                     │     │
│  └───────────────┘              │ Health Score        │     │
│                                 │ + Prediction        │     │
│                                 └─────────────────────┘     │
│                                                              │
│  ┌──────────────────────────────────────────────────────┐   │
│  │ Frontend                                              │   │
│  │ ┌──────────┐  ┌───────────┐  ┌──────────────────┐   │   │
│  │ │ Map View │  │ Dashboard │  │ Telegram Bot     │   │   │
│  │ │(Leaflet) │  │ (Antd)    │  │ (ChatOps)        │   │   │
│  │ └──────────┘  └───────────┘  └──────────────────┘   │   │
│  └──────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────┘
```

## 5. Timeline (12 Tuần, 4 Người)

### Phase 1: Foundation (Tuần 1-4)

| Tuần | BE-1 (Core + IT) | BE-2 (ITS) | AI Engineer | FE |
|---|---|---|---|---|
| 1 | Project setup, Docker Compose, Event Bus | ITS simulator (RTSP + MQTT in 1 container) | Ollama setup + first prompt | React scaffold + Leaflet map |
| 2 | Prometheus webhook receiver + event normalization | RTSP probe (ffprobe) + MQTT subscriber | Context builder skeleton | Map markers + device popup |
| 3 | IT anomaly detection (threshold + rate) | ITS anomaly detection (heartbeat + range) | AI RCA prompt tuning | Alert timeline + severity filter |
| 4 | **IT Module DONE** — demo: kill container → alert → AI RCA | ITS collector integration test | IT context bundle → AI | IT dashboard tab done |

**Milestone tuần 4: IT module demo-ready = safety net.**

### Phase 2: ITS Intelligence (Tuần 5-8)

| Tuần | BE-1 | BE-2 | AI Engineer | FE |
|---|---|---|---|---|
| 5 | Health score engine (per device) | ITS-specific anomaly rules (5 scenarios) | ITS context sources (weather API) | ITS map tab + device health colors |
| 6 | **Predictive engine** (trend analysis, 7-day window) | ITS context: device topology, proximity | Predictive prompts: "will overheat in 3 days" | Health trend charts (Recharts) |
| 7 | **Correlation engine** (temporal + topology + geo) | Chaos simulation scripts (6 scenarios) | Cross-module AI prompts (multi-device) | **Blast radius on map** |
| 8 | **ITS Module DONE** — demo: camera kill → AI → map red | Cross-module correlation test | Interactive Q&A mode | **Incident overlay on map** |

**Milestone tuần 8: Cả 2 module + correlation + map working.**

### Phase 3: ChatOps + Polish (Tuần 9-12)

| Tuần | BE-1 | BE-2 | AI Engineer | FE |
|---|---|---|---|---|
| 9 | **Telegram bot** — device status query | Bot: incident notification push | Bot: AI Q&A ("tại sao X chết?") | Map: heatmap layer + filter |
| 10 | Bot: tuyến/khu vực status summary | Auto-remediation skeleton (restart) | Prompt polish + confidence calibration | Dashboard polish + dark mode |
| 11 | Integration testing all flows | Performance test (100 devices sim) | Demo script preparation | Demo recording |
| 12 | Documentation | Slide deck | Presentation rehearsal | Final polish |

## 6. Deliverables

| # | Deliverable | Format |
|---|---|---|
| 1 | Source code (monorepo) | GitHub |
| 2 | Docker Compose (1 lệnh chạy toàn bộ) | `docker compose up` |
| 3 | Live demo (6 chaos scenarios + predictive + ChatOps) | Video + live |
| 4 | Architecture document | Markdown + diagrams |
| 5 | API documentation | OpenAPI/Swagger |
| 6 | User guide (how to add new device type) | Markdown |
| 7 | Slide deck (15 slides) | HTML/PDF |

## 7. Demo Script (7 phút)

| Phút | Nội dung | Wow factor |
|---|---|---|
| 0-1 | Giới thiệu + problem statement | Slide: "1000 thiết bị, 500 alert/ngày" |
| 1-2 | Architecture overview + platform concept | Slide: kiến trúc 2 module |
| 2-3 | **Live demo 1**: Kill container → IT module detect → AI RCA | Terminal + dashboard |
| 3-4 | **Live demo 2**: Camera offline → ITS module detect → map đỏ | **Bản đồ real-time** |
| 4-5 | **Live demo 3**: Network cut → cross-module correlation → 1 incident trên map | **Blast radius on map** |
| 5-6 | **Live demo 4**: Telegram bot Q&A + predictive alert | **Hỏi bot trên điện thoại** |
| 6-7 | Kết luận + roadmap + Q&A | Slide: future vision |

## 8. Đánh Giá Sau Tối Ưu

| Tiêu chí | Trước | Sau | Delta |
|---|---|---|---|
| Innovation | 7.0 | **8.5** | +1.5 (predictive + auto-remediation concept) |
| Creativity | 6.5 | **8.5** | +2.0 (map + ChatOps + blast radius) |
| ITS need | 8.5 | 8.5 | — (đã cao) |
| Viettel fit | 8.0 | **8.5** | +0.5 (Telegram = internal comm tool) |
| Feasibility | 6.5 | **8.0** | +1.5 (8 containers, 2 protocol, clear timeline) |
| Demo impact | 8.0 | **9.0** | +1.0 (map + bot trên điện thoại) |
| **Tổng** | **7.5** | **8.5** | **+1.0** |

## 9. Risk Mitigation

| Risk | Probability | Impact | Mitigation |
|---|---|---|---|
| Không xong cả 2 module | Medium | High | IT module done tuần 4 = safety net |
| Ollama chậm trên máy sinh viên | Medium | Medium | Dùng model nhỏ (qwen2.5:3b), hoặc API key Gemini free tier |
| Map integration phức tạp | Low | Medium | Leaflet.js rất nhẹ, nhiều tutorial |
| Telegram bot bị block | Low | Low | Fallback: web-based chat interface |
| Docker Compose quá nặng | Medium | Medium | Chạy 8 containers thay vì 16, gộp ITS simulator |

## 10. Câu Hỏi Jury Có Thể Hỏi + Câu Trả Lời

| Câu hỏi | Trả lời |
|---|---|
| "Scale lên 10000 thiết bị thì sao?" | "Event Bus chuyển từ EventEmitter → Kafka. TimescaleDB tự scale. Kiến trúc module cho phép horizontal scale từng module." |
| "So với Datadog/Dynatrace?" | "Datadog không hiểu domain ITS (intersection, corridor). Giá >$15/host/tháng. aiops-its free, custom cho Viettel, dùng Ollama local — data không rời mạng." |
| "AI hallucinate thì sao?" | "AI chỉ gợi ý, không auto-fix. Mọi phân tích kèm confidence score + evidence (log lines, metrics). SRE quyết định cuối." |
| "Chạy thật trên hạ tầng ITS?" | "Cần: RTSP URL thật + MQTT broker thật + API endpoint thật. Kiến trúc collector module cho phép swap simulator → real device không đổi code core." |
| "Predictive accuracy?" | "Linear regression trên 7-day window. Không claim ML accuracy — chỉ trend detection. Sai → alert sớm hơn cần = acceptable (over-alert tốt hơn miss)." |

## 11. Unresolved Questions

1. **Tech stack team quen?** — Spring Boot hay Node.js quyết định toàn bộ backend
2. **Có RTSP stream test?** — Hay dùng mediamtx simulator?
3. **Jury VDT 2026 đánh giá theo tiêu chí nào?** — Technical depth vs demo impact vs documentation
4. **Team mấy người thật?** — 3 vs 4 vs 5 ảnh hưởng scope
5. **Có mentor Viettel ITS?** — Nếu có → lấy data thật = competitive advantage lớn
