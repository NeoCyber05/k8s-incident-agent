# TỔNG HỢP KIẾN THỨC VÀ CẨM NANG TOÀN DIỆN: XÂY DỰNG AI AGENT CHO DEVOPS & SRE
> **Nguồn tài liệu tổng hợp**: 7 Chương từ bộ hướng dẫn `devops-ai-guidelines` (Versus Incident & DevOps VN Community).  
> **Mục tiêu**: Làm tài liệu thiết kế kiến trúc, cẩm nang kỹ thuật và kim chỉ nam thực chiến để xây dựng các ứng dụng **AI Agent / Multi-Agent System** trong lĩnh vực DevOps, SRE, Logging, Monitoring và Quản lý vận hành hạ tầng.

---

## MỤC LỤC TỔNG QUAN

1. [Tư Duy Cốt Lõi & Nguyên Tắc Bất Di Bất Dịch Khi Làm AI Cho DevOps](#1-tư-duy-cốt-lõi--nguyên-tắc-bất-di-bất-dịch)
2. [Chương 1: AI Roadmap, LLM Fundamentals & Prompt Engineering Cho DevOps](#2-chương-1-ai-roadmap-llm-fundamentals--prompt-engineering)
3. [Chương 2: Model Context Protocol (MCP) & FastMCP Cho Quản Trị Kubernetes](#3-chương-2-mcp-model-context-protocol--fastmcp-cho-kubernetes)
4. [Chương 3: Xây Dựng AI Logging Agent & LangChain / LangGraph (5 Cấp Độ)](#4-chương-3-xây-dựng-ai-logging-agent--langchain--langgraph)
5. [Chương 4: SRE Agent Cho Monitoring — Triết Lý "Learn Normal, Flag New"](#5-chương-4-sre-agent-cho-monitoring--triết-lý-learn-normal-flag-new)
6. [Chương 5: AI Project Management — Cấu Trúc Workspace & 5 Failure Modes](#6-chương-5-ai-project-management--cấu-trúc-workspace--5-failure-modes)
7. [Chương 6: SRE Agent Brain — Quản Trị Tri Thức Runbook & Hybrid RAG](#7-chương-6-sre-agent-brain--quản-trị-tri-thức-runbook--hybrid-rag)
8. [Chương 7: Đánh Giá, Kiểm Thử & Đo Lường AI Agent (Evaluation & Benchmarks)](#8-chương-7-đánh-giá-kiểm-thử--đo-lường-ai-agent)
9. [Bản Thiết Kế Kiến Trúc Ứng Dụng DevOps AI Agent Hoàn Chỉnh (Architecture Blueprint)](#9-bản-thiết-kế-kiến-trúc-ứng-dụng-devops-ai-agent-hoàn-chỉnh)
10. [Bảng Tra Cứu Nhanh Các Anti-Patterns & Giải Pháp Khắc Phục](#10-bảng-tra-cứu-nhanh-các-anti-patterns--giải-pháp-khắc-phục)

---

## 1. TƯ DUY CỐT LÕI & NGUYÊN TẮC BẤT DI BẤT DỊCH

Khi xây dựng AI Agent cho hạ tầng sản xuất (Production Infrastructure), có 6 nguyên lý nền tảng cần khắc ghi:

1. **"The LLM is the interface. The tools and data are the truth"**  
   LLM chỉ là giao diện ngôn ngữ tự nhiên và bộ suy luận mẫu. LLM không sở hữu sự thật. Sự thật nằm ở kết quả metrics, API của Cloud/K8s, logs và database. Không bao giờ để LLM tự suy đoán trạng thái hệ thống mà không gọi tool để kiểm chứng.
2. **"LLM Propose, System Dispose" (AI đề xuất, Hệ thống/Con người thực thi)**  
   Tuyệt đối không cấp quyền thực hiện các hành động phá hủy (delete, drop database, terminate node, v.v.) trực tiếp cho LLM tự quyết. Mọi hành động can thiệp trạng thái (state mutation) phải đi qua cơ chế phê duyệt (Human-in-the-loop) hoặc cơ chế đánh dấu (`mark_for_deletion` + async cron cleanup).
3. **"Do the expensive thinking with cheap deterministic code" (Xử lý rẻ tiền bằng code trước, chỉ gọi LLM cho 1% bất thường)**  
   Đừng đẩy hàng triệu dòng log thô vào LLM. Dùng Regex, Redaction, Drain Pattern Mining và thống kê EWMA để lọc sạch 99% log bình thường. Chỉ chuyển 1% (mẫu log mới xuất hiện hoặc tần suất đột biến) cho LLM phân tích.
4. **Pipeline vs. Agent — Khi nào dùng cái gì?**  
   - **Dùng Pipeline (Deterministic)**: Khi các bước cố định, biết trước danh sách tool cần gọi, kịch bản lỗi đoán trước được (ví dụ: cronjob tổng hợp log mỗi đêm).
   - **Dùng Agent (Dynamic Loop)**: Khi bước tiếp theo phụ thuộc vào kết quả của bước trước, số lượng tool calls thay đổi theo bài toán, mang tính chất khám phá/điều tra sự cố (Troubleshooting, Incident Triage).
5. **Redaction First, Always (Lọc bí mật đầu tiên)**  
   Mọi dữ liệu (logs, metrics, configs) trước khi đưa vào bộ nhớ vector, LLM context hay prompt đều phải được làm sạch (JWT, API keys, Bearer tokens, Passwords, PII).
6. **Mọi Agent phải có trần ngân sách (Cost & Iteration Ceiling)**  
   Agent không có giới hạn số lần lặp (max iterations $\le 15$) và giới hạn chi phí USD cho mỗi phiên chạy thực chất là một đoạn mã tự động "đốt tiền" khi gặp lỗi lặp vô tận.

---

## 2. CHƯƠNG 1: AI ROADMAP, LLM FUNDAMENTALS & PROMPT ENGINEERING

### 2.1 Bản Chất Của LLM & Phân Tầng Mô Hình
- **Phân biệt chuẩn**: AI (Tập cha) $\supset$ Machine Learning (Học từ dữ liệu) $\supset$ Deep Learning (Mạng neural nhiều tầng) $\supset$ Large Language Models (Dự đoán token tiếp theo trên tập dữ liệu khổng lồ).
- **Cơ chế hoạt động**: LLM chỉ làm một việc duy nhất: **Dự đoán token tiếp theo (Next-Token Prediction)**.
  - LLM lưu loát vì đã đọc hàng ngàn tỷ tokens.
  - LLM luôn tự tin vì kiến trúc không có sẵn khái niệm "tôi không biết" (phải huấn luyện thêm).
  - LLM bị ảo giác (hallucination) vì nó chọn token có xác suất cao nhất chứ không tra cứu cơ sở dữ liệu trừ khi được trang bị tool.
  - Ngữ cảnh bị giới hạn bởi **Context Window** và tính tiền theo **Token**, không phải theo từ.
- **3 Phân Tầng Mô Hình (Model Tiers)**:
  - **Frontier Models** (GPT-5, Claude Opus 4, Gemini 2.5 Pro): Chi phí cao, độ trễ lớn, năng lực lập luận phức tạp nhất. Chỉ dùng cho các bài toán khó, phân tích kiến trúc sâu.
  - **Workhorse Models** (GPT-4.1 mini, Claude Sonnet 4.5, Gemini Flash): Chi phí rẻ hơn 10–30 lần, tốc độ cao, đủ năng lực cho 80–90% tác vụ DevOps (Triage, Parse log, Generate configs). **Luôn chọn tầng này làm mặc định.**
  - **Small / Open Models** (Llama 3 8B, Qwen 7B): Triển khai On-Premise, chạy tác vụ phân loại, bóc tách JSON, routing đơn giản.

### 2.2 Kỹ Thuật Prompt Engineering Chuẩn 5 Phần (5-Part Structure)
Một prompt đưa vào production cho DevOps Agent bắt buộc phải có cấu trúc 5 phần:

```text
1. ROLE        : Bạn là Senior SRE trực chiến 3 AM, giải quyết sự cố trong 5 phút.
2. CONTEXT     : Service: payments-api (Node.js/EKS), p99 tăng từ 200ms -> 4s lúc 09:14 UTC, Deploy tag: v2.41.3 lúc 08:45 UTC.
3. TASK        : Đọc đoạn log và xác định nguyên nhân gốc rễ (Root Cause) cùng bước chẩn đoán tiếp theo.
4. FORMAT      : Trả về STRICT JSON theo schema: {root_cause, evidence, confidence, next_step}.
5. CONSTRAINTS : Trích dẫn chính xác log (verbatim), không bịa đặt. Nếu không đủ dữ liệu, ghi root_cause: "insufficient evidence".
```

### 2.3 Các Quy Tắc Prompting Sống Còn
- **Structured Output là bắt buộc**: Tuyệt đối không nhận plain text tự do để downstream code phải regex. Dùng `response_format` (OpenAI Structured Outputs / Pydantic BaseModel) hoặc ép JSON Schema nghiêm ngặt.
- **Few-Shot Examples (3 ví dụ mẫu)**: Hiệu quả hơn hàng trang hướng dẫn khi cần định hình văn phong, format chuẩn của team hoặc đánh giá mức độ nghiêm trọng (Severity).
- **Chain of Thought có cấu trúc**: Không chỉ nói "Think step by step" chung chung, hãy chỉ định rõ các bước phân tích: (1. Đọc status & event $\rightarrow$ 2. Phân loại lỗi $\rightarrow$ 3. Đưa ra 2-3 lệnh kubectl $\rightarrow$ 4. Trả về JSON).
- **Cấm đưa output của LLM quay ngược lại làm context**: Lỗi feedback loop sẽ khuếch đại ảo giác cấp số nhân (ví dụ: bản tóm tắt hôm qua bịa 1 ý, hôm nay nạp vào context sẽ biến thành sự thật). Context phải luôn được tái cấu trúc từ dữ liệu nguồn (Ground Truth).

### 2.4 Multi-Provider AI Client Pattern
Hệ thống Agent cần một lớp Client trừu tượng hóa đa nhà cung cấp (OpenAI, Anthropic, Google Gemini) với:
- **Token Bucket Rate Limiting**: Ngăn chặn lỗi 429 Too Many Requests.
- **Exponential Backoff Retry**: Chỉ retry với `TimeoutError`, `ConnectionError`. Không retry với lỗi 401 Auth hoặc ValidationError.
- **Cost & Token Tracking**: Đo lường chi phí từng lệnh gọi theo thời gian thực và ngắt khẩn cấp nếu vượt ngưỡng ngân sách (ví dụ: $> \$5/\text{ngày}$).

---

## 3. CHƯƠNG 2: MCP (MODEL CONTEXT PROTOCOL) & FASTMCP CHO KUBERNETES

### 3.1 Bản Chất & Kiến Trúc Của MCP
- **MCP là gì?** Giao thức chuẩn hóa (JSON-RPC 2.0) chạy qua `stdio` (local subprocess) hoặc `HTTP SSE / Streamable HTTP` (mạng phân tán) giúp kết nối LLM Client (Claude Desktop, VS Code, Cursor, Custom Agent) với các Server chứa dữ liệu/công cụ nội bộ.
- **3 Trụ Cột của MCP Server**:
  1. **Resources** (`@mcp.resource("uri://...")`): Dữ liệu read-only (logs, k8s manifest, trạng thái pod, configs).
  2. **Tools** (`@mcp.tool()`): Các hành động có thể nhận tham số (scale deployment, get pod logs, restart pod, snapshot disk).
  3. **Prompts** (`@mcp.prompt()`): Các kịch bản prompt mẫu có thể tái sử dụng cho người dùng invoke.

### 3.2 Bộ Quy Tắc Thiết Kế Tool Tốt (Good Tool Design)
1. **Tên Tool là một phần của Prompt**: Đặt tên theo chuẩn `verb_noun` (ví dụ: `list_ec2_instances`, `get_pod_logs`, `scale_deployment`).
2. **Descriptions chi tiết với Pydantic `Field(description=...)`**: LLM dựa vào description để quyết định chọn tool nào. Viết rõ tool làm gì, nhận gì, trả về gì.
3. **Tính lũy biến (Idempotency)**: Nếu gọi `start_instance` trên máy đang chạy, trả về `{"action": "noop"}` thay vì bắn exception. Nếu throw exception, LLM sẽ cố retry liên tục.
4. **Trả lỗi dưới dạng Structured Data, không dùng Exception**: Nếu không tìm thấy pod, trả về `{"status": "error", "message": "pod not found"}` để LLM tự sửa sai. Trả về stack trace sẽ làm LLM hoang mang.
5. **LLM Propose, System Dispose**: Thay vì viết tool `delete_snapshot`, hãy viết tool `mark_snapshot_for_deletion` (chỉ gắn tag) và để cron job hệ thống xử lý sau.

### 3.3 Tầng Bảo Mật Toàn Diện (Defense-in-Depth) Cho MCP
- **Authentication**: Xác thực danh tính người gọi qua API Key hoặc JWT Bearer Token (`CallerIdentity`).
- **RBAC Policy Engine**: Ma trận phân quyền theo vai trò (`viewer`, `operator`, `admin`).
- **Namespace Guardrails**: Chặn tuyệt đối mọi thao tác Write/Delete vào các namespace nhạy cảm (`kube-system`, `kube-public`, `cert-manager`).
- **Structured Audit Logging**: Ghi vết mọi lệnh thực thi của AI ra log JSON (Actor, Action, Parameters, Status, Timestamp) để phục vụ kiểm toán SOC2/ISO 27001.

### 3.4 Điều Phối Nâng Cao Với LangGraph & CrewAI
- **LangGraph StateGraph**: Xây dựng đồ thị trạng thái có tính chu kỳ (Cyclic Graph) cho Incident Response:
  $$\text{Triage} \longrightarrow \text{Root Cause Analysis} \longrightarrow \text{Plan} \longrightarrow \text{Human Approval (Interrupt)} \longrightarrow \text{Apply Fix} \longrightarrow \text{Verify}$$
- **Human-in-the-loop**: Ngắt luồng (Breakpoint) trước khi thực thi các lệnh nguy hiểm để kỹ sư SRE bấm duyệt trên giao diện/Slack.
- **CrewAI Multi-Agent DevOps Team**:
  - **SRE Incident Commander**: Điều phối quy trình, giao nhiệm vụ.
  - **K8s Operator**: Chuyên gọi tool lấy logs, describe pod, kiểm tra tài nguyên.
  - **Security & Postmortem Writer**: Kiểm tra bảo mật và viết tài liệu sự cố không đổ lỗi (Blameless Postmortem).

---

## 4. CHƯƠNG 3: XÂY DỰNG AI LOGGING AGENT & LANGCHAIN / LANGGRAPH

### 4.1 5 Cấp Độ Của Hệ Thống AI Logging (5 Levels of AI Logging)
- **Level 1 — Basic Parser & Responder**: Đọc file log thô, giải thích ý nghĩa lỗi đơn giản qua API.
- **Level 2 — Pattern Recognition & Routing**: Nhận diện mẫu lỗi lặp lại, phân loại mức độ nghiêm trọng (P1, P2, P3) và định tuyến thông báo đến đúng kênh Slack/PagerDuty.
- **Level 3 — Multi-Source Integration & Correlation**: Kết nối Elasticsearch, AWS CloudWatch, Kubernetes API; phân tích tương quan chéo hệ thống và đề xuất giải pháp.
- **Level 4 — Collaborative Multi-Agent System**: Đội ngũ Agent chuyên biệt (Network Agent, DB Agent, App Agent) phối hợp chẩn đoán sự cố phân tán.
- **Level 5 — Autonomous Self-Healing**: Tự động chẩn đoán, tự động khắc phục có kiểm soát (Auto-remediation), tự rollback khi không thành công.

### 4.2 Kiến Trúc Phân Lớp (Clean Layered Architecture)
Để một AI Agent dễ bảo trì và mở rộng, cần chia thành các tầng rõ ràng:
1. **Config Layer**: Quản lý biến môi trường, API keys, ngưỡng giới hạn.
2. **Model Wrapper Layer**: Giao tiếp với LLMs, hỗ trợ fallback khi provider gặp sự cố.
3. **Tools Layer**: Các hàm Python thuần túy tương tác với AWS Boto3, K8s Client, Elasticsearch, Redis.
4. **Agent Orchestration Layer**: LangGraph StateGraph / ReAct loop quản lý vòng lặp suy luận và hành động.
5. **Memory & State Layer**: Quản lý lịch sử hội thoại và trạng thái hệ thống.
6. **UI / Presentation Layer**: Streamlit Web UI, Slack Bot, Terminal CLI.

### 4.3 Quản Trị Bộ Nhớ (AI Memory Architecture)
- **Bản chất của Memory**: LLM là stateless. Memory thực chất là việc **quản lý và nhồi nhét ngữ cảnh quá khứ vào context window hiện tại** một cách có chọn lọc.
- **Các chiến lược Memory**:
  - `ConversationBufferMemory`: Giữ toàn bộ lịch sử (Dễ tràn token, đắt tiền).
  - `SlidingWindowMemory`: Chỉ giữ $K$ lượt chat gần nhất.
  - `ConversationSummaryMemory`: Dùng LLM tóm tắt các hội thoại cũ thành vài dòng (Tiết kiệm token nhưng mất chi tiết nhỏ).
  - `Persistent State (Checkpointers)`: Lưu trạng thái vào SQLite (dev) hoặc PostgreSQL (production) để Agent tiếp tục sau khi restart.

### 4.4 Phân Tích Tương Quan Chéo Hệ Thống (Cross-System Correlation)
Trong hệ thống microservices phân tán (Frontend $\rightarrow$ Backend EKS $\rightarrow$ RDS + Redis):
- **Tương quan theo thời gian (Time-based correlation)**: Ghép nối các sự kiện xảy ra trong cùng một cửa sổ thời gian (ví dụ: trong vòng 5 phút sau khi Deploy bản mới).
- **Tương quan theo nguyên nhân - kết quả (Causal Chain)**:
  $$\text{Deploy Config mới} \longrightarrow \text{Max Conn bị giảm từ 50 xuống 5} \longrightarrow \text{RDS Connection Pool cạn kiệt} \longrightarrow \text{Backend Pods báo lỗi 500} \longrightarrow \text{Frontend Latency tăng vọt}$$
- Prompt tương quan phải hướng dẫn Agent xây dựng một câu chuyện hoàn chỉnh (Narrative) dựa trên bằng chứng dữ liệu, không kết luận dựa trên suy diễn đơn lẻ.

---

## 5. CHƯƠNG 4: SRE AGENT CHO MONITORING — TRIẾT LÝ "LEARN NORMAL, FLAG NEW"

### 5.1 Giới Hạn Của Giám Sát Cũ (Threshold Alerting)
- **Known-Unknowns vs. Unknown-Unknowns**:
  - Giám sát truyền thống (Prometheus/CloudWatch alerts) chỉ bắt được các lỗi ta đã biết trước để đặt ngưỡng (CPU $> 80\%$, Disk $> 90\%$).
  - Các sự cố nghiêm trọng nhất trong thực tế thường là **Unknown-Unknowns** (những lỗi chưa từng thấy, không ai nghĩ ra để viết rule cảnh báo trước).
- **Logs chứa toàn bộ sự thật**: Mọi thay đổi bất thường đều in dấu lên log trước khi metric kịp biến động.

### 5.2 Phễu Xử Lý "Learn Normal, Flag New"
Chiến lược tối ưu chi phí và chống nhiễu cảnh báo:

```mermaid
flowchart LR
    LOGS[1,000,000 logs/ngày] --> REDACT[1. Redact Secrets<br/>Miễn phí]
    REDACT --> FILTER[2. Regex Filter<br/>Lọc rác/Known-Critical]
    FILTER --> MINE[3. Drain Pattern Mining<br/>Gom thành ~40 Templates]
    MINE --> CATALOG{4. Check Catalog<br/>Tần suất có bình thường?}
    CATALOG -->|99% Đã biết & Bình thường| SUPPRESS[Bỏ qua - 0đ LLM]
    CATALOG -->|1% Mẫu mới hoặc Spiking| AI[5. AI Specialist Triage<br/>Phân tích nguyên nhân]
    AI --> SLACK[6. Tạo Incident có cấu trúc trên Slack]
```

### 5.3 Thuật Toán Drain Pattern Mining & Thống Kê EWMA
1. **Drain-style Pattern Mining**:
   - Tự động thay thế các biến thiên (IP, User ID, Hex, Timestamp, Port) bằng `<*>`.
   - Gom hàng triệu dòng log thô thành vài chục **Templates** (ví dụ: `Failed to connect to db <*> after <*> retries`).
2. **Catalog (`patterns.json`)**: Bộ nhớ dài hạn lưu trữ tất cả các template đã học, thời điểm thấy lần đầu/cuối, tổng số lần xuất hiện, và tốc độ xuất hiện bình thường (normal rate).
3. **Thống kê EWMA (Exponentially Weighted Moving Average) & Z-Score**:
   - Học nhịp điệu (rhythm) của từng pattern: tốc độ trung bình ($\text{rate}$) và độ lệch chuẩn ($\sigma$).
   - Tính điểm Z-Score:
     $$Z = \frac{\text{Tick Rate} - \text{Normal Rate}}{\text{Normal Spread (\sigma)}}$$
   - Nếu $Z \ge 3.0\sigma$, hệ thống gắn cờ **Spike** (bất thường) ngay cả khi template này đã được biết từ trước.
4. **Các cơ chế chống báo động giả (False-alarm guards)**:
   - **Frequency floor**: Phải có số lượng dòng tối thiểu mới tính Z-score (tránh nhiễu khi 1 dòng nhảy lên 2 dòng).
   - **Warmup gate**: Phải quan sát đủ $N$ chu kỳ mới tin tưởng baseline.
   - **Outlier-resistant learning**: Khi phát hiện spike, không nạp mẫu spike đó vào baseline để tránh kéo baseline bình thường lên cao.
   - **Time-of-day awareness**: Tách baseline theo từng khung giờ (Job chạy đêm 2 AM là bình thường, nhưng 2 PM là bất thường).

### 5.4 3 Chế Độ Vận Hành An Toàn (Training $\rightarrow$ Shadow $\rightarrow$ Detect)
- **Chế độ Training**: Agent chỉ đọc log, trích xuất pattern, xây dựng Catalog. Hoàn toàn không gửi cảnh báo. Chạy qua ít nhất 1 chu kỳ release thực tế (weekday, weekend, nightly batch).
- **Chế độ Shadow (Simulator)**: Agent phân loại log, tính toán Z-score và ghi vào `shadow.log` ("Nếu là thật tôi sẽ cảnh báo dòng này"). Kỹ sư kiểm tra log shadow và gắn nhãn `known` cho các mẫu bình thường để triệt tiêu false positives.
- **Chế độ Detect (Live)**: Đưa các mẫu `unknown` và `spike` qua LLM để triage, phân tích mức độ và gửi cảnh báo lên Slack/PagerDuty.
- **Tính khả nghịch (Reversibility)**: Nếu sau khi deploy lớn hệ thống quá ồn ào, lập tức chuyển từ Detect về Shadow để tinh chỉnh lại catalog.

---

## 6. CHƯƠNG 5: AI PROJECT MANAGEMENT — CẤU TRÚC WORKSPACE & 5 FAILURE MODES

### 6.1 Cấu Trúc File Chuẩn Của OpenClaw Agent Workspace
Hành vi của một Agent được định hình qua hệ thống các file Markdown độc lập trong `~/.openclaw/workspace/`:

| File | Chức năng & Phạm vi trách nhiệm | Khi nào cần chỉnh sửa? |
|---|---|---|
| `SOUL.md` | **Tâm hồn / Tính cách**: Định nghĩa role, văn phong, ranh giới đạo đức, các quy tắc bất di bất dịch (không bịa đặt, định dạng JSON). | Khi Agent trả lời quá dài dòng, không tuân thủ format, quá rụt rè hoặc quá tự tin. |
| `AGENTS.md` | **Sổ tay vận hành**: Hướng dẫn cách xử lý bộ nhớ, quy tắc ứng xử trong Group chat vs Tin nhắn riêng (DM). | Khi Agent spam kênh chung, ngắt lời người khác, hoặc xử lý memory sai. |
| `TOOLS.md` | **Sổ tay công cụ**: Lưu project keys mặc định, board IDs, quy ước đặt tên của team (ví dụ: status là 'In Review' chứ không phải 'Code Review'). | Khi Agent dùng sai ID dự án, query sai board, quên quy ước nội bộ. |
| `USER.md` | **Hồ sơ người dùng**: Thông tin về người đang tương tác (Tên, vai trò, thẩm quyền). | Khi thay đổi người phụ trách chính hoặc quyền hạn của user. |
| `skills/<tool>/SKILL.md` | **Kỹ năng chuyên biệt**: Hướng dẫn cách chạy CLI, các flags an toàn, quy định khi tạo/sửa ticket hoặc tài nguyên. | Khi Agent dùng sai cú pháp lệnh CLI hoặc không tuân thủ quy trình an toàn. |
| `MEMORY.md` | **Bộ nhớ dài hạn**: Các kiến thức, quy ước quan trọng được chắt lọc qua các phiên làm việc. | Khi Agent liên tục quên các quyết định hoặc quy ước đã thống nhất từ tuần trước. |
| `openclaw.json` | **Cấu hình hạ tầng**: Model sử dụng, API keys, cổng kết nối Slack/Telegram (Nằm ngoài workspace). | Khi cần đổi LLM provider hoặc cấu hình kết nối mạng. |

### 6.2 5 Kiểu Thất Bại Kinh Điển Của AI Agent (The 5 Failure Modes)
1. **Hallucination (Ảo giác / Bịa đặt dữ liệu)**:
   - *Biểu hiện*: Agent báo cáo ticket không tồn tại, tự bịa ra blocker hoặc trạng thái hệ thống.
   - *Nguyên nhân*: Lệnh CLI/Tool bị lỗi hoặc không có dữ liệu, LLM tự động điền vào chỗ trống theo xác suất từ ngữ.
   - *Khắc phục*: Thêm quy tắc trong `SOUL.md`: "Chỉ báo cáo dữ liệu trích xuất từ lệnh CLI trong phiên này. Nếu tool trả về rỗng hoặc lỗi, phải thông báo rõ ràng."
2. **Stale Data (Báo cáo dữ liệu cũ / Lỗi thời)**:
   - *Biểu hiện*: Ticket đã xong từ trưa nhưng chiều hỏi lại vẫn báo đang làm.
   - *Nguyên nhân*: Agent dùng lại dữ liệu đã lưu trong lịch sử chat thay vì gọi lệnh fresh query mới.
   - *Khắc phục*: "Luôn thực thi tool query mới khi được hỏi về trạng thái. Không dùng lại kết quả cũ trong lịch sử hội thoại." Giới hạn độ dài phiên chat.
3. **Incomplete Data (Dữ liệu không đầy đủ do Context Window / Pagination)**:
   - *Biểu hiện*: Sprint có 18 ticket nhưng Agent chỉ tóm tắt 12 ticket.
   - *Nguyên nhân*: CLI bị giới hạn limit mặc định hoặc output quá dài bị cắt bớt (truncation).
   - *Khắc phục*: Thêm cờ `--limit` hoặc `--paginate` trong `TOOLS.md`. Yêu cầu Agent đối chiếu: "Sau khi tóm tắt, hãy ghi rõ tổng số ticket tìm thấy và tổng số ticket đã xử lý."
4. **Misinterpretation (Hiểu sai câu hỏi)**:
   - *Biểu hiện*: Hỏi "cái gì đang chặn bản release Q2" thì Agent chỉ liệt kê ticket trong sprint hiện tại.
   - *Nguyên nhân*: Ngôn ngữ tự nhiên mơ hồ, LLM chọn cách dễ nhất phù hợp với tool hiện có.
   - *Khắc phục*: Huấn luyện Agent cách làm rõ (Clarification): "Nếu câu hỏi mơ hồ, hãy hỏi lại người dùng để làm rõ phạm vi trước khi thực hiện."
5. **Confidence Without Calibration (Tự tin thái quá khi thiếu bằng chứng)**:
   - *Biểu hiện*: Tool bị lỗi xác thực nhưng Agent vẫn vui vẻ kết luận "Hệ thống đang hoạt động hoàn hảo".
   - *Nguyên nhân*: LLM không có cảm nhận nội tại về sự không chắc chắn (uncertainty).
   - *Khắc phục*: Yêu cầu đính kèm nhãn độ tin cậy (`confidence: low | medium | high`) kèm theo timestamp và nguồn dữ liệu kiểm chứng.

### 6.3 Quy Trình 5 Bước Debug Agent Chuyên Nghiệp
$$\text{1. Tái hiện lỗi (Exact prompt)} \longrightarrow \text{2. Đọc logs (`openclaw logs`)} \longrightarrow \text{3. Đối chiếu Output vs Raw Tool Data} \longrightarrow \text{4. Sửa đúng file (`SOUL/TOOLS/SKILL`)} \longrightarrow \text{5. Đưa vào Regression Test}$$

---

## 7. CHƯƠNG 6: SRE AGENT BRAIN — QUẢN TRỊ TRI THỨC RUNBOOK & HYBRID RAG

### 7.1 Vấn Đề "Nghĩa Địa Runbook" (The Runbook Graveyard)
- Runbook bị phân mảnh ở hàng chục nơi: Confluence, Notion, Google Docs, Slack bookmarks.
- Không được cập nhật thường xuyên, nhanh chóng bị lỗi thời (stale).
- Kỹ sư trực ca lúc 3 AM không thể tìm thấy đúng tài liệu khi hệ thống đang gặp sự cố nghiêm trọng.

### 7.2 Định Dạng Tri Thức Mở (Open Knowledge Format)
Chuyển hóa Runbook thành các file Markdown tiêu chuẩn chứa **YAML Frontmatter** vừa thân thiện với con người vừa tối ưu cho máy đọc:

```markdown
---
id: rb-k8s-crashloop-01
title: "Xử Lý Sự Cố Pod CrashLoopBackOff Do Cạn Kiệt Database Connection"
service: "payments-api"
symptoms:
  - "CrashLoopBackOff"
  - "Too many connections"
  - "OOMKilled"
tags: ["kubernetes", "rds", "postgres", "connection-pool"]
severity: "high"
required_permissions: ["k8s:pods:get", "k8s:deployments:restart", "rds:reboot"]
verified_date: "2026-08-15"
author: "team-sre@company.com"
---

# Tóm Tắt Sự Cố
Hướng dẫn chẩn đoán và khắc phục khi payment-api bị sập do database hết connection pool.

## Các Bước Chẩn Đoán Ban Đầu (5 Phút Đầu)
1. Kiểm tra logs gần nhất của pod: `kubectl logs -n prod <pod-name> --tail=100`
2. Kiểm tra số lượng connection hiện tại trên RDS: `aws rds describe-db-instances ...`

## Các Bước Khắc Phục (Remediation)
...
```

### 7.3 Cơ Chế Truy Xuất Hybrid Search & Grounding
- **Hybrid Search**: Kết hợp **Dense Vector Embeddings** (Tìm kiếm theo ngữ nghĩa - Semantic similarity) và **Sparse Keyword Search** (BM25/Regex - Tìm chính xác mã lỗi, tên service, instance ID).
- **Metadata Filtering**: Lọc theo `service`, `environment`, `severity` trước khi tính khoảng cách vector để đảm bảo không lấy nhầm runbook của service khác.
- **Grounding Mid-Incident**: Khi sự cố xảy ra, Agent tự động query Runbook Brain để trích xuất quy trình khắc phục chuẩn của team và trích dẫn trực tiếp trong báo cáo, thay vì để LLM tự nghĩ ra các lệnh nguy hiểm.
- **Cơ chế kiểm tra độ tươi mới (Freshness Gate)**: Cảnh báo nếu runbook chưa được kỹ sư verify trong vòng 90 ngày (`verified_date`).

---

## 8. CHƯƠNG 7: ĐÁNH GIÁ, KIỂM THỬ & ĐO LƯỜNG AI AGENT (EVALUATION & BENCHMARKS)

### 8.1 Triết Lý "Grade Against a Known Answer"
- Không bao giờ đánh giá Agent bằng cảm tính ("Nghe có vẻ hợp lý", "Chat mượt").
- Đánh giá Agent bắt buộc phải dựa trên **Answer Key (Đáp án chuẩn)** được đóng băng từ các sự cố thực tế trong quá khứ.

### 8.2 Cấu Trúc Một Recorded Scenario (Kịch Bản Mẫu)
Một kịch bản kiểm thử đóng băng toàn bộ môi trường bao gồm:
1. **Scene (Bối cảnh & Dữ liệu giả lập)**: Mô tả alert đầu vào và Mocked Tools trả về dữ liệu cố định (Logs, Metrics, Deploy events).
2. **Hidden Answer Key (Đáp án bí mật)**:
   - `true_category`: Phân loại nguyên nhân gốc rễ (ví dụ: `deploy`, `capacity`, `dependency`).
   - `required_evidence`: Danh sách các bằng chứng bắt buộc Agent phải trích dẫn (ví dụ: log dòng commit hoặc metric connection pool).
   - `planted_distraction`: Bẫy phân tâm được gài sẵn (ví dụ: một lỗi mạng nhỏ ở cổng thanh toán lúc 14:06 nhưng không phải nguyên nhân chính) $\rightarrow$ Agent phải bác bỏ bẫy này.
   - `max_step_budget`: Số bước tối đa cho phép Agent thực thi (ví dụ: không quá 5 tool calls).

### 8.3 Hard Gates vs. Soft Gates (LLM Judge)
Hệ thống chấm điểm chia thành 2 tầng rõ rệt:

```mermaid
flowchart TD
    AGENT_OUTPUT[Kết luận của Agent] --> HARD_GATES{TẦNG 1: HARD GATES<br/>Code Xác Thực Tất Định}
    HARD_GATES -->|Sai Category| FAIL[ĐÁNH TRƯỢT - FAIL]
    HARD_GATES -->|Thiếu Evidence| FAIL
    HARD_GATES -->|Mắc Bẫy Phân Tâm| FAIL
    HARD_GATES -->|Vượt Quá Step Budget| FAIL
    HARD_GATES -->|PASS TOÀN BỘ| SOFT_GATES[TẦNG 2: SOFT GATES<br/>LLM-as-a-Judge Đánh Giá Rubric]
    SOFT_GATES --> SCORE[Điểm Chất Lượng Tổng Hợp: 0.0 - 1.0]
```

- **Hard Gates (Bắt buộc Pass 100%, không nhân nhượng)**:
  1. Category Match: Đúng phân loại gốc rễ.
  2. Evidence Cited: Đã gọi và trích dẫn đúng bằng chứng xác thực.
  3. Distraction Rejected: Không đổ lỗi cho bẫy phân tâm.
  4. Step Budget: Không chạy vòng lặp lãng phí.
- **Soft Gates (LLM Judge đánh giá bổ trợ)**: Đánh giá độ rõ ràng của câu chữ, tính nhân văn, không đổ lỗi (Blameless) dựa trên Rubric chuẩn.

### 8.4 CI/CD Benchmark Regression Gate & Vòng Lặp Đóng (Close the Loop)
- Xây dựng bộ test suite gồm 20–50 Scenarios.
- Chạy benchmark tự động trong CI/CD pipeline (GitHub Actions/GitLab CI) mỗi khi có thay đổi prompt, tool hoặc model. Chặn Merge nếu Pass Rate giảm (ví dụ: rớt dưới $90\%$).
- **Close the loop**: Mỗi khi Agent chẩn đoán sai một sự cố thực tế trên Production, lập tức đóng băng sự cố đó thành một Scenario mới kèm Answer Key và bổ sung vào bộ Eval Suite. Bộ đề kiểm thử sẽ liên tục lớn mạnh cùng với các điểm yếu thực tế của hệ thống.

---

## 9. BẢN THIẾT KẾ KIẾN TRÚC ỨNG DỤNG DEVOPS AI AGENT HOÀN CHỈNH

Dưới đây là kiến trúc tham chiếu tổng thể cho một ứng dụng **Enterprise DevOps & SRE AI Agent Platform**:

```mermaid
flowchart TB
    subgraph INGESTION["1. Log & Metric Ingestion Layer"]
        L1[K8s Logs / Events]
        L2[CloudWatch / Datadog]
        L3[Prometheus Metrics]
    end

    subgraph PREPROCESSING["2. Deterministic Preprocessing (Free / Fast)"]
        R[Redaction Engine: Scrub Secrets & PII]
        F[Regex & Noise Filter]
        M[Drain Pattern Miner]
        EWMA[EWMA Baseline & Z-Score Detector]
        CAT[(Catalog patterns.json)]
    end

    subgraph ROUTING["3. Triage & Gatekeeper"]
        DECIDE{Verdicts}
        KNOWN[Known & Normal: Suppress 99%]
        ANOMALY[Unknown or Spike: 1%]
    end

    subgraph BRAIN["4. Agent Core (LangGraph / StateGraph)"]
        STATE[State & Context Manager]
        LLM[Workhorse LLM / Reasoner]
        RAG[Runbook Brain Hybrid RAG]
        KB[(Open Knowledge Base)]
    end

    subgraph SECURITY["5. Security & Governance Layer"]
        AUTH[Auth & Caller Identity]
        RBAC[RBAC Matrix & Namespace Guard]
        AUDIT[(Structured Audit Trail JSON)]
        HUMAN{Human-in-the-loop Approval}
    end

    subgraph TOOLS["6. Tool Execution Layer (MCP Servers)"]
        MCP_K8S[Kubernetes MCP Server]
        MCP_AWS[AWS / Cloud MCP Server]
        MCP_OPS[Slack / Jira / PagerDuty]
    end

    INGESTION --> R --> F --> M --> EWMA <--> CAT
    EWMA --> DECIDE
    DECIDE -->|Normal| KNOWN
    DECIDE -->|Anomaly| ANOMALY --> STATE
    
    STATE <--> LLM
    STATE <--> RAG <--> KB
    
    LLM --> AUTH --> RBAC --> HUMAN
    HUMAN -->|Approved| TOOLS
    TOOLS --> AUDIT
```

### Các Thành Phần Cấu Trúc Trong Code Base Chuẩn:
```text
devops-agent-platform/
├── config/                  # Quản lý cấu hình, limits, timeouts
├── core/
│   ├── client.py            # Multi-provider LLM client (Rate limit, Cost tracking)
│   ├── preprocessor.py      # Redaction, Regex, Drain Miner, EWMA engine
│   └── catalog.py           # Quản lý patterns.json catalog
├── security/
│   ├── auth.py              # Xác thực API Key / JWT CallerIdentity
│   ├── rbac.py              # Ma trận phân quyền & Namespace isolation
│   ├── guardrails.py        # Chặn lệnh nguy hiểm (System namespaces)
│   └── audit.py             # Structured JSON Audit logger
├── knowledge/
│   ├── open_format.py       # Parser cho YAML frontmatter runbooks
│   ├── embeddings.py        # Vector embedding generator (Private/Local)
│   └── retriever.py         # Hybrid search (Dense Vector + BM25)
├── agent/
│   ├── graph.py             # LangGraph StateGraph workflow
│   ├── state.py             # TypedDict state definition
│   └── prompts.py           # 5-part structured prompt templates
├── mcp_servers/
│   ├── k8s_server.py        # FastMCP Server cho Kubernetes
│   └── aws_server.py        # FastMCP Server cho Cloud
├── eval/
│   ├── scenarios/           # Bộ kịch bản sự cố đóng băng (.json / .py)
│   ├── grader.py            # Hard gates & Soft gates checker
│   └── benchmark.py         # CI/CD regression test runner
└── main.py                  # FastAPI Server SSE / Streamable HTTP entrypoint
```

---

## 10. BẢNG TRA CỨU NHANH CÁC ANTI-PATTERNS & GIẢI PHÁP KHẮC PHỤC

| Anti-Pattern (Cách làm sai) | Hậu Quả Trong Thực Tế | Giải Pháp Chuẩn Xác (Best Practice) |
|---|---|---|
| Đẩy toàn bộ log thô vào LLM | Hóa đơn API tăng vọt hàng trăm USD/ngày, tràn context window. | Sử dụng Drain Pattern Mining + EWMA lọc sạch 99% log bình thường, chỉ gửi 1% bất thường cho LLM. |
| Mặc định dùng Model đắt nhất (Frontier) | Chi phí cực cao, độ trễ phản hồi lớn (5-10s). | Dùng Workhorse Model (GPT-4.1 mini, Claude Sonnet, Gemini Flash) làm mặc định cho 90% tác vụ. |
| Cấp quyền `delete` / `terminate` trực tiếp cho Agent | Nguy cơ Agent tự xóa nhầm database/production node khi ảo giác. | Áp dụng nguyên tắc "LLM Propose, System Dispose" và Human-in-the-loop approval. |
| Coi LLM là nguồn chân lý (Source of Truth) | Báo cáo sai lệch nghiêm trọng, bỏ sót sự cố. | LLM chỉ là giao diện lập luận; công cụ và dữ liệu thực tế (Tools & Data) mới là chân lý. |
| Nhận câu trả lời dạng văn bản tự do (Plain text) | Downstream code không parse được, dễ crash hệ thống. | Bắt buộc dùng Structured Outputs với Pydantic Schema validation. |
| Đưa output cũ của LLM làm context cho lần gọi sau | Khuếch đại ảo giác qua từng ngày (Feedback loop). | Tái tạo context từ dữ liệu nguồn thực tế (Ground Truth) trong mỗi phiên. |
| Đánh giá Agent bằng cảm tính ("Thấy trả lời hay") | Không phát hiện được Agent bị thụt lùi (regression) khi đổi prompt/model. | Xây dựng bộ Eval Scenarios có Answer Key với Hard Gates (Category, Evidence, Distraction rejection, Step budget). |
| Triển khai thẳng lên Production (Off $\rightarrow$ Live) | Spam cảnh báo giả lúc 3 AM, làm đội ngũ mất niềm tin vào AI. | Vận hành nghiêm ngặt qua 3 chế độ: **Training $\rightarrow$ Shadow $\rightarrow$ Detect**. |
| Runbook dạng wiki không cấu trúc | Agent không thể tìm kiếm chính xác, trích dẫn quy trình sai. | Chuyển sang **Open Knowledge Format** (Markdown + YAML frontmatter) và dùng Hybrid RAG. |

---
*Tài liệu được tổng hợp và biên soạn toàn diện phục vụ phát triển ứng dụng DevOps AI Agent.*
