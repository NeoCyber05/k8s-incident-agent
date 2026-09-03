# aiops-its — Tài Liệu Đặc Tả Yêu Cầu Nghiệp Vụ & Chức Năng Ứng Dụng (BRD & Feature Specification)

> **Dự án**: aiops-its — Nền tảng AIOps Giám sát & Quản trị Thông minh cho Hạ tầng Giao thông (ITS) và Hệ thống IT Doanh nghiệp  
> **Chương trình**: Viettel Digital Talent (VDT) 2026 — Phase 2  
> **Phiên bản**: 2.0 (AI-Native Multi-Agent Architecture)  
> **Ngày phê duyệt**: 27/08/2026  

---

## 1. TỔNG QUAN DỰ ÁN & ĐỊNH HƯỚNG SẢN PHẨM

### 1.1 Bối Cảnh & Bài Toán Thực Tế (Problem Statement)
Đội ngũ Quản trị Hệ thống & Vận hành (SRE / DevOps / IT Ops) tại các hạ tầng quy mô lớn (như Trung tâm Điều hành Giao thông Thông minh ITS Viettel với hàng chục ngàn camera RTSP, cảm biến IoT, thiết bị mạng, máy chủ cơ sở dữ liệu) đang đối mặt với các thách thức nghiêm trọng:
1. **Nhiễu loạn cảnh báo (Alert Fatigue / Alert Chaos)**: Hàng ngàn cảnh báo rời rạc mỗi ngày từ các công cụ giám sát (Zabbix, Prometheus, Syslog) khiến kỹ sư bỏ sót các sự cố trọng yếu.
2. **Thiếu ngữ cảnh & MTTD/MTTR cao**: Cảnh báo chỉ báo "lỗi" mà không chỉ ra "tại sao lỗi" và "ảnh hưởng đến những ai". Kỹ sư phải mất 30–60 phút thu thập log, đo lường metrics thủ công để tìm nguyên nhân gốc (Root Cause).
3. **Vận hành bị động (Reactive Operations)**: Thiết bị hỏng hoặc dịch vụ sập rồi mới phát hiện, không có cơ chế dự báo sớm (Predictive) dựa trên suy thoái hiệu năng (Health Decay) và xu hướng dữ liệu.
4. **Cô lập dữ liệu & Tri thức phân tán**: Log, Metrics, Traces và Tri thức xử lý sự cố (Runbooks/Tickets) nằm rải rác; kinh nghiệm xử lý của kỹ sư kỳ cựu không được tự động tích lũy và tái sử dụng cho toàn đội ngũ.

### 1.2 Tầm Nhìn Sản Phẩm & Triết Lý Thiết Kế (Product Mindset)
aiops-its được xây dựng theo mô hình **AI-Native Multi-Agent Operations**, chuyển dịch từ *Vận hành Thủ công / Bị động* sang *Vận hành Tự chủ / Dự báo & Khép kín*:

```
   ┌──────────────────────────────────────────────────────────────────────────┐
   │                       VÒNG LẶP VẬN HÀNH KHÉP KÍN                         │
   │                                                                          │
   │    ┌──────────────┐       ┌────────────────┐       ┌────────────────┐   │
   │    │  Thu Thập    │  ──►  │ Phân Tích Ngữ  │  ──►  │ Phát Hiện Mẫu  │   │
   │    │  Đa Nguồn    │       │ Nghĩa AI/LLM   │       │ & Bất Thường   │   │
   │    └──────────────┘       └────────────────┘       └───────┬────────┘   │
   │           ▲                                                │            │
   │           │                                                ▼            │
   │    ┌──────┴───────┐       ┌────────────────┐       ┌────────────────┐   │
   │    │ Tích Lũy Tri │  ◄──  │ Đóng Ticket &  │  ◄──  │ Đề Xuất Xử Lý  │   │
   │    │ Thức Vận Hành│       │ Feedback Loop  │       │ & Điều Phối    │   │
   │    └──────────────┘       └────────────────┘       └────────────────┘   │
   └──────────────────────────────────────────────────────────────────────────┘
```

* **Chuyên môn hóa vai trò Agent**: Thay vì một mô hình AI monolithic cồng kềnh, hệ thống chia nhỏ thành **4 Trợ lý AI Chuyên biệt** tương ứng với các vai trò công việc thực tế của đội ngũ SRE: **SRE Incident Agent**, **Log Analyst**, **Inspection Specialist**, và **Ticket Assistant**.
* **Tích lũy & Tài sản hóa Tri thức**: Mọi mẫu log phát hiện, quy trình kiểm tra và giải pháp xử lý sự cố đều được tự động lưu trữ, phân loại vào *Pattern Library*, *Playbook*, và *Knowledge Base* để tái sử dụng.
* **Nhúng sâu vào luồng làm việc thực tế (Zero Context Switching)**: Tích hợp trực tiếp với giao diện Bản đồ số GIS, Dashboard trực quan và kênh ChatOps (Telegram, Slack, Teams) để kỹ sư thao tác 1-chạm ngay tại nơi giao tiếp hàng ngày.

