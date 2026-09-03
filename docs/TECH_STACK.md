# aiops-its — Tech Stack & Production Architecture Specification

> **Dự án**: aiops-its — AIOps Platform for Intelligent Transport Systems (ITS)  
> **Chương trình**: Viettel Digital Talent (VDT) 2026 — Phase 2  
> **Mục tiêu quy mô**: Sẵn sàng giám sát **10.000+ camera RTSP** và hệ thống cảm biến IoT trường.

---

## 1. Tổng quan Tech Stack Đã Chốt (Golden Stack)

| Tầng Hệ thống | Công nghệ đã chọn | Vai trò & Đặc tính kỹ thuật |
| :--- | :--- | :--- |
| **Frontend** | **React + TypeScript + Vite** | Single Page Application (SPA) hiệu năng cao, không dính lỗi SSR với Map. |
| | **MapLibre GL JS** (+ *deck.gl optional*) | Render bản đồ GPU WebGL mượt mà cho 10.000+ điểm, vẽ Blast Radius động. |
| | **TanStack Query + ECharts** | Quản lý server state, caching API và vẽ biểu đồ Health Decay/Trend 7 ngày. |
| | **SSE (Server-Sent Events)** | Truyền tải luồng sự kiện/telemetry thời gian thực một chiều nhẹ nhàng, ổn định. |
| **Edge Collectors** | **Go Worker (RTSP Hot Path)** | Xử lý hàng ngàn kết nối RTSP/TCP probing đồng thời bằng Goroutines siêu nhẹ. |
| | **Python AsyncIO** | Ingestion MQTT/HTTP, xử lý logic telemetry và đóng vai trò Simulator. |
| | **OpenTelemetry (OTel)** | Instrument metrics, tracing ngay từ tầng thu thập thiết bị trường. |
| **API & Domain** | **FastAPI + Pydantic v2 + SQLAlchemy** | Web API bất đồng bộ, type-safe, tự động sinh OpenAPI/Swagger tài liệu. |
| | **Stateless API Pods + Alembic** | Hỗ trợ scale ngang độc lập, quản lý database migration chặt chẽ. |
| | **Kafka Consumers / Workers** | Tách biệt hoàn toàn tiến trình xử lý nền khỏi API request/response. |
| **Streaming** | **Redpanda (Kafka API)** | Message Streaming C++ siêu nhẹ, throughput cao, không phụ thuộc JVM/Zookeeper. |
| | **Schema Registry + Protobuf/Avro** | Chuẩn hóa Data Contract giữa Go và Python, nén payload tiết kiệm bandwidth. |
| | **Retry Topics + DLQ + Outbox/Inbox** | Đảm bảo tính toàn vẹn dữ liệu (Resilience), không mất mát sự cố khi quá tải. |
| **Data Layer** | **PostgreSQL 16 + TimescaleDB + PostGIS** | Quản lý quan hệ + Chuỗi thời gian (Hypertable nén) + Truy vấn Bounding Box không gian (`GIST`). |
| | **Redis** | Caching trạng thái tức thì của thiết bị (<2ms) và Pub/Sub nội bộ. |
| | **MinIO / S3** | Lưu trữ snapshot hình ảnh bằng chứng (evidence) và OTel artifacts. |
| **AI Engine** | **LangGraph + LiteLLM + Cloud / Local API** | Agentic Workflow đa bước cho Root Cause Analysis (RCA) & ChatOps Q&A. |
| | **PostgreSQL Checkpointer (`PostgresSaver`)** | Lưu trữ checkpoint trạng thái suy luận của Agent, hỗ trợ Audit Trail và Resume. |
| | **Structured Output + Evaluation** | Ép kiểu dữ liệu đầu ra JSON qua Pydantic, chống hallucination. |
| **Observability** | **OpenTelemetry Collector** | Gom toàn bộ Traces, Metrics, Logs về một đầu mối tập trung. |
| | **Prometheus + Alertmanager** | Giám sát hạ tầng IT/Platform và định tuyến webhook cảnh báo. |
| | **Loki + Tempo + Grafana** | Bộ ba quan sát toàn diện: Nhật ký (Logs) + Dấu vết phân tán (Traces) + Dashboard. |
| **Security & Deploy**| **OIDC / Keycloak** | Xác thực tập trung, phân quyền Role-based Access Control (RBAC). |
| | **Vault / KMS / K8s Secrets** | Quản lý an toàn API keys, certificates và DB credentials. |
| | **Docker Compose (Dev)** | Khởi chạy môi trường phát triển cục bộ nhanh gọn. |
| | **Kubernetes + Helm (Production)** | Đóng gói cloud-native, sẵn sàng triển khai trên hạ tầng Viettel Cloud / On-Prem. |

