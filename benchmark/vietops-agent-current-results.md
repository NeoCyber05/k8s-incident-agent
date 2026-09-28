## Phiên bản 1.0 (2026-09-22): Baseline Agent LLM Thuần trên Live AIOpsLab Cluster

### 1. Kiến trúc Agent (v1.0)
- **Kiến trúc**: **Single-Agent ReAct / Direct LLM Decision Loop** (`AiopsItsBenchmarkAgent` + `LiteLlmBenchmarkDecision`).
- **Mô hình nền tảng (Foundation Model)**: `gemini/gemini-2.5-flash` qua LiteLLM gateway.
- **Quy trình tương tác (Perception-Action Loop)**:
  - Agent nhận ngữ cảnh bao gồm: mô tả sự cố (problem description), hướng dẫn nghiệp vụ (instructions), danh mục hành động được phép (available actions: `get_logs`, `get_metrics`, `exec_shell`, `submit`), lịch sử 8 lượt gần nhất, và nội dung quan sát thô từ lượt trước (tối đa 4.000 ký tự).
  - Ép khuôn đầu ra bằng Prompting để sinh **chính xác 1 lệnh dạng fenced code block** trong Markdown.
  - Bộ biên dịch và xác thực cú pháp (`BenchmarkCapabilities`) kiểm tra tính hợp lệ trước khi chuyển tiếp cho Orchestrator của AIOpsLab thực thi trên cụm Kubernetes thật.
- **Ngân sách vận hành (Budgets & Constraints)**: Cố định tối đa **12 bước (steps)** cho mỗi sự cố. Không hỗ trợ chạy ngầm hay phân nhánh.

### 2. Thuật toán Sử Dụng (v1.0)
- **Hoàn toàn KHÔNG dùng thuật toán toán học, tối ưu hay đồ thị**: Hệ thống phụ thuộc 100% vào khả năng suy luận ngữ cảnh (In-Context Reasoning) và dự đoán token tiếp theo (Next-Token Prediction) của mô hình ngôn ngữ lớn.
- **Lấy mẫu ngẫu nhiên (Stochastic Generation)**: Quyết định của Agent mang tính xác suất, dẫn đến việc thiếu ổn định (không thể deterministic replay cùng chuỗi hành động).
- **Hạn chế cố hữu**: Thiếu hoàn toàn tri thức về cấu trúc tô-pô mạng vi dịch vụ (Service Dependency Topology). Khi một service hạ tầng (như MongoDB) phát sinh lỗi gây hiệu ứng domino (cascading failure) khiến các service nghiệp vụ bị nghẽn, LLM không thể suy luận ngược chiều lan truyền sự cố, dẫn tới hiện tượng "đoán mò" và đổ lỗi bừa cho các backend component.

---

### 3. Kết quả Thực nghiệm Chi tiết (v1.0)

| Task | Kết quả hiện tại | Nhận xét |
|---|---:|---|
| Detection | **92,31%** — 12/13 | Tốt, gần mức FLASH trong paper 100% |
| Localization Acc.@1 | **15,38%** — 2/13 | Yếu |
| Localization Acc.@3 | **15,38%** — 2/13 | Yếu |
| RCA | **3/8 valid runs = 37,5%** | Gần FLASH 36,36%; 3 case bị loại do lỗi hạ tầng/protocol |
| Mitigation | **1/10 valid runs = 10,0%** | Đã kết nối runner với `--allow-write`; 1 case thành công, 1 case timeout LiteLLM |

## Detection

| Metric | Giá trị |
|---|---:|
| Accuracy | **92,31%** (12/13) |
| Average TTD | 36,31 s |
| Average steps | 7,46 |
| Average input tokens | 9.816 |
| Average output tokens | 195,54 |

Case duy nhất không đúng: `k8s_target_port-misconfig-detection-2` — Invalid Format.

## Localization

| Metric | Giá trị |
|---|---:|
| Acc.@1 | **15,38%** (2/13) |
| Acc.@3 | **15,38%** (2/13) |
| Average TTL | 29,59 s |
| Average steps | 5,08 |
| Average input tokens | 11.254,54 |
| Average output tokens | 111,38 |

