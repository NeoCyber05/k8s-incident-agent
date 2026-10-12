# Kế Hoạch Tối Ưu Hóa Pipeline RCA (AIOps-ITS)

## 1. Mục Tiêu & Quyết Định Thiết Kế

1. **Loại bỏ BARO hoàn toàn khỏi pipeline RCA**:
   - Không đưa vào luồng realtime cũng như shadow worker, giảm phụ thuộc `fse-baro` và loại bỏ hoàn toàn tính toán thừa.
2. **FC-ADL là Metric Core duy nhất**:
   - Sửa chữa các khuyết tật kỹ thuật hiện tại: loại bỏ `fillna(0.0)` làm sai lệch ma trận tương quan, cắt cửa sổ normal/abnormal chuẩn xác theo `snapshot.tau`, và trả về `insufficient_data` khi không đủ dữ liệu ($N < 2$ series hoặc tỉ lệ mất dữ liệu $> 20\%$).
3. **STRIX kích hoạt có điều kiện theo chất lượng Trace**:
   - Chỉ chạy khi traces đáp ứng tiêu chí chất lượng (độ phủ thời gian, số lượng mẫu $M \ge 5$, ánh xạ service hợp lệ).
   - Khi thiếu traces, vẫn bảo tồn cấu trúc Topology mạng từ service catalog/inventory để phục vụ FC-ADL và ITS Upstream locator.
4. **Tích hợp ITS Upstream vào Top-3 Candidates**:
   - Dò quét nút cha thượng nguồn (Cabinet, Switch, Uplink) khi có sự cố ITS field và ưu tiên đưa vào ứng viên trước khi chốt Top-3.
   - Hợp nhất thứ hạng bằng RRF 2 nguồn (FC-ADL + STRIX) khi có trace; hoặc lấy trực tiếp ranking FC-ADL khi chỉ có metrics.
5. **Bảo tồn Investigator Agent song song với Direct Synthesis**:
   - **Giữ nguyên mã nguồn Investigator Agent** (`run_graph_guided_investigation`) làm chế độ so sánh đối chứng (`investigation_mode="graph_investigator"`).
   - Xây dựng chế độ mới **Direct 1-Shot Synthesis** (`investigation_mode="direct_synthesis"`) làm mặc định để so sánh hiệu năng (Latency P50/P95, Token tiêu thụ, độ chính xác, tỷ lệ fallback).
6. **Strict Citation & Grounding Gate (True 1-Shot)**:
   - Loại bỏ hoàn toàn ID tự sinh không kiểm soát `ev-gala-localization-*`.
   - Cấm fallback gán cứng `confidence=0.8`.
   - Phân định ranh giới: Runbook chỉ được trích dẫn ở `suggested_actions`, không được trích dẫn làm chứng cứ cho `root_causes`.
   - Nếu LLM vi phạm trích dẫn hoặc timeout: **Không gọi lại LLM lần 2**, lập tức chuyển sang Fallback deterministic trung thực.
7. **Tương thích lưu trữ MongoDB & An toàn tranh chấp (Fencing)**:
   - Cơ chế claim lease và transition trạng thái hoạt động độc lập với PostgreSQL dialect (sẵn sàng chuyển dịch sang MongoDB với atomic CAS / `findOneAndUpdate` qua `claim_token`).

---

## 2. Kiến Trúc Luồng Xử Lý Mục Tiêu