---

## 2. Sơ đồ Kiến trúc Tổng thể (Architecture Diagram)

```
                               ┌───────────────────────────────────────────────────────────┐
                               │                    EDGE COLLECTORS                        │
                               │  [Go Worker] ──(RTSP Probe / Ping)──┐                     │
                               │  [Python Async] ──(MQTT / HTTP)─────┼── OTel Metrics/Trace│
                               └─────────────────────────────────────┼─────────────────────┘
                                                                     ▼ (Protobuf / Avro)
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│                             EVENT STREAMING LAYER (Redpanda)                             │
│   Topics: `telemetry.raw` ──► `alerts.normalized` ──► `incidents.correlated`             │
│   Patterns: Schema Registry | Retry Topics | Dead Letter Queue (DLQ)                     │
└────────────────────────┬─────────────────────────────────────────┬───────────────────────┘
                         ▼                                         ▼
┌────────────────────────────────────────────────┐ ┌───────────────────────────────────────┐
│              DOMAIN & CONSUMERS                │ │             AI RCA ENGINE             │
│  - Kafka Background Workers (Outbox/Inbox)     │ │  - LangGraph Stateful Agent           │
│  - Anomaly Detection (Rule-based & Trend)      │ │  - Postgres Checkpointer              │
│  - Topology Correlation Engine (NetworkX)      │ │  - LiteLLM (Ollama / Gemini fallback) │
│  - FastAPI Stateless Cluster                   │ │  - Structured Output (JSON Schema)    │
└────────────────────────┬───────────────────────┘ └───────────────┬───────────────────────┘
                         ▼                                         ▼
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│                                   STORAGE & STATE LAYER                                  │
│   - PostgreSQL 16 (Relational Domain Data)                                               │
│   - TimescaleDB (Hypertables with Compression & Continuous Aggregates)                    │
│   - PostGIS (Spatial Index GIST for Bounding Box queries)                                │
│   - Redis (In-Memory Device Cache & Session State)                                       │
│   - MinIO / S3 (Camera Snapshot Evidence & Logs)                                         │
└────────────────────────────────────────┬─────────────────────────────────────────────────┘
                                         ▼ (SSE / REST API)
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│                               FRONTEND APPLICATION (React SPA)                           │
│   Vite + TypeScript + MapLibre GL JS (WebGL GPU 10k Nodes) + TanStack Query + ECharts    │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Phân tích Kỹ thuật Chuyên sâu từng Phân hệ

### 3.1. Edge Ingestion & Collectors
* **RTSP Hot Path (Go)**:
  * Quản lý $10.000$ camera đòi hỏi non-blocking I/O ở mức độ cao. Go sử dụng Goroutines nhẹ (vài KB bộ nhớ) để thực hiện ping TCP port 554/ICMP và đọc stream headers lấy bitrate/framerate/packet drop mà không lo nghẽn tiến trình.
* **Telemetry & Simulator (Python AsyncIO)**:
  * Nhận dữ liệu cảm biến từ MQTT broker (`aiomqtt`) và đóng vai trò phát các kịch bản lỗi giả lập (Chaos scenarios).
* **Data Contracts (Protobuf)**:
  * Tất cả collectors đóng gói payload dạng Protobuf trước khi bắn vào Redpanda, giảm 60–80% dung lượng đường truyền mạng so với JSON thô.

### 3.2. Event Streaming & Resilience (Redpanda)
* **Redpanda**: Tương thích hoàn toàn với Kafka API nhưng viết bằng C++, vận hành không cần JVM và Zookeeper, tiết kiệm tài nguyên tối đa cho môi trường container.
* **Schema Registry**: Đảm bảo schema versioning chặt chẽ, ngăn ngừa lỗi runtime do sai khác cấu trúc dữ liệu giữa Go và Python.
* **Resilience Patterns**:
  * *Transactional Outbox*: Đảm bảo sự kiện chỉ được phát đi khi database transaction đã commit thành công.
  * *Retry & DLQ*: Đẩy các sự cố gặp lỗi tạm thời (LLM timeout, DB lock) vào retry topic với cơ chế exponential backoff trước khi đưa vào Dead Letter Queue.

### 3.3. Database & Không gian Địa lý (TimescaleDB + PostGIS)
* **TimescaleDB**:
  * *Chunking*: Tự động phân vùng bảng `metrics` theo từng ngày.
  * *Compression*: Nén tự động các bản ghi cũ hơn 24 giờ (giảm 90% dung lượng lưu trữ).
  * *Continuous Aggregates*: Tự động tính sẵn trung bình 1 phút, 5 phút, 1 giờ cho biểu đồ xu hướng (Trend prediction).
* **PostGIS**:
  * Đánh chỉ mục `GIST` trên tọa độ camera/tủ điều khiển. Khi frontend di chuyển bản đồ, API chỉ truy vấn các thiết bị nằm trong khung nhìn (`ST_MakeEnvelope(min_lon, min_lat, max_lon, max_lat)`), giúp hiển thị 10.000 điểm mà không làm quá tải băng thông hay UI.

### 3.4. AI Engine & Root Cause Analysis (LangGraph)
* **Agentic Multi-Step Workflow**:
  ```
  [Incident Trigger] ──► [Context Builder (Metrics/Logs/Topology)] ──► [Correlation] ──► [LLM RCA] ──► [Validation]
  ```
* **PostgreSQL Checkpointer (`PostgresSaver`)**:
  * Lưu trạng thái từng bước suy luận của LangGraph vào Postgres. Cho phép kiểm toán (Audit Trail), debug từng node trong graph và hỗ trợ cơ chế Human-in-the-loop (chờ SRE duyệt trước khi tự động khởi động lại thiết bị).
* **LiteLLM**:
  * Trừu tượng hóa tầng LLM, cho phép chuyển đổi linh hoạt giữa Ollama on-premise (`qwen2.5:7b`, `llama3.2`) và Cloud API (`Gemini 2.0 Flash`, `OpenAI`) chỉ bằng một biến môi trường.

### 3.5. Frontend & Trực quan hóa Bản đồ (MapLibre GL JS)
* **MapLibre GL JS + WebGL**:
  * Tận dụng sức mạnh GPU của trình duyệt để render hàng chục ngàn điểm marker, heatmap và vòng lan tỏa sự cố (*Blast Radius*) ở 60 FPS mà không gặp hiện tượng đơ lag như DOM-based Leaflet.
* **Server-Sent Events (SSE)**:
  * Đẩy luồng trạng thái thiết bị thời gian thực từ FastAPI xuống React UI với cơ chế tự động kết nối lại (auto-reconnect) tích hợp sẵn trong giao thức HTTP.

---

## 4. Chiến lược Phân kỳ 12 Tuần (VDT 2026 Roadmap)

```
Tuần 1 - 4: Phase 1 — Foundation & End-to-End Prototype
├── [BE-1] Setup Redpanda, TimescaleDB, PostGIS, FastAPI skeleton (Docker Compose).
├── [BE-2] Python Async Collector (MQTT + RTSP prototype) + ITS Simulator.
├── [AI]   LangGraph RCA cơ bản + LiteLLM kết nối Ollama/Gemini API.
└── [FE]   React + Vite + MapLibre GL JS hiển thị 1.000 điểm mẫu từ API.
==> Milestone Tuần 4: Demo IT incident luồng cơ bản (Kill container -> Alert -> AI RCA -> Map).