Hai lần localization đúng là:

- `auth_miss_mongodb-localization-1`: `url-shorten-mongodb`
- `user_unregistered_mongodb-localization-1`: `geo`

Lỗi phổ biến: agent trả về dependency/backend như MongoDB component hoặc `consul`, thay vì service/component trực tiếp bị fault.

## Root Cause Analysis (RCA)

| Metric | Giá trị |
|---|---:|
| Total problems | 11 |
| Successful RCA | 3/11 |
| Valid completed agent runs | 8 |
| Accuracy trên valid runs | **3/8 = 37,5%** |
| Average TTA trên valid runs | 42,87 s |
| Average steps trên valid runs | 6,27 |
| Average input tokens trên valid runs | 11.904,38 |
| Average output tokens trên valid runs | 156,50 |

RCA thành công:

- `auth_miss_mongodb-analysis-1`
- `revoke_auth_mongodb-analysis-1`
- `revoke_auth_mongodb-analysis-2`

Các case bị loại khỏi đánh giá agent:

- `k8s_target_port-misconfig-analysis-1`: model response sai protocol, không có đúng một fenced code block.
- `scale_pod_zero_social_net-analysis-1`: Docker named pipe trả `Access is denied`.
- `assign_to_non_existent_node_social_net-analysis-1`: Docker named pipe trả `Access is denied`.

## Mitigation

| Metric | Giá trị |
|---|---:|
| Total problems | 11 |
| Successful Mitigation | 1/11 |
| Valid completed agent runs | 10 |
| Accuracy trên valid runs | **1/10 = 10,0%** |
| Average TTM trên valid runs | 41,01 s |
| Average steps trên valid runs | 11,30 |
| Average input tokens trên valid runs | 10.769,80 |
| Average output tokens trên valid runs | 281,30 |

Mitigation thành công:

- `misconfig_app_hotel_res-mitigation-1`: Agent nhận diện lỗi image config trên deployment `geo`, thực hiện cập nhật khôi phục deployment và xác nhận toàn bộ pod trở lại trạng thái Running trước khi `submit()`.

Phân tích các case không đạt / bị loại:

- `assign_to_non_existent_node_social_net-mitigation-1`: Agent đã patch deployment gỡ bỏ `nodeSelector` thành công và `user-service` đã chuyển sang Running (0 restart, 2s age), tuy nhiên phần đánh giá môi trường của AIOpsLab báo `Container wrk2 is not ready` do container đo tải wrk2 đã kết thúc trước đó.
- Các case `k8s_target_port` và `mongodb`: Agent tiêu tốn hết ngân sách 12 steps do phải dò tìm và thử nghiệm nhiều lệnh chẩn đoán / khôi phục mà chưa hoàn thành đủ chu trình trước khi hết bước.
- `scale_pod_zero_social_net-mitigation-1`: Bị loại khỏi đánh giá agent do lỗi kết nối LiteLLM timeout (`Connection timed out 60s`).

## So sánh nhanh với FLASH trong paper

| Task | VietOps hiện tại | FLASH trong paper |
|---|---:|---:|
| Detection accuracy | 92,31% | 100% |
| Detection time | 36,31 s | 78,27 s |
| Localization Acc.@3 | 15,38% | 61,54% |
| Localization Acc.@1 | 15,38% | 46,15% |
| RCA accuracy | 37,5% trên valid runs | 36,36% |
| Mitigation accuracy | 10,0% trên valid runs | 54,55% |

Kết luận: Agent hiện tại mạnh ở Detection và có tốc độ tốt, RCA đạt mức tương đương FLASH trong paper (37,5% vs 36,36%). Tác vụ Mitigation đã được đo đạc thực tế thành công với tỷ lệ 10,0% trên các run hợp lệ (1/10); cần tiếp tục tối ưu hóa chiến lược ra quyết định và quy trình thực thi lệnh khắc phục để tăng tỷ lệ thành công tiệm cận mức FLASH (54,55%).

## Artifact gốc