```mermaid
flowchart TD
    subgraph S1["Pha 1: Snapshot & Kiểm Định Chất Lượng Dữ Liệu"]
        A["Incident Snapshot<br/>(Metrics, Traces, Logs, Topo)"]
        A --> Q1{"Kiểm tra Metric<br/>N >= 2 & Null <= 20%?"}
        A --> Q2{"Kiểm tra Trace<br/>Samples >= 5 & Time match?"}
    end

    subgraph S2["Pha 2: Định Vị Thuật Toán (Deterministic Localization)"]
        Q1 -->|Đạt| FC["FC-ADL Localizer<br/>(Cắt theo tau, Random Walk RWR)"]
        Q1 -->|Không đạt| InsuffM["Metric: insufficient_data"]
        
        Q2 -->|Đạt| ST["STRIX Ranker<br/>(PageRank trên Trace Graph)"]
        Q2 -->|Không đạt| InsuffT["Bypass STRIX (Giữ nguyên Topo)"]
        
        ITS["ITS Upstream Check<br/>(Switch / Cabinet / Uplink)"]
        
        FC & ST & ITS --> SelectMode{"Hợp nhất ứng viên"}
        SelectMode -->|Chỉ Metrics| TopFC["Ranking FC-ADL + ITS Upstream"]
        SelectMode -->|Metrics + Traces| TopRRF["RRF 2 Nguồn + ITS Upstream"]
        TopFC & TopRRF --> Top3["Chốt Top 3 Candidates"]
    end

    subgraph S3["Pha 3: Chuẩn Bị Bằng Chứng (Shared Diagnostic Bundle)"]
        Top3 --> Bundle["Shared Diagnostic Bundle chung cho Top 3<br/>- Metrics biến động chính<br/>- Log spikes (Z >= 3.0) & New Patterns<br/>- Log counter-evidence (mẫu bình thường)<br/>- Spans lỗi P95<br/>- SOP Runbook tra cứu"]
    end

    subgraph S4["Pha 4: Điều Tra & Suy Luận (Hỗ trợ 2 Chế Độ Đối Chứng)"]
        Bundle --> SwitchMode{"investigation_mode?"}
        
        %% Chế độ đối chứng cũ
        SwitchMode -->|"graph_investigator<br/>(Bảo tồn để Benchmark)"| OldInv["Multi-hop Investigator Agent<br/>(Duyệt từng node hàng xóm qua LLM)"]
        OldInv --> OldSynth["Synthesizer cũ"]
        
        %% Chế độ tối ưu mới
        SwitchMode -->|"direct_synthesis<br/>(Mặc định tối ưu)"| OneShot["1-Shot LLM Call<br/>(Đọc Bundle chung, suy luận Causal Chain)"]
    end

    subgraph S5["Pha 5: Strict Citation Gate & Xuất Báo Cáo"]
        OneShot --> Gate{"Strict Citation Gate"}
        OldSynth --> Gate
        
        Gate -->|Hợp lệ| PassReport["RcaReport Thành Công<br/>(Root Causes, Causal Chain, Actions)"]
        Gate -->|Vi phạm / Timeout| FallbackReport["Deterministic Fallback<br/>(Báo Top-1 thuật toán, confidence chuẩn, minh bạch lỗi)"]
    end
```

---

## 3. Các Giai Đoạn Triển Khai Chi Tiết

### Giai đoạn 1: Chuẩn hóa FC-ADL, Xóa ID Giả & Viết lại Citation Gate
*Trọng tâm: Đảm bảo nền tảng dữ liệu trung thực, dọn dẹp các khuyết tật kỹ thuật hiện tại.*