---

## 2. MA TRẬN PHÂN VAI & ĐẶC TẢ CHI TIẾT 4 AI AGENTS

```
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                    AIOPS-ITS AI AGENT SUITE                                        │
├───────────────────────────────┬────────────────────────────────┬─────────────────────────────────┤
│ 1. Castrel (SRE Agent)        │ 2. Log Analyst                 │ 3. Inspection Specialist        │
│ • Sàng lọc & Gom nhóm Alert   │ • Thu thập log đa nguồn        │ • Tuần tra hệ thống tự động     │
│ • Điều phối Incident tự động  │ • AI Log Pattern Recognition   │ • Phát hiện lệch chuẩn sớm      │
│ • Root Cause Analysis (RCA)   │ • Pattern Library tra cứu      │ • Dự báo suy thoái (Predictive) │
│ • Bản đồ Topology & Blast Map │ • Baseline & Drift Detection   │ • Phân tích Full-Stack Correlate│
│ • Tự soạn Post-Mortem Report  │ • Fault Discovery & Drill-down │ • Vòng lặp task khép kín        │
├───────────────────────────────┴────────────────────────────────┴─────────────────────────────────┤
│ 4. Ticket Assistant (ITSM Copilot)                                                               │
│ • AI Chatbot giải đáp Q&A tự phục vụ (Self-service Knowledge Base)                               │
│ • 1-Click Ticket Generation (tự động phân loại, trích xuất dữ liệu từ ChatOps/Incident)          │
│ • Gợi ý giải pháp lịch sử tương đồng (Solution Reuse)                                             │
│ • Tự động đóng gói bài học thành Knowledge Base khi giải quyết xong ticket                       │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

### AGENT 1: CASTREL (SRE AGENT) — TRỢ LÝ ĐIỀU PHỐI & PHÂN TÍCH SỰ CỐ

Castrel đóng vai trò là "Nhạc trưởng SRE", chuyển đổi sự hỗn loạn của hàng ngàn cảnh báo thành một quy trình ứng phó sự cố có tổ chức, có nguyên nhân và có giải pháp.

```
                  ┌─────────────────────────────────────────┐
                  │ Cảnh báo thô (Prometheus/Zabbix/Device) │
                  └────────────────────┬────────────────────┘
                                       │
                                       ▼
                  ┌─────────────────────────────────────────┐
                  │   Castrel: Alert Triage & Correlation   │
                  │ (Gom nhóm theo Thời gian/Topology/Vị trí│
                  └────────────────────┬────────────────────┘
                                       │
                                       ▼
                  ┌─────────────────────────────────────────┐
                  │     Kích Hoạt Incident + Blast Radius   │
                  └────────────────────┬────────────────────┘
                                       │
                    ┌──────────────────┴──────────────────┐
                    ▼                                     ▼
      ┌───────────────────────────┐         ┌───────────────────────────┐
      │ AI Root Cause Analysis    │         │ ChatOps & Auto Post-Mortem│
      │ (Truy vấn Logs/Metrics/   │         │ (Thông báo Telegram/Slack,│
      │  Topology -> Kết luận RCA)│         │  sinh báo cáo sau sự cố)  │
      └───────────────────────────┘         └───────────────────────────┘
```

#### Yêu Cầu Nghiệp Vụ & Chức Năng Chi Tiết:
1. **Sàng lọc & Khử trùng Cảnh báo (Alert Triage & Deduplication)**:
   - Tiếp nhận luồng cảnh báo từ Alertmanager, Zabbix, Syslog, Edge Probes.
   - Áp dụng thuật toán gom nhóm theo trục thời gian (Temporal), tô-pô mạng (Topology), và vị trí địa lý (Geographic).
   - Giảm 90%+ khối lượng cảnh báo rác, biến 500 alerts rời rạc thành 1 Incident duy nhất có định danh (`INC-xxxx`).
2. **Điều phối Sự cố Tự động (Incident Auto-Orchestration)**:
   - Tự động đánh giá mức độ nghiêm trọng (P1: Thảm họa toàn tuyến, P2: Suy giảm cụm lớn, P3: Thiết bị đơn lẻ, P4: Cảnh báo nhẹ).
   - Tự động tạo kênh trao đổi sự cố trên ChatOps, tag đúng kỹ sư phụ trách theo ma trận trực ca (On-call schedule).
3. **Phân tích Nguyên nhân Gốc rễ (Root Cause Analysis - RCA Engine)**:
   - Tự động kích hoạt LangGraph Agent thu thập Context Bundle xung quanh thời điểm xảy ra sự cố: Metrics đột biến, Log lỗi gần nhất, thay đổi cấu hình, thông tin thời tiết/môi trường.
   - Thực hiện Multi-hop Reasoning: Suy luận nguyên nhân theo chuỗi phụ thuộc (vd: *Mất điện tủ CB-03 → Switch SW-01 sập → 5 Camera mất kết nối đồng thời*).
   - Đưa ra kết luận nguyên nhân kèm Điểm tin cậy (Confidence Score, ví dụ: `87% Confidence`) và bằng chứng xác thực (Evidence).
4. **Thiết lập Ngưỡng Cảnh báo Động (Dynamic Alert Thresholds)**:
   - Phân tích chu kỳ tuần hoàn (giờ cao điểm 7-9h sáng, ngày lễ, thời tiết mưa bão) để tự động nới lỏng hoặc thắt chặt ngưỡng cảnh báo, loại bỏ cảnh báo giả do tải tăng tự nhiên.
5. **Bản đồ Phụ thuộc & Vùng Ảnh Hưởng (Topology & Blast Radius)**:
   - Xây dựng sơ đồ liên kết giữa dịch vụ ứng dụng, cơ sở dữ liệu, máy chủ vật lý, switch mạng và thiết bị camera/sensor tại hiện trường.
   - Khi có sự cố, tự động tính toán và hiển thị vùng ảnh hưởng (Blast Radius) trên bản đồ số GIS.
6. **Tự Soạn Báo Cáo Hậu Sự Cố (Auto Post-Mortem Generator)**:
   - Ngay khi sự cố được đóng, tự động tổng hợp toàn bộ tiến trình: Thời gian bắt đầu, thời gian phát hiện (MTTD), thời gian xử lý (MTTR), diễn biến theo timeline, nguyên nhân gốc, các hành động đã thực hiện và bài học kinh nghiệm.
   - Xuất báo cáo chuẩn Markdown/PDF sẵn sàng gửi ban lãnh đạo.

---

### AGENT 2: LOG ANALYST — CHUYÊN GIA PHÂN TÍCH NHẬT KÝ BẰNG AI

Log Analyst là hệ thống thông minh chịu trách nhiệm thu thập, cấu trúc hóa và khai phá ngữ nghĩa từ khối lượng log khổng lồ của toàn bộ hệ thống IT và thiết bị trường.

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                LOG ANALYST ARCHITECTURE                                │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ 1. Multi-Source Ingestion                                                              │
│    [Syslog] [Winlog] [Nginx] [Kafka] [MySQL] [MongoDB] [Redis] [Elasticsearch] [Zabbix]│
│                                           │                                            │
│                                           ▼                                            │
│ 2. Unified Processing & Storage                                                        │
│    [Log Collection] ──► [Log Processing/Parsing] ──► [Timescale/Loki] ──► [Data Engine]│
│                                           │                                            │
│                                           ▼                                            │
│ 3. Pattern Recognition & Anomaly Detection                                             │
│    ┌───────────────────────────────────┐    ┌────────────────────────────────────────┐ │
│    │ Pattern Library (1,239 patterns,  │    │ AI Pattern Recognition & Clustering    │ │
│    │ 94.3% Coverage, 9 Abnormal today) │    │ (Drain / Semantic Embeddings)          │ │
│    └───────────────────────────────────┘    └────────────────────────────────────────┘ │
│                                           │                                            │
│                                           ▼                                            │
│ 4. Log Analysis Applications (UI & Insights)                                           │
│    [Log List]  [Pattern Analysis]  [Aggregate Trends]  [Transaction View]  [Fault Hub] │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

#### Yêu Cầu Nghiệp Vụ & Chức Năng Chi Tiết:
1. **Thu Thập & Xử Lý Log Đa Nguồn (Multi-Source Collection & Ingestion)**:
   - Hỗ trợ kết nối chuẩn hóa các nguồn: Syslog, Winlog, Web Server (Nginx, Apache), Message Queue (Kafka, RocketMQ), Cơ sở dữ liệu (MySQL, MongoDB, Redis), Hệ thống giám sát (Zabbix, Prometheus, Elasticsearch), Thiết bị ITS (RTSP stream probe log, MQTT broker log).
   - Xử lý làm sạch, chuẩn hóa timestamp, bóc tách metadata (`host.ip`, `service`, `account_id`, `host.name`, `env`).
2. **Nhận Diện Mẫu Log Tự Động (AI Pattern Recognition & Clustering)**:
   - Ứng dụng thuật toán phân cụm log (Drain/LogParser kết hợp Semantic LLM) để tự động nhóm hàng triệu dòng log phi cấu trúc thành các mẫu định danh (Log Patterns / Templates).
   - Tự động thay thế các biến động (IP, ID, GUID, Timestamp) bằng wildcard token `<*>` để giữ lại khung xương ngữ nghĩa của log.
3. **Quản Lý Thư Viện Mẫu Log (Pattern Library Management)**:
   - Cung cấp giao diện trực quan quản lý danh mục toàn bộ Patterns của hệ thống: Tổng số patterns, số lượng pattern mới xuất hiện trong ngày, tỷ lệ bao phủ (Coverage Rate, vd: `94.3%`).
   - Phân loại trạng thái Pattern: `Normal` (Bình thường), `Abnormal / Fault` (Bất thường/Lỗi), `Investigating` (Đang thẩm định).
4. **Thiết Lập Baseline & Phát Hiện Lệch Chuẩn (Drift & Anomaly Detection)**:
   - Xây dựng đường cơ sở hành vi bình thường (Baseline) cho từng service/host (tần suất xuất hiện bình thường của từng pattern theo khung giờ).
   - Cảnh báo tức thì khi:
     + Xuất hiện **Pattern hoàn toàn mới** chưa từng thấy trong lịch sử (New Unknown Pattern).
     + Tần suất của một Pattern lỗi tăng đột biến bất thường (Frequency Spike).
     + Mất hút một Pattern thông thường định kỳ (Heartbeat Drop / Missing Pattern).
5. **Trung Tâm Phát Hiện Sự Cố Log (Fault Discovery & Trend Analytics)**:
   - Dashboard trực quan hiển thị các thẻ sự cố log lỗi tức thời theo từng dịch vụ (`Error logs appeared on Service: rocketmq / mysql...`).
   - Biểu đồ xu hướng lỗi theo thời gian thực (Error Trend Timeline) cho phép kỹ sư quan sát điểm bùng phát lỗi.
6. **Tra Cứu Chi Tiết & Phân Tích Luồng Giao Dịch (Drill-Down & Transaction Analysis)**:
   - Cho phép từ một Pattern bất thường hoặc một cảnh báo, kỹ sư chỉ cần 1 click để "Drill-down" vào danh sách log thô nguyên bản kèm ngữ cảnh xung quanh (context window trước/sau 5 phút).
   - Hỗ trợ phân tích chuỗi log theo vết giao dịch (Transaction Analysis / Trace ID).

---

### AGENT 3: INSPECTION SPECIALIST — CHUYÊN GIA KIỂM TRA & TUẦN TRA HỆ THỐNG TỰ ĐỘNG

Inspection Specialist thay thế hoàn toàn công tác tuần tra thủ công, định kỳ quét toàn bộ hạ tầng IT và mạng lưới thiết bị ITS để phát hiện sớm các dấu hiệu suy thoái trước khi phát sinh sự cố.

```
    ┌─────────────────────────────────────────────────────────────────────────┐
    │                      QUY TRÌNH TUẦN TRA TỰ ĐỘNG                         │
    │                                                                         │
    │  ┌───────────────────────┐             ┌─────────────────────────────┐  │
    │  │ Lập Kế Hoạch Tuần Tra │ ──────────► │ Thực Thi Quét Full-Stack    │  │
    │  │ (Định kỳ / Sự kiện)   │             │ (Host, DB, App, Camera, IoT)│  │
    │  └───────────────────────┘             └──────────────┬──────────────┘  │
    │                                                       │                 │
    │                                                       ▼                 │
    │  ┌───────────────────────┐             ┌─────────────────────────────┐  │
    │  │ Đề Xuất Ngưỡng & Tối  │ ◄────────── │ Đánh Giá Sức Khỏe & Dự Báo  │  │
    │  │ Ưu Cấu Hình Vận Hành  │             │ (Health Score & Decay Trend)│  │
    │  └───────────────────────┘             └─────────────────────────────┘  │
    └─────────────────────────────────────────────────────────────────────────┘
```

#### Yêu Cầu Nghiệp Vụ & Chức Năng Chi Tiết:
1. **Tuần Tra Tự Động Toàn Diện (Automated Continuous Inspection)**:
   - Lên lịch tự động kiểm tra định kỳ (hàng giờ / hàng ngày / trước ca trực) đối với 10.000+ camera, tủ điều khiển, đường truyền mạng, máy chủ và cơ sở dữ liệu.
   - Tự động thực thi các kịch bản kiểm tra: Ping sweep, RTSP stream probe (kiểm tra bitrate, fps, packet drop), kiểm tra kết nối MQTT, query kiểm tra health check DB, kiểm tra dung lượng ổ đĩa, nhiệt độ phần cứng.
2. **Phát Hiện Bất Thường & Phân Tích Full-Stack (Full-Stack Anomaly Correlation)**:
   - Tương quan dữ liệu xuyên suốt 4 tầng:
     + **Tầng Hạ tầng Vật lý/Thiết bị trường**: Nhiệt độ tủ ITS, nguồn điện, cảm biến môi trường.
     + **Tầng Mạng & Host**: Băng thông switch, ping latency, CPU/RAM/Disk máy chủ.
     + **Tầng Middleware & Database**: Kafka lag, Redis memory, MongoDB slow queries, connection pool.
     + **Tầng Dịch vụ/Ứng dụng**: API latency, tỷ lệ lỗi HTTP 5xx, RTSP stream timeout.
   - Nhận diện các lỗi liên hệ thống phức tạp (vd: *App phản hồi chậm không phải do code mà do Kafka queue bị nghẽn vì IOPS ổ đĩa của node chứa DB tăng cao*).
3. **Dự Báo Suy Thoái & Cảnh Báo Sớm (Predictive Intelligence & Health Decay)**:
   - **Trend-based Prediction**: Phân tích chuỗi thời gian (Time-series) trên cửa sổ trượt (7–30 ngày) để dự báo thời điểm vượt ngưỡng nguy hiểm (vd: *Nhiệt độ tủ CB-03 tăng đều +2°C/ngày → Sẽ quá nhiệt trong 72 giờ tới*).
   - **Health Score per Device**: Tính toán điểm sức khỏe động (0–100%) cho từng thiết bị theo công thức:
     $$\text{Health Score} = w_1 \cdot \text{Availability} + w_2 \cdot \text{LatencyTrend} + w_3 \cdot \text{ErrorRateTrend} + w_4 \cdot \text{EnvFactor} + w_5 \cdot \text{AgeMTBF}$$
   - **Lens Degradation / Hardware Wear**: Dự báo camera mờ ống kính, bám bụi hoặc suy giảm chất lượng cảm biến để lên lịch bảo trì vệ sinh chủ động.
4. **Vòng Lặp Kiểm Tra Khép Kín (Closed-Loop Task Execution & Feedback)**:
   - Tự động tạo Task kiểm tra → Tự động chạy script kiểm tra → Tự động tổng hợp báo cáo kiểm toán hệ thống.
   - Dựa trên dữ liệu lịch sử vận hành, AI tự động gợi ý điều chỉnh lại các ngưỡng cảnh báo và danh mục cần kiểm tra định kỳ để hệ thống ngày càng thông minh hơn.

---

### AGENT 4: TICKET ASSISTANT — TRỢ LÝ HỖ TRỢ KỸ THUẬT & QUẢN TRỊ TRI THỨC ITSM

Ticket Assistant là cầu nối giữa phát hiện kỹ thuật và quy trình quản trị dịch vụ CNTT (ITSM / Helpdesk), tối ưu hóa thời gian xử lý yêu cầu và tự động làm giàu kho tri thức doanh nghiệp.

```
       ┌────────────────────────────────────────────────────────────────┐
       │                LUỒNG XỬ LÝ TICKET & TRI THỨC                   │
       │                                                                │
       │  [Yêu cầu từ Kỹ sư / User / Incident]                         │
       │                       │                                        │
       │                       ▼                                        │
       │  ┌──────────────────────────────────────────────────────────┐  │
       │  │ 1. AI Chatbot Trả Lời Tự Phục Vụ (Knowledge Base RAG)    │  │
       │  └────────────────────┬─────────────────────────────────────┘  │
       │                       │ (Nếu chưa giải quyết được)             │
       │                       ▼                                        │
       │  ┌──────────────────────────────────────────────────────────┐  │
       │  │ 2. Tạo Ticket 1-Click (Tự động điền Form & Gán nhóm)     │  │
       │  └────────────────────┬─────────────────────────────────────┘  │
       │                       │                                        │
       │                       ▼                                        │
       │  ┌──────────────────────────────────────────────────────────┐  │
       │  │ 3. Gợi Ý Giải Pháp & Tái Sử Dụng Tri Thức Lịch Sử        │  │
       │  └────────────────────┬─────────────────────────────────────┘  │
       │                       │                                        │
       │                       ▼ (Kỹ sư xác nhận xử lý thành công)      │
       │  ┌──────────────────────────────────────────────────────────┐  │
       │  │ 4. Tự Động Đóng Gói Tri Thức Mới Vào Knowledge Base       │  │
       │  └──────────────────────────────────────────────────────────┘  │
       └────────────────────────────────────────────────────────────────┘
```

#### Yêu Cầu Nghiệp Vụ & Chức Năng Chi Tiết:
1. **AI Chatbot Trả Lời Tự Phục Vụ (Self-Service AI Copilot)**:
   - Tích hợp công nghệ RAG (Retrieval-Augmented Generation) trên kho tài liệu quy trình vận hành tiêu chuẩn (SOP), tài liệu thiết bị và cẩm nang xử lý sự cố.
   - Trả lời nhanh chóng, chính xác các câu hỏi nghiệp vụ của kỹ sư mới hoặc người dùng (vd: *"Cách reset camera model Dahua qua switch POE?", "Quy trình xin cấp quyền DB node 2?"*).
2. **Tạo Ticket Tự Động 1-Click (Automated 1-Click Ticket Generation)**:
   - Phân tích ngữ cảnh đoạn chat của người dùng hoặc từ sự cố do Castrel/Inspection Specialist phát hiện.
   - Tự động bóc tách thông tin cốt lõi: Thiết bị/Dịch vụ lỗi, vị trí, hiện tượng, mức độ ưu tiên, danh mục dịch vụ (Category/Subcategory).
   - Tự động điền đầy đủ biểu mẫu ticket và tạo trên hệ thống ITSM chỉ với 1 nút xác nhận của kỹ sư, tiết kiệm 95% thời gian gõ phiếu.
3. **Gợi Ý & Tái Sử Dụng Giải Pháp (Solution Recommendation & Reuse)**:
   - Khi tiếp nhận ticket mới, AI tự động quét cơ sở dữ liệu các ticket trong quá khứ để tìm kiếm các sự cố có vector ngữ nghĩa tương đồng (Semantic Matching).
   - Đề xuất trực tiếp các bước xử lý (Runbook/Playbook) đã từng thành công trước đây kèm mức độ tin cậy.
4. **Vòng Lặp Làm Giàu Kho Tri Thức (Knowledge Base Enrichment Loop)**:
   - Khi kỹ sư đóng ticket thành công, Ticket Assistant yêu cầu kỹ sư xác nhận giải pháp thực tế đã áp dụng.
   - AI tự động cấu trúc hóa giải pháp này thành bài viết tri thức mới (Knowledge Base Article / Solution Playbook) và nạp vào vector database để phục vụ cho các lần xử lý sự cố tiếp theo.

---

## 3. GIAO DIỆN NGƯỜI DÙNG & KÊNH TƯƠNG TÁC (CHANNELS & UI)

Hệ thống aiops-its cung cấp 3 kênh tương tác chính, tối ưu hóa trải nghiệm cho từng tình huống làm việc của kỹ sư:

```
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 KÊNH TƯƠNG TÁC NGƯỜI DÙNG                                        │
├───────────────────────────────┬────────────────────────────────┬─────────────────────────────────┤
│ 1. GIS Live Map               │ 2. Web Management Console      │ 3. ChatOps (Telegram/Slack)     │
│ • Trực quan hóa 10.000+ điểm  │ • Quản lý Log List & Patterns  │ • Nhận Alert kèm Context        │
│ • Mã màu sức khỏe (Xanh/Đỏ)   │ • Trung tâm Fault Discovery    │ • Hỏi đáp trạng thái thiết bị   │
│ • Vẽ Blast Radius sự cố       │ • Bảng điều khiển Incident/RCA │ • Phê duyệt lệnh khắc phục HITL │
│ • Lớp Heatmap mật độ lỗi      │ • Quản lý Ticket & Tri thức    │ • Báo cáo nhanh đầu ca trực     │
└───────────────────────────────┴────────────────────────────────┴─────────────────────────────────┘
```

### 3.1 Bản Đồ Số Trực Quan Real-Time (GIS Map View)
* **Bản đồ giao thông thời gian thực**: Sử dụng MapLibre GL JS / Leaflet kết hợp PostGIS hiển thị toàn bộ camera, sensor, tủ điều khiển trên nền bản đồ số vệ tinh/đường phố.
* **Mã màu trạng thái theo Health Score**:
  - 🟢 **Xanh lục**: Hoạt động bình thường (Health Score > 80%).
  - 🟡 **Vàng**: Cảnh báo / Suy thoái hiệu năng (Health Score 50–80%).
  - 🔴 **Đỏ**: Mất kết nối / Sự cố nghiêm trọng (Health Score < 50% hoặc Offline).
  - ⚫ **Xám**: Chưa xác định / Mất dữ liệu telemetry.
* **Hiển thị Vùng Ảnh Hưởng Sự Cố (Blast Radius Overlay)**: Khi xảy ra sự cố cáp quang hoặc mất điện khu vực, bản đồ tự động vẽ vòng tròn ảnh hưởng bao bọc toàn bộ các thiết bị liên đới, kèm pop-up tóm tắt nguyên nhân gốc do AI phân tích.
* **Heatmap Layer**: Chế độ bản đồ nhiệt thể hiện mật độ sự cố và tần suất lỗi theo khu vực địa lý trong 30 ngày qua.

### 3.2 Web Management Console (Trung Tâm Quản Trị)
* **Phân hệ Phân tích Log (Log Analysis Hub)**:
  - Bảng tổng hợp dòng log thời gian thực với bộ lọc đa tiêu chí (`Time`, `Service`, `Host`, `Severity`).
  - Phân tích Mẫu log (Pattern Analysis) & Thư viện mẫu (Pattern Library).
  - Thẻ phát hiện lỗi nhanh (Fault Discovery Cards) & Biểu đồ xu hướng lỗi (Error Log Trend Charts).
* **Phân hệ Quản lý Sự cố (Incident & RCA Dashboard)**:
  - Danh sách sự cố được gom nhóm kèm nhãn mức độ ưu tiên (P1–P4).
  - Sơ đồ trực quan hóa chuỗi suy luận nguyên nhân gốc (Reasoning Chain) và danh sách bằng chứng (Logs, Metrics snapshot).
* **Phân hệ Quản lý Ticket & Tri Thức (ITSM Workspace)**:
  - Bảng Kanban theo dõi trạng thái xử lý ticket.
  - Thư viện Knowledge Base và lịch sử giải pháp tái sử dụng.

### 3.3 ChatOps (Telegram / Slack / Microsoft Teams)
* **Thông báo Cảnh báo Chủ động có Ngữ Cảnh**:
  - Gửi tin nhắn thông báo sự cố gồm: Tên sự cố, mức độ nghiêm trọng, thiết bị ảnh hưởng, kết luận AI RCA và các nút bấm hành động nhanh.
* **Tra Cứu Tự Phục Vụ (Natural Language Query)**:
  - Kỹ sư chat hỏi bằng tiếng Việt tự nhiên:
    > *Kỹ sư*: "Tình trạng tuyến cao tốc Pháp Vân - Cầu Giẽ thế nào?"  
    > *aiops-its Bot*: "📊 Tuyến Pháp Vân - Cầu Giẽ: 48/50 camera Online (96%), 2 camera (CAM-04, CAM-12) cảnh báo suy giảm bitrate 15%. Dự báo cần vệ sinh trong 4 ngày tới."
* **Human-in-the-Loop (HITL) Action Approval**:
  - Cho phép kỹ sư bấm nút phê duyệt trực tiếp trên Chat để kích hoạt các kịch bản khắc phục tự động (vd: `[Khởi động lại Camera]`, `[Chuyển luồng dự phòng]`, `[Tạo Ticket P2]`).

---

## 4. KỊCH BẢN NGHIỆP VỤ ĐIỂN HÌNH (END-TO-END WORKFLOW)

Dưới đây là luồng phối hợp hoàn chỉnh giữa 4 AI Agents khi xảy ra một sự cố thực tế:

```
[Thời điểm T-3 ngày]
  └─► Inspection Specialist phát hiện bitrate camera CAM-08 giảm 15%/tuần, nhiệt độ tủ CB-07 tăng dần (+1.5°C/ngày).
  └─► Tính toán Health Score giảm từ 95% xuống 68% -> Đưa ra cảnh báo dự báo suy thoái phần cứng.

[Thời điểm T]
  └─► Camera CAM-08 chính thức mất kết nối RTSP. Đồng thời 3 camera lân cận trên cùng tuyến báo lỗi timeout.
  └─► Hệ thống sinh ra 25 dòng error log và 8 alerts từ Zabbix/Prometheus.

[Thời điểm T+15 giây]
  └─► Log Analyst gom cụm log lỗi, nhận diện Pattern bất thường "RTSP connection refused" trên service camera-gateway.
  └─► Castrel (SRE Agent) thực hiện Triage: Gom 8 alerts thành 1 Incident INC-102.
  └─► Castrel đối chiếu Topology: Nhận thấy cả 4 camera đều nối vào Switch SW-03 đặt tại Tủ CB-07.
  └─► Castrel kết luận RCA: "Nguyên nhân gốc: Switch SW-03 mất nguồn do quá nhiệt tủ CB-07 (Độ tin cậy: 89%)".
  └─► Bản đồ số vẽ vòng tròn Blast Radius quanh khu vực tủ CB-07 trên tuyến đường.

[Thời điểm T+30 giây]
  └─► Castrel gửi thông báo vào nhóm Telegram trực ban SRE kèm đầy đủ phân tích RCA và nút bấm hành động.
  └─► Ticket Assistant tự động soạn sẵn Ticket sự cố với đầy đủ thông tin phân loại, gửi link vào nhóm chat.

[Thời điểm T+5 phút]
  └─► Kỹ sư trực ban xác nhận, điều phối đội hiện trường thay thế nguồn switch SW-03 và thông gió tủ CB-07.
  └─► Sự cố được khắc phục, toàn bộ camera hoạt động trở lại.

[Thời điểm T+30 phút]
  └─► Kỹ sư bấm "Đóng Ticket" trên hệ thống.
  └─► Castrel tự động xuất bản Báo cáo Hậu sự cố (Post-Mortem Report).
  └─► Ticket Assistant lưu lại giải pháp và cập nhật vào Knowledge Base để phục vụ huấn luyện hệ thống cho các sự cố tương lai.
```

---

## 5. YÊU CẦU PHI CHỨC NĂNG (NON-FUNCTIONAL REQUIREMENTS)

| Nhóm Yêu Cầu | Tiêu Chí Chi Tiết | Chỉ Số Cam Kết (Target SLA) |
| :--- | :--- | :--- |
| **Khả năng Mở rộng (Scalability)** | Quy mô giám sát thiết bị trường và hạ tầng IT | Hỗ trợ tối thiểu **10.000+ camera/cảm biến** và **500+ máy chủ/services**. |
| **Hiệu năng Xử lý (Performance)** | Thông lượng xử lý log và độ trễ phản hồi của AI | • Ingestion log: $\ge 5.000\text{ logs/s}$ trên 1 node worker.<br>• Thời gian suy luận RCA của AI: $< 10\text{ giây}$.<br>• Phản hồi truy vấn ChatOps: $< 2\text{ giây}$. |
| **Độ Chính Xác (Accuracy)** | Khử nhiễu cảnh báo và độ chính xác phân tích nguyên nhân | • Tỷ lệ nén/khử nhiễu cảnh báo: $\ge 85\%$.<br>• Độ chính xác gợi ý Root Cause (Top-3): $\ge 80\%$. |
| **Bảo Mật & An Toàn (Security & Safety)** | Bảo vệ dữ liệu nội bộ và kiểm soát tác vụ can thiệp | • Dữ liệu telemetry và log nhạy cảm không gửi ra dịch vụ ngoài (Chạy Local LLM hoặc Private Cloud Endpoint).<br>• Toàn bộ tác vụ can thiệp hệ thống (remediation) bắt buộc có phê duyệt con người (Human-in-the-Loop). |
| **Khả Năng Khả Dụng (Availability)** | Độ sẵn sàng của nền tảng giám sát | Đạt chuẩn Uptime $\ge 99.9\%$ (High Availability, không gián đoạn thu thập dữ liệu khi xảy ra lỗi). |

---

## 6. KẾ HOẠCH BÀN GIAO & TIÊU CHÍ NGHIỆM THU (ACCEPTANCE CRITERIA)

1. **Về Tính Năng 4 AI Agents**:
   - [x] **Castrel**: Gom nhóm cảnh báo đa nguồn thành công; phân tích RCA chính xác trên tối thiểu 5 kịch bản sự cố mô phỏng (Chaos scenarios); sinh báo cáo Post-Mortem tự động.
   - [x] **Log Analyst**: Thu thập log từ $\ge 3$ nguồn khác nhau; tự động nhận diện và quản lý thư viện $\ge 100$ Patterns; hiển thị giao diện Fault Discovery và biểu đồ Error Trend.
   - [x] **Inspection Specialist**: Thực thi tuần tra định kỳ tự động; tính toán điểm sức khỏe Health Score; đưa ra cảnh báo suy thoái dự báo sớm trước 3 ngày.
   - [x] **Ticket Assistant**: Hỏi đáp tự phục vụ qua chatbot với tài liệu kiến thức; tạo ticket tự động 1-click từ chat/incident; gợi ý giải pháp lịch sử tương đồng.
2. **Về Giao Diện & Kênh Tương Tác**:
   - [x] Bản đồ số GIS hiển thị trạng thái thiết bị thời gian thực với mã màu và Blast Radius.
   - [x] Bot ChatOps Telegram phản hồi truy vấn trạng thái và gửi cảnh báo sự cố kèm tương tác nút bấm.
   - [x] Web Dashboard hiển thị mượt mà các biểu đồ phân tích xu hướng log và quản lý sự cố.