Tuần 5 - 8: Phase 2 — High Throughput & ITS Domain Intelligence
├── [BE-1] Go Worker cho RTSP Hot Path + Schema Registry (Protobuf).
├── [BE-2] Correlation Engine (Topology Graph NetworkX) + Health Decay Engine.
├── [AI]   LangGraph Postgres Checkpointer + Structured Output validation + Telegram Bot.
└── [FE]   Dynamic Blast Radius trên MapLibre + ECharts Trendline 7 ngày + SSE Live Stream.
==> Milestone Tuần 8: Full 2 module IT + ITS, gom cụm sự cố diện rộng trên bản đồ.

Tuần 9 - 12: Phase 3 — Production Hardening & Packaging
├── [BE-1] OTel Tracing + Loki/Tempo/Prometheus/Grafana Dashboard.
├── [BE-2] Chaos Benchmark kịch bản 10.000 camera (Alert Storm Simulation).
├── [DevOps] Đóng gói Helm Chart, viết Kubernetes Manifests (Stateless API, HPA).
└── [Team] Hoàn thiện Slide Deck, Video Demo 7 phút và tổng duyệt kịch bản bảo vệ.
```

---

## 5. Kết luận

Bộ Tech Stack này mang lại sự cân bằng hoàn hảo giữa:
1. **Tính khả thi trong 12 tuần**: Có thể chạy prototype bằng Python trong 4 tuần đầu làm "safety net".
2. **Khả năng chịu tải thực tế**: Kiến trúc Go + Redpanda + TimescaleDB + WebGL sẵn sàng xử lý 10.000+ camera theo tiêu chuẩn viễn thông Viettel.
3. **Độ chín về Kỹ thuật & AI**: LangGraph Stateful Agent + OTel Observability tạo điểm nhấn công nghệ vượt trội trước Hội đồng Giám khảo.