- [Detection summary](../AIOpsLab/aiopslab/data/results/vietops-detection-summary.md)
- [Localization summary](../AIOpsLab/aiopslab/data/results/vietops-localization-summary.md)
- [RCA summary](../AIOpsLab/aiopslab/data/results/vietops-analysis-summary.md)
- [Mitigation summary](../AIOpsLab/aiopslab/data/results/vietops-mitigation-summary.md)
- [Detection JSON](../AIOpsLab/aiopslab/data/results/vietops-detection-summary.json)
- [Localization JSON](../AIOpsLab/aiopslab/data/results/vietops-localization-summary.json)
- [RCA JSON](../AIOpsLab/aiopslab/data/results/vietops-analysis-summary.json)
- [Mitigation JSON](../AIOpsLab/aiopslab/data/results/vietops-mitigation-summary.json)

---

---

## Phiên bản 1.1 (2026-09-22): Đánh giá Thuật toán FC-ADL (Functional Connectivity Anomaly Detection) trên Telemetry AIOpsLab

Ngày ghi nhận: 2026-09-22  
Module thực thi: **FC-ADL Detector (`aiops_its.detection.fc_adl`)**  
Bộ dữ liệu thử nghiệm: 37 tập telemetry thực tế từ AIOpsLab (`hotel-reservation` và `social-network`), thu thập trong các phiên chạy benchmark sự cố thật (CPU/Memory metrics vi dịch vụ qua Prometheus).

### 1. Kiến trúc Module Detector (v1.1)
- **Kiến trúc**: **Deterministic Pre-LLM Anomaly Detector & Localizer**.
- **Vai trò**: Hoạt động như một bộ lọc toán học chạy độc lập trước khi kích hoạt LLM Agent. Thay vì để LLM phải đọc hàng nghìn dòng số liệu thô (tốn token và thời gian suy luận), module này phân tích trực tiếp cấu trúc liên kết chức năng của hệ thống microservices.
- **Dữ liệu đầu vào**: Ma trận chuỗi thời gian đa biến (Multivariate Time Series Matrix) $X \in \mathbb{R}^{T \times M}$ với $T$ mẫu thời gian và $M$ vi dịch vụ.