- [ ] **1.1. Tái cấu trúc `FcAdlLocalizer` ([`fcadl.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/fcadl.py))**:
  - Xóa bỏ `.fillna(0.0)`. Thiết lập ngưỡng `max_null_ratio = 0.2`. Nếu series vượt ngưỡng, loại bỏ khỏi ma trận tương quan; nếu toàn bộ tập dữ liệu vượt ngưỡng, trả về `insufficient_data`.
  - Nếu số series $N < 2$, không trả về `status="ok"` mà trả về `insufficient_data` với lý do rõ ràng.
  - Sửa logic phân chia cửa sổ: Sử dụng mốc `snapshot.tau` để phân chia $\text{df\_normal} = df[t < \tau]$ và $\text{df\_abnormal} = df[t \ge \tau]$ thay cho `len(df) // 2`. Kiểm tra điều kiện tối thiểu $K \ge 3$ điểm mẫu mỗi cửa sổ.
- [ ] **1.2. Loại bỏ BARO hoàn toàn khỏi pipeline**:
  - Gỡ bỏ `BaroAdapter` khỏi quy trình thực thi tại [`agent/gala/runner.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/runner.py#L133).
  - Cập nhật [`config.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/config.py): Cập nhật `modality_weights` loại bỏ `baro`, chỉ còn `{"fcadl": 0.5, "strix": 0.5}` khi có traces, hoặc `{"fcadl": 1.0}` khi chỉ có metrics.
- [ ] **1.3. Xóa bỏ ID tự sinh và sửa Fallback Synthesis**:
  - Trong [`bundles.py:93`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/bundles.py#L93): Xóa bỏ việc tự gán `ev-gala-localization-{service}` vào `supporting_evidence_ids`.
  - Trong [`graph.py:375-393`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/graph.py#L375-L393): Viết lại hàm `synthesize_result` phần fallback: Không gán cứng `confidence=0.8`, không gán ID ảo. Fallback phải trích xuất `confidence` từ điểm xếp hạng của FC-ADL/RRF và chỉ trích dẫn các `evidence_id` thực sự có trong bundle.
- [ ] **1.4. Xây dựng Strict Citation Gate**:
  - Kiểm tra 4 điều kiện: (1) Mọi ID trích dẫn phải thuộc prompt; (2) Root cause phải thuộc Top-3 candidates; (3) Mọi link trong `causal_chain` phải có evidence chứng minh; (4) Runbook chỉ được cite ở `suggested_actions`, không được xuất hiện ở `root_causes`.
  - Nếu vi phạm: Không retry LLM, chuyển thẳng sang Fallback deterministic.

---

### Giai đoạn 2: Tích hợp ITS Upstream & Bộ Lọc Chất Lượng Trace STRIX
*Trọng tâm: Hoàn thiện pha định vị thuật toán và xử lý hạ tầng ITS/Edge.*

- [ ] **2.1. Tích hợp ITS Upstream vào ứng viên Top-3**:
  - Đối với alert thuộc domain ITS, gọi [`locate_its_upstream_failure`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/incident/graph.py#L33).
  - Nếu phát hiện Patient-0 ở thượng nguồn (Cabinet mất điện, Switch/Uplink chết), tự động đưa nút thượng nguồn này vào vị trí ưu tiên trong danh sách Top-3 candidates trước khi chuyển sang bước Diagnostic Bundle.
- [ ] **2.2. Xây dựng Trace Quality Gate cho STRIX**:
  - Tại [`strix.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/strix.py): Bổ sung hàm `validate_trace_quality(snapshot)`:
    - Kiểm tra số lượng span tối thiểu ($M \ge \text{strix\_min\_samples}$).
    - Kiểm tra độ lệch thời gian giữa traces và sự cố ($\le \text{diagnostic\_delta\_seconds}$).
    - Kiểm tra có ít nhất 1 quan hệ caller-callee hợp lệ.
  - Nếu không đạt chất lượng: Trả về `insufficient_data` ngay lập tức, bỏ qua tính toán PageRank.
- [ ] **2.3. Hợp nhất thứ hạng RRF 2 Nguồn**:
  - Tại [`fusion.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/fusion.py): Điều chỉnh `fuse_rankings`:
    - Nếu STRIX `insufficient_data`: Kết quả lấy 100% từ ranking của FC-ADL (kèm ITS Upstream).
    - Nếu STRIX `ok`: Áp dụng công thức RRF 2 nguồn (FC-ADL và STRIX).

---

### Giai đoạn 3: Shared Diagnostic Bundle & Chế Độ Đối Chứng 1-Shot vs Investigator
*Trọng tâm: Xây dựng cơ chế gom bằng chứng tập trung, thêm chế độ 1-shot Direct Synthesis nhưng giữ nguyên Investigator Agent.*

- [ ] **3.1. Xây dựng Shared Diagnostic Bundle chung cho Top 3**:
  - Viết hàm `build_shared_diagnostic_bundle(snapshot, top_candidates, graph, config)` trong [`bundles.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/bundles.py):
    - Metrics: Biến động vượt ngưỡng quanh `tau`.
    - Logs: Gom log patterns `NEW_PATTERN`, `SPIKE` từ [`DrainPatternMiner`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/miner.py) cho cả 3 node, kèm 3-5 dòng log bình thường (`NORMAL`) làm counter-evidence.
    - Traces: Các span lỗi/chậm P95 của 3 node.
    - Runbooks: SOP tài liệu tra cứu từ [`SearchRunbooksTool`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/tools/runbooks.py).
- [ ] **3.2. Bảo tồn Investigator Agent & Bổ sung Cờ Cấu hình**:
  - Trong [`config.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/config.py), thêm trường:
    ```python
    investigation_mode: Literal["direct_synthesis", "graph_investigator"] = "direct_synthesis"
    ```
  - Giữ nguyên toàn bộ logic hàm [`run_graph_guided_investigation`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/graph.py#L136) để phục vụ chạy so sánh đối chứng (`graph_investigator`).
- [ ] **3.3. Xây dựng 1-Shot Direct Synthesizer**:
  - Viết hàm `run_direct_synthesis(bundle, top_candidates, provider, config)`:
    - Đưa toàn bộ Shared Diagnostic Bundle vào prompt duy nhất.
    - Yêu cầu LLM phân tích quan hệ nhân quả giữa 3 ứng viên, thiết lập `causal_chain`, đề xuất `suggested_actions` và trích dẫn bằng chứng hợp lệ.
    - Chạy kết quả qua Strict Citation Gate (Giai đoạn 1). Nếu lỗi/timeout, xuất Fallback deterministic trong 1 bước.
- [ ] **3.4. Cập nhật `run_gala_graph` tại [`runner.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/runner.py)**:
  - Phân nhánh luồng dựa trên `cfg.investigation_mode`:
    - Nếu `direct_synthesis` (mặc định mới): Gọi `build_shared_diagnostic_bundle` $\to$ `run_direct_synthesis`.
    - Nếu `graph_investigator` (chế độ đối chứng): Chạy vòng lặp điều tra từng node như cũ.

---

### Giai đoạn 4: Đảm Bảo Tương Thích MongoDB & Đo Kiểm Benchmark Đối Chứng
*Trọng tâm: An toàn tranh chấp dữ liệu và đo lường định lượng so sánh 2 pipeline.*

- [ ] **4.1. Chuẩn hóa Fencing & State Persistence (Hỗ trợ MongoDB)**:
  - Đảm bảo cơ chế Claim Lease sử dụng `claim_token` và `lease_expires_at` hoạt động theo nguyên tắc CAS (Compare-And-Swap) tương thích với cả `findOneAndUpdate` của MongoDB lẫn `UPDATE ... WHERE claim_token = :token` của SQL.
  - Ngăn chặn hoàn toàn tình trạng worker cũ ghi đè kết quả của worker mới khi lease đã hết hạn.
- [ ] **4.2. Xây dựng Bộ Test Đo Lường & Benchmark Đối Chứng**:
  - Tạo script/test benchmark chạy song song cả 2 chế độ (`direct_synthesis` vs `graph_investigator`) trên các kịch bản thực tế:
    1. **Microservices Distributed**: Lỗi CPU Hog, Memory Leak, Network Latency có đủ Traces.
    2. **Microservices Traces Thiếu**: Chỉ có metrics và logs.
    3. **ITS Field Infrastructure**: Sự cố Camera mất kết nối do Switch rớt mạng hoặc Cabinet mất điện (kiểm chứng vai trò Patient-0 upstream).
  - Thu thập bảng số liệu định lượng:
    - **Latency**: P50, P90, P95 (giây).
    - **Token tiêu thụ**: Prompt tokens, Completion tokens, Total tokens.
    - **Chất lượng chẩn đoán**: Tỷ lệ tìm đúng Patient-0, tính hợp lệ của chuỗi `causal_chain`.
    - **Độ ổn định**: Tỷ lệ kích hoạt Fallback deterministic.

---

## 4. Kế Hoạch Xác Minh & Kiểm Thử (Verification Plan)

### Kiểm thử Tự động (Unit & Integration Tests)
```bash
# 1. Kiểm tra FC-ADL xử lý thiếu dữ liệu và cắt tau
pytest tests/unit/agent/gala/test_fcadl.py -k "test_fcadl_missing_data or test_fcadl_tau_split"

# 2. Kiểm tra Citation Gate phát hiện ID ma và vi phạm runbook
pytest tests/unit/agent/gala/test_graph.py -k "test_citation_gate_rejects_fake_id or test_fallback_deterministic"

# 3. Kiểm tra STRIX bypass khi trace kém chất lượng
pytest tests/unit/agent/gala/test_strix.py -k "test_strix_quality_gate"

# 4. Chạy tích hợp toàn bộ pipeline GALA với cả 2 chế độ
pytest tests/integration/agent/gala/test_gala_pipeline.py
```

### Tiêu chí Nghiệm thu (Acceptance Criteria)
1. **BARO**: Không còn bất kỳ lệnh gọi nào đến `BaroAdapter` trong luồng phân tích trực tiếp.
2. **FC-ADL**: Trả về `insufficient_data` khi $N < 2$; không còn lệnh `.fillna(0.0)`.
3. **Citation Gate**: $100\%$ các `evidence_ids` được trích dẫn trong `RcaReport` phải tồn tại trong input bundle; không xuất hiện tiền tố `ev-gala-localization-*`.
4. **Bảo tồn & Chuyển đổi**: Khi đặt `investigation_mode="graph_investigator"`, pipeline chạy lại đúng quy trình duyệt node cũ để phục vụ đo đạc; khi đặt `direct_synthesis`, pipeline chạy 1-shot với độ trễ giảm rõ rệt.
5. **Fallback**: Khi giả lập LLM timeout hoặc sinh citation giả, hệ thống lập tức trả về Fallback deterministic trong $\le 0.5\text{s}$ mà không retry lần 2, với `confidence` phản ánh đúng điểm số thuật toán.