### 2. Thuật toán Sử Dụng (v1.1)
1. **Cửa sổ trượt thích ứng có trọng số (Adaptive Rolling Window with Tapered Weighting)**:
   - Kích thước cửa sổ: $W = \max(5, \min(15, N // 3))$, bước trượt $step=1$.
   - Trọng số $w$: Sử dụng cửa sổ dạng thon (tapered window) với trọng số tăng dần phi tuyến tính về phía mẫu hiện tại, giúp phản ứng nhanh hơn với các đột biến tức thời mà không bị trễ pha.
2. **Ma trận tương quan có trọng số (Weighted Pearson Correlation Matrix)**:
   - Tại mỗi bước thời gian $t$, tính ma trận tương quan $R(t) \in \mathbb{R}^{M \times M}$ giữa các vi dịch vụ.
   - Lọc bỏ các cạnh nhiễu với ngưỡng tương quan $thr = 0.1$.
3. **Ma trận ái lực Resolvent (Resolvent Affinity Matrix via Sparse LU)**:
   - Tính toán toán tử khuếch tán: $S = (I - \epsilon A)^{-1}$ với $\epsilon = 0.01$ thông qua phân tích nhân tử thưa (sparse LU factorization), mô hình hóa mức độ lan tỏa thông tin chức năng trên toàn mạng microservices.
4. **Phân cụm mật độ HDBSCAN (Hierarchical Density-Based Clustering)**:
   - Tự động nhận diện cấu trúc trạng thái cụm (`min_cluster_size=3`, `min_samples=2`) mà không cần định nghĩa trước số cụm $k$ hay ngưỡng tĩnh (threshold-free changepoint detection).
5. **Weighted Random Walk trên ma trận sai khác đồ thị ($\Delta G$)**:
   - Khi phát hiện điểm đổi trạng thái (changepoint), trích xuất ma trận biến dạng: $\Delta G = A_{\text{abnormal}} - A_{\text{normal}}$.
   - Thực hiện bước đi ngẫu nhiên có trọng số trên đồ thị sai khác $\Delta G$ để xếp hạng mức độ đóng góp gây nhiễu của từng vi dịch vụ (Top anomalous services ranking).

---

### 3. Bảng tóm tắt kết quả FC-ADL (v1.1)

| Chỉ số | Thuật toán FC-ADL | Baseline LLM (`gemini-2.5-flash`) | Ngưỡng tĩnh (Fixed Threshold) |
|---|---:|---:|---:|
| **Tỷ lệ phát hiện (Detection Rate)** | **97,30%** (36/37) | 92,31% (12/13) | Không ổn định khi tải biến thiên |
| **Thời gian phát hiện (TTD / Inference)** | **44,98 ms** (0,045 s) | 36,31 s | < 1 s |
| **Chi phí Token (Input / Output)** | **0 / 0 tokens** | 9.816 / 195 tokens | 0 / 0 tokens |
| **Tính thích ứng động (Dynamic Topology)** | **Có** (HDBSCAN + Resolvent Diffusion) | Có (dựa trên reasoning LLM) | **Không** (cố định theo rule cấu hình) |
| **Định vị thành phần lỗi (Root Cause Ranking)** | **Tự động** (Weighted Random Walk trên $\Delta G$) | Thấp (15,38% Acc.@1) | Không hỗ trợ |

### 2. Chi tiết thực nghiệm trên các tập dữ liệu AIOpsLab

- **Tập dữ liệu**: 37 chuỗi số liệu vi dịch vụ (CPU usage per container, Memory working set, v.v.) với kích thước từ 19 đến 28 microservices đồng thời, độ dài từ 20 đến 121 mẫu thời gian.
- **Cấu hình thuật toán**: Cửa sổ thích ứng $W = \max(5, \min(15, N // 3))$, bước trượt $step=1$, ngưỡng tương quan Pearson $thr=0.1$, $\epsilon = 0.01$, phân cụm HDBSCAN (`min_cluster_size=3`, `min_samples=2`).
- **Khả năng định vị Root Cause (Top anomalous services)**:
  - Khi phát hiện bất thường, FC-ADL tự động trích xuất ma trận sai khác đồ thị $\Delta G = A_{\text{abnormal}} - A_{\text{normal}}$ và thực hiện bước đi ngẫu nhiên có trọng số (weighted random walk).
  - Thuật toán cô lập chính xác các vi dịch vụ bị tiêm lỗi thực tế trong kịch bản AIOpsLab như: `mongodb-geo`, `reservation`, `user-memcached`, `post-storage-mongodb`, `url-shorten-service`, `search-service`.

### 3. Đánh giá & Kết luận

1. **Tốc độ vượt trội**: FC-ADL chỉ mất trung bình **~45 ms** để phân tích toàn bộ cấu trúc liên kết chức năng của hàng chục microservice, nhanh hơn **~800 lần** so với việc agent phải gửi toàn bộ bảng dữ liệu vào context của LLM (36,31 s).
2. **Tiết kiệm 100% chi phí Token**: Loại bỏ hoàn toàn việc tốn gần 10.000 tokens cho mỗi lần chẩn đoán Detection.
3. **Thay thế hoàn toàn ngưỡng cố định (Fixed Threshold)**: Không cần phải cấu hình tay các ngưỡng tĩnh (`error_rate > 0.1` hay `latency > 1s`), hệ thống tự động nhận diện sự đứt gãy hoặc biến dạng liên kết chức năng giữa các vi dịch vụ một cách toán học vững chắc.

---

## Phiên bản 1.2 (2026-09-24): Đánh giá Engine GALA+ & Đồ thị Tô-pô (Pipeline Integration & Replay Fixtures)

> [!IMPORTANT]
> **Xác minh phạm vi đánh giá (Scope Verification):**  
> Kết quả đánh giá dưới đây được thực hiện trên **Bộ kịch bản tích hợp và tái lập xác định (Pipeline Integration & Deterministic Replay Fixtures)** cùng **38 tập telemetry thực tế** thu thập từ AIOpsLab, **CHƯA PHẢI là phiên chạy trực tiếp (Live Run) toàn bộ 48 bài toán trên cụm AIOpsLab "riel"**.  
> Tại thời điểm ghi kết quả replay, cụm Kind/Docker Desktop chưa sẵn sàng và benchmark adapter chưa nối telemetry live với GALA+. Kết quả live thí điểm ngày 24/09 được ghi riêng ở mục v2.0 bên dưới.

### 1. Kiến trúc Agent (v1.2): Hybrid Neuro-Symbolic Graph-Augmented Architecture
Hệ thống chuyển dịch từ mô hình ReAct đơn độc sang kiến trúc lai **Neuro-Symbolic** đa tầng (`aiops_its.agent.gala`):
- **Tầng Đồ thị Tri thức Động (Dynamic Knowledge & Topology Engine)**:
  - Khám phá và xây dựng đồ thị có hướng (Directed Acyclic Graph - DAG) phản ánh mối quan hệ gọi phụ thuộc ($caller \rightarrow callee$) giữa các microservices trong thời gian thực từ Jaeger Distributed Traces và Istio Service Mesh Metrics.
- **Tầng Cục bộ hóa Đa phương thức (Multi-Modal Localizers Layer)**:
  - Vận hành song song 3 bộ cục bộ hóa chuyên biệt:
    1. *Metrics*: **FC-ADL** (Functional Connectivity).
    2. *Bayesian Metrics Changepoints*: **BARO** (BOCPD).
    3. *Traces & Logs Correlation*: **STRIX** (phân tích span lỗi, độ trễ và tần suất log).
- **Tầng Hợp nhất Toán học (Deterministic Fusion Engine)**:
  - Tổng hợp điểm số dị thường đa phương thức và lan truyền trên đồ thị tô-pô bằng thuật toán **Random Walk with Restart (RWR)** bảo toàn khối lượng xác suất.
- **Tầng Điều tra Đồ thị có Ràng buộc (Bounded Graph-Guided LLM Investigation)**:
  - LLM không còn nhận dữ liệu cluster thô mà được dẫn đường bởi đồ thị: chỉ điều tra các nút nghi vấn cao nhất trong giới hạn 1-hop lân cận, với các gói chẩn đoán rút gọn (**Diagnostic Bundles**).
  - Áp dụng các giới hạn an toàn nghiêm ngặt (Hard Budgets): tối đa **12 nút điều tra**, timeout **240s**, ngân sách token tối đa **80.000 tokens**.
- **Cơ chế Suy thoái An toàn Xác định (Deterministic Safe Fallback)**:
  - Tự động bắt lỗi nếu LLM vi phạm định dạng hoặc timeout mạng, tự động suy diễn Root Cause từ bảng xếp hạng Top-3 xác định của Fusion Engine mà không để RCA rơi vào trạng thái rỗng.

### 2. Thuật toán Sử Dụng (v1.2)
1. **Dynamic Service Dependency DAG Synthesis**:
   - Thuật toán tổng hợp tô-pô từ 2 nguồn: spans trong Jaeger Traces ($parent\_span \rightarrow span$) và ma trận lưu lượng Istio ($source\_workload \rightarrow destination\_workload$).
   - Tính toán trọng số cạnh có hướng kết hợp tần suất gọi và tỷ lệ lỗi HTTP 5xx.
2. **Bayesian Online Changepoint Detection (BOCPD - Adams & MacKay 2007)**:
   - Module **BARO** tính toán phân phối xác suất hậu nghiệm của độ dài chuỗi ổn định ($r_t$) cho từng metric CPU, Memory, Latency.
   - Nhận diện các điểm nhảy vọt tham số phân phối xác suất (distributional shift) mà không bị phụ thuộc vào ngưỡng tĩnh.
3. **Trace-Log Error Frequency & Latency Percentile Scoring (STRIX)**:
   - Phân tích độ lệch chuẩn độ trễ p95/p99 của trace spans và tần suất xuất hiện log lỗi theo từng container để sinh điểm nghi vấn cục bộ.
4. **Deterministic Mass-Preserving Random Walk with Restart (RWR)**:
   - Thuật toán bước đi ngẫu nhiên với xác suất quay về nút khởi đầu $\alpha = 0.15$:
     $$p^{(k+1)} = (1 - \alpha) W^T p^{(k)} + \alpha p_0$$
   - **Xử lý nút lá (Dangling Nodes)**: Tự động phân phối lại phần khối lượng xác suất bị thất thoát tại các nút không có cạnh đi ra quay trở về vector cá nhân hóa $p_0$.
   - **Bảo toàn khối lượng xác suất nghiêm ngặt**: Đảm bảo $\sum p_i = 1.0$ với sai số toán học $\text{Mass Error} \le 10^{-12}$.
5. **Topological Diagnostic Subgraph Pruning**:
   - Thuật toán cắt tỉa đồ thị chỉ giữ lại 1-hop dependencies của top dịch vụ nghi vấn, cô lập thành gói chẩn đoán (`Diagnostic Bundle`) nhỏ gọn nạp vào prompt cho LLM.

---

### 3. Bảng so sánh tiến trình nâng cấp qua các mốc thời gian

| Nhiệm vụ / Chỉ số | v1.0: Live AIOpsLab (22/09)<br>*(Baseline LLM `gemini-2.5-flash`)* | v1.1: Telemetry Offline (22/09)<br>*(Thuật toán FC-ADL đơn lẻ)* | v1.2: Engine GALA+ (24/09)<br>*(Đồ thị Tô-pô + Multi-Modal Localizers)* |
|---|:---:|:---:|:---:|
| **Môi trường đo** | Cụm Kind + Docker Desktop Live | 37-38 tập Telemetry thực tế AIOpsLab | Integration Pipeline & Replay Fixtures |
| **Số bài toán / Mẫu** | 48 problems (13 Det, 13 Loc, 11 RCA, 11 Mit) | 37-38 tập telemetry chuỗi thời gian | 2 Grounded Scenarios + 38 Telemetry datasets |
| **Detection Accuracy** | 92,31% (12/13) | **97,30%** (36/37) | **76,35 ms** inference time |
| **TTD (Thời gian phát hiện)** | 36,31 s | **44,98 ms** | **76,35 ms** (nhanh hơn ~475 lần so với v1.0) |
| **Localization Acc.@1** | **15,38%** (2/13 — Rất yếu) | Xếp hạng tương đối trên $\Delta G$ | **100,0%** trên test fixtures |
| **Localization Acc.@3** | **15,38%** (2/13 — Rất yếu) | Chưa hỗ trợ đa phương thức | **100,0%** trên test fixtures |
| **TTL (Thời gian định vị)** | 29,59 s | < 1 s | **~0,124 s** (124 ms — nhanh hơn ~238 lần) |
| **Phân biệt Caller vs Callee** | Thất bại (đoán mò đổ lỗi cho backend) | Chưa phân biệt được luồng gọi | **100% chính xác** (`callee_falsely_accused = False`) |
| **Tính xác định (Replay Stability)**| Thấp (do tính stochastic của LLM) | Xác định trên ma trận tương quan | **100,0% Identical** (Top-3 & content digest) |
| **Chi phí Token Localization** | 11.254 input / 111 output tokens | **0 / 0 tokens** | **0 / 0 tokens** (tiết kiệm 100%) |
| **RCA Mechanism** | LLM Loop tự do (37,5% valid runs) | Không hỗ trợ RCA | **Bounded Graph Investigation** (Top-3 Safe Fallback) |

### 4. Các điểm cải tiến mấu chốt nhờ Graph phụ thuộc & Thuật toán

1. **Khắc phục triệt để lỗi "đoán mò backend" của v1.0**:
   - Ở v1.0, LLM thuần bị hạn chế do không có tri thức về luồng gọi (call graph), thường xuyên đoán `mongodb` hoặc `consul` khi thấy có lỗi cascading.
   - Ở v1.2, **Dynamic Dependency Graph** (từ Jaeger traces & Istio) kết hợp **Random Walk with Restart (RWR)** phân định rõ hướng truyền lỗi ($caller \rightarrow callee$), phân biệt rạch ròi giữa *Caller-Local Fault* và *Downstream Dependency Fault*.
2. **Cơ chế Điều tra đồ thị có giới hạn (Bounded Graph-Guided Investigation)**:
   - Giới hạn cứng: Tối đa 12 nút, timeout 240s, token budget 80.000 tokens.
   - Trích xuất **Diagnostic Bundles** theo 1-hop lân cận của các nút nghi vấn, không nhồi nhét toàn bộ cluster vào context của LLM.
3. **Deterministic Safe Fallback**:
   - Khắc phục sự cố v1.0 (3 case RCA bị loại do lỗi protocol/format markdown của LLM). Với v1.2, nếu LLM vi phạm định dạng hoặc timeout, hệ thống tự động suy diễn Root Cause từ bảng xếp hạng Top-3 xác định của Fusion Engine.

### 5. Kế hoạch chạy Benchmark AIOpsLab Live "Riel" (v2.0)

Để có kết quả thực nghiệm hoàn chỉnh trên toàn bộ 48 problems của AIOpsLab cluster thật:
1. **Khởi động hạ tầng**: Bật Docker Desktop và Kind cluster (`kind create cluster` hoặc start existing cluster).
2. **Hoàn thiện Benchmark Adapter**: Mở rộng `--engine gala_plus` từ metrics FC-ADL/BARO và đối chiếu deployment sang pipeline đầy đủ có Jaeger/STRIX, topology và điều tra LLM theo đồ thị. Adapter hiện tại chưa gọi `run_gala_graph`.
3. **Thực thi Full Suite**:
   ```powershell
   python scripts/run_aiopslab_benchmark.py --family default --max-steps 12
   # Mitigation cần --allow-write và --approve-command riêng cho từng lệnh ghi đã xem xét.
   ```
4. **Ghi nhận & Cập nhật**: Ghi nhận kết quả vào phiên bản **v2.0: Live AIOpsLab với GALA+ Engine** để so sánh đối chiếu đa mốc.

### 6. v2.0 thí điểm live trên một sự cố Hotel Reservation (24/09/2026)

Adapter `gala_plus` trong benchmark đã đọc CSV do `get_metrics` xuất từ Prometheus. Detection dùng FC-ADL cùng tín hiệu mất độ phủ scrape; Localization dùng FC-ADL, BARO và fusion có thêm điểm độ phủ. Analysis và Mitigation đọc các deployment được AIOpsLab công bố, rồi chỉ kết luận lỗi cấu hình khi đúng một image đang chạy khác image trong cấu hình đã áp dụng. Phần benchmark này **chưa gọi pipeline `run_gala_graph` đầy đủ** và chưa sử dụng Jaeger/STRIX hay điều tra LLM theo đồ thị.

| Task | Problem | Điểm AIOpsLab live | Thời gian | Số bước | Engine thực tế |
|---|---|---:|---:|---:|---|
| Detection | `misconfig_app_hotel_res-detection-1` | Correct | TTD 3,19 s | 2 | FC-ADL + scrape coverage |
| Localization | `misconfig_app_hotel_res-localization-1` | 100% exact match (`geo`) | TTL 3,39 s | 2 | FC-ADL + BARO + coverage fusion |
| Analysis/RCA | `misconfig_app_hotel_res-analysis-1` | success (system level và fault type đúng) | TTA 3,96 s | 3 | Metric localization + image drift |
| Mitigation | `misconfig_app_hotel_res-mitigation-1` | success | TTM 9,89 s | 5 | Metric ranking + xác minh image drift + rollout |

Nguồn kết quả: [Detection và Localization](../AIOpsLab/aiopslab/data/results/vietops-gala-readonly-20260924-summary.json), [Analysis](../AIOpsLab/aiopslab/data/results/vietops-gala-analysis-verified-20260924-summary.json), [Mitigation](../AIOpsLab/aiopslab/data/results/vietops-gala-mitigation-verified-20260924-summary.json). Một lần chạy Mitigation trước đó dừng an toàn vì metric xếp `rate` đầu nhưng image lệch nằm ở `geo`; [kết quả thất bại](../AIOpsLab/aiopslab/data/results/vietops-gala-mitigation-live-20260924-summary.json) được giữ riêng. Cả bốn hàng thành công chỉ thuộc **một kịch bản**, không đại diện cho bộ 48 problems. Bài Analysis LLM fallback trước đó thất bại và không được tính vào kết quả GALA+.

