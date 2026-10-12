# BÁO CÁO NGHIÊN CỨU: TỔNG QUÁT HÓA PHÁT HIỆN VÀ DỰ BÁO LỖI (DETECT / PREDICT ERROR) DÙNG CHUNG CHO CLOUD SERVICES VÀ IOT/ITS

**Dự án:** `aiops-its`  
**Tác giả:** Research Engineer (Observability, Online Anomaly Detection & Log Parsing)  
**Ngày thực hiện:** 09/10/2026  
**Mục tiêu:** Xây dựng lõi thuật toán và vòng đời cảnh báo (Detection & Lifecycle Core) dùng chung cho Cloud Services và IoT/ITS, onboard dịch vụ/thiết bị mới qua adapter, schema mapping, catalog và policy cấu hình; tuyệt đối không rẽ nhánh `if cloud` / `if iot` hoặc hardcode tên service trong lõi thuật toán.

---

## 1. HIỆN TRẠNG CODEBASE, DEFECTS ĐÃ XÁC NHẬN VÀ GIỚI HẠN RUNTIME EVIDENCE

### 1.1. Xác nhận các quan sát kỹ thuật từ mã nguồn hiện tại

Quá trình kiểm tra trực tiếp mã nguồn tại commit checkout hiện tại (ngày 09/10/2026) cho thấy các sự thật kỹ thuật sau:

#### Quan sát 1: Vòng đời cảnh báo (Lifecycle), độ trễ kích hoạt và streak reset
- **Mã nguồn:** [`src/backend/aiops_its/detection/smart/lifecycle.py:46-49`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L46-L49), [`lines 156-178`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L156-L178), [`lines 189-214`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L189-L214).
- **Phân tích:** 
  - Mặc định `DEFAULT_PERSISTENCE_EVALUATIONS = 3` và `DEFAULT_RECOVERY_EVALUATIONS = 5`.
  - Trong hàm `_advance_ready`, ngay khi có quan sát bất thường đầu tiên (`anomalous=True`), `anomalous_streak` tăng từ 0 lên 1. Nếu trạng thái đang là `NORMAL`, nó lập tức chuyển thành `PENDING` (dòng 159).
  - Giả sử chu kỳ tick là $T = 60\text{s}$:
    - Điểm đo 1 ($t = 0\text{s}$): Abnormal $\rightarrow$ streak = 1 $\rightarrow$ `PENDING`.
    - Điểm đo 2 ($t = 60\text{s}$): Abnormal $\rightarrow$ streak = 2 $\rightarrow$ `PENDING`.
    - Điểm đo 3 ($t = 120\text{s}$): Abnormal $\rightarrow$ streak = 3 $\ge$ persistence (3) $\rightarrow$ `FIRING`.
  - **Kết luận thời gian:** Khoảng thời gian từ quan sát bất thường đầu tiên đến khi chuyển sang `FIRING` là **chính xác 120 giây** (không phải 3 phút / 180s). Tuy nhiên, xét từ **thời điểm sự cố thực tế bắt đầu** (fault onset xảy ra ngẫu nhiên giữa 2 chu kỳ đo), độ trễ tới `FIRING` nằm trong khoảng **120s – 180s** (chưa tính thời gian Prometheus scrape, worker xử lý, ghi DB, Alertmanager webhook và gửi thông báo).
  - **Ảnh hưởng của Missing/Duplicate Data:** Theo `_advance_missing_data` ([`lifecycle.py:201-207`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L201-L207)):
    - Khi dữ liệu ở trạng thái không sẵn sàng (`WARMING_UP`, `INSUFFICIENT_DATA`, `STALE`, `ERROR`), nếu trạng thái là `PENDING`, `anomalous_streak` bị **reset về 0** (dòng 202).
    - Nguy hiểm hơn, tại dòng 205-206: `elif state.phase == AlarmPhase.RECOVERING: normal_streak = 0`. Mạng chập chờn (jitter/packet loss trong IoT hoặc Cloud) không chỉ làm chậm cảnh báo mà còn **ngăn cản hoàn toàn việc hồi phục (recovery)**. Với `recovery_evaluations=5`, chỉ cần một gói tin bị trễ là toàn bộ chu kỳ 5 điểm bình thường bị xóa sạch, giam cầm alarm ở trạng thái `RECOVERING` hoặc nhảy ngược lại `FIRING` (flapping).
    - Một chuỗi quan sát `[Abnormal, Abnormal, STALE, Abnormal, Abnormal, STALE]` sẽ **vĩnh viễn không bao giờ kích hoạt cảnh báo**, làm mù hệ thống khi mạng truyền thông gặp sự cố.

#### Quan sát 2: Khuyết tật nghiêm trọng của `new_alarm` và bế tắc cấu hình (Dead-End Lockout)
- **Mã nguồn:** [`src/backend/aiops_its/detection/smart/lifecycle.py:54-79, 226-237, 240-267`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L54-L79), [`src/backend/aiops_its/detection/smart/worker.py:435-446`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py#L435-L446).
- **Chi tiết lỗi:**
  - Chữ ký hàm `new_alarm`:
    ```python
    def new_alarm(result: EvaluationResult, mode: str) -> AlarmState:
        ...
        return advance_alarm(bootstrap, result, observation_id=f"__init__:{result.evaluated_at!r}", mode=mode)
    ```
    Hàm này **hoàn toàn không nhận** tham số `persistence_evaluations` hay `recovery_evaluations`. Do đó, lời gọi `advance_alarm` bên trong nó luôn sử dụng giá trị mặc định của module: `persistence_evaluations=3`. Đồng thời nó gán `observation_id` giả lập `__init__:...` thay vì dùng `derive_observation_id`.
  - Trong `worker.py` ([`_commit_one`, dòng 435-446](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py#L435-L446)):
    ```python
    if claim.state is None:
        state = new_alarm(result, spec.mode)
    else:
        observation_id = derive_observation_id(series_item)
        state = advance_alarm(
            claim.state,
            result,
            observation_id=observation_id,
            mode=spec.mode,
            persistence_evaluations=spec.persistence_evaluations,
            recovery_evaluations=spec.recovery_evaluations,
        )
    ```
  - **Hậu quả 1 (Trễ kích hoạt 1 tick):** Nếu một monitor được cấu hình để cảnh báo tức thì với `persistence_evaluations: 1`:
    - Ở tick đầu tiên (`claim.state is None`), worker gọi `new_alarm(result, spec.mode)`. Trạng thái khởi tạo nhận `persistence_evaluations=3`. Một kết quả bất thường (`anomalous=True`) nâng streak lên 1, nhưng vì $1 < 3$, alarm chuyển thành **`PENDING` thay vì `FIRING`**!
    - Chỉ đến tick thứ 2 (`claim.state is not None`), worker mới gọi `advance_alarm` truyền `spec.persistence_evaluations=1`. Streak tăng lên 2 $\ge$ 1, alarm mới chuyển thành `FIRING`. Monitor cấu hình persistence=1 bị trễ mất 1 tick (60s) ở lần kích hoạt đầu tiên.
  - **Hậu quả 2 (Khóa chết cảnh báo - Dead-End Lockout khi đổi cấu hình):**
    - Trong `_handle_config_change` ([`lifecycle.py:259-265`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L259-L265)): nếu monitor đang có alarm chưa kết thúc (`PENDING`, `FIRING`, `RECOVERING`), nó bị đẩy sang `RETIRED_UNVERIFIED`.
    - Ở các tick tiếp theo, `_advance_retired` ([`lifecycle.py:226-237`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L226-L237)) **chỉ xóa alarm khi dữ liệu đã bình thường** (`anomalous=False`).
    - Nếu sự cố thực tế vẫn tiếp diễn (`anomalous=True`), hàm giữ nguyên: `return replace(state, ... phase=AlarmPhase.RETIRED_UNVERIFIED)`.
    - **Hậu quả cực kỳ nghiêm trọng:** Alarm **bị khóa chết ở `RETIRED_UNVERIFIED` và KHÔNG BAO GIỜ firing dưới cấu hình mới**, khiến hệ thống hoàn toàn mù trước sự cố đang diễn ra nếu người vận hành reload config!

#### Quan sát 3: Vòng lặp Worker toàn cục vs `evaluation_interval_seconds`
- **Mã nguồn:** [`src/backend/aiops_its/detection/smart/worker.py:532-550`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py#L532-L550), [`src/backend/aiops_its/detection/smart/prometheus.py:231`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/prometheus.py#L231), [`src/backend/aiops_its/detection/smart/series.py:300`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/series.py#L300), [`src/backend/aiops_its/apps/smart_alert_worker.py:65`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/apps/smart_alert_worker.py#L65), [`infra/local/compose.yaml:208`](file:///d:/AI/Agent_Tutorial/aiops-its/infra/local/compose.yaml#L208).
- **Phân tích:**
  - Vòng lặp worker chạy bằng `run_forever(tick_interval_seconds=60.0)`:
    ```python
    while not self._stopping:
        report = await self.tick(self.now())
        await asyncio.sleep(tick_interval_seconds)
    ```
    Sau mỗi tick đánh giá toàn bộ monitors, worker ngủ `tick_interval_seconds` (mặc định 60s qua biến môi trường `SMART_ALERT_TICK_INTERVAL_SECONDS`).
  - Trong khi đó, trường `evaluation_interval_seconds` trong cấu hình monitor ([`config.py:63`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/config.py#L63)) **chỉ điều khiển**:
    1. Tham số `step` của PromQL `query_range` (`step=f"{spec.evaluation_interval_seconds}s"`, [`prometheus.py:231`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/prometheus.py#L231)).
    2. Lưới làm tròn gióng hàng mẫu trong `align_samples` ([`series.py:300`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/series.py#L300)).
    3. Độ dài cửa sổ trượt quá khứ `lookback_seconds` ([`series.py:142`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/series.py#L142)).
  - **Kết luận:** `evaluation_interval_seconds` **hoàn toàn không điều khiển scheduler** của worker. Nếu giảm `evaluation_interval_seconds: 10` trong YAML nhưng không đổi `SMART_ALERT_TICK_INTERVAL_SECONDS` và không sửa scheduler trong worker, chu kỳ đánh giá vẫn là 60s!

#### Quan sát 4: Hard rules độc lập trong Prometheus và chú thích Demo Profile
- **Mã nguồn:** [`infra/local/prometheus/its_rules.yml:1-100`](file:///d:/AI/Agent_Tutorial/aiops-its/infra/local/prometheus/its_rules.yml#L1-L100), [`infra/local/prometheus/prometheus.yml:1-4`](file:///d:/AI/Agent_Tutorial/aiops-its/infra/local/prometheus/prometheus.yml#L1-L4).
- **Phân tích:**
  - Tệp `its_rules.yml` có tiêu đề rõ ràng: `# ITS field-infrastructure alerts (demo timing profile)`. Dòng 9-10 nêu rõ cấu hình thực tế (prod-like) phải là: *scrape 15-30s; for 1-2m on availability rules*.
  - Các hard rule hiện tại cấu hình độ trễ ngắn phục vụ demo:
    - Mất nguồn tủ (`ITSCabinetPowerFailure`): `for: 15s`.
    - Mất uplink quang (`ITSUplinkDown`): `for: 15s`.
    - Mất Switch PoE (`ITSSwitchDown`): `for: 20s`.
    - Mất camera (`ITSCameraOffline`): `for: 30s`.
  - Cấu hình Prometheus toàn cục ([`prometheus.yml:1-3`](file:///d:/AI/Agent_Tutorial/aiops-its/infra/local/prometheus/prometheus.yml#L1-L3)): `scrape_interval: 5s`, `evaluation_interval: 5s`. Đây là profile thử nghiệm cục bộ, không thể suy diễn là cấu hình mặc định cho production.

#### Quan sát 5: Định tuyến Alertmanager và ngữ nghĩa `keep_firing_for`
- **Mã nguồn:** [`infra/local/alertmanager/alertmanager.yml:4-20`](file:///d:/AI/Agent_Tutorial/aiops-its/infra/local/alertmanager/alertmanager.yml#L4-L20), [`infra/local/prometheus/its_smart_rules.yml:20-24, 33, 53, 78`](file:///d:/AI/Agent_Tutorial/aiops-its/infra/local/prometheus/its_smart_rules.yml#L20-L24).
- **Phân tích:**
  - Route cho ITS trong Alertmanager:
    ```yaml
    - matchers: ['domain="its"']
      receiver: "aiops-its-webhook"
      group_by: ["site", "application_id"]
      group_wait: 10s
      group_interval: 30s
      repeat_interval: 2m
    ```
    Alert đầu tiên của một nhóm mới sẽ bị giữ lại `group_wait = 10s` trước khi bắn webhook. Các alert tiếp theo phát sinh trong cùng `site` sẽ được gộp theo chu kỳ `group_interval = 30s`.
  - Trong `its_smart_rules.yml`, các smart rules **không hề có thuộc tính `for:`** (để tránh gấp đôi độ trễ với persistence của worker). Thay vào đó, chúng sử dụng `keep_firing_for: 2m`. Thuộc tính này chỉ có tác dụng **giữ trạng thái firing thêm 2 phút sau khi metric trở về bình thường** nhằm tránh flapping (chập chờn) khi hồi phục, hoàn toàn không làm trễ thời điểm kích hoạt ban đầu.

#### Quan sát 6: Tất cả Smart Monitors đang ở Shadow Mode
- **Mã nguồn:** [`config/its_smart_monitors.yaml:24, 53, 83, 112-113`](file:///d:/AI/Agent_Tutorial/aiops-its/config/its_smart_monitors.yaml#L24), [`src/backend/aiops_its/detection/smart/models.py:264-268`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/models.py#L264-L268), [`src/backend/aiops_its/detection/smart/exporter.py:90`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/exporter.py#L90).
- **Phân tích:**
  - 3 monitor đang bật (`camera-bitrate-seasonal-anomaly`, `cabinet-thermal-forecast`, `camera-rtsp-latency-outlier`) đều có `mode: shadow`.
  - Monitor `storage-capacity-forecast` đang `enabled: false` với `activation_reason: missing_storage_telemetry`.
  - Theo logic `AlarmState.is_actionable` ([`models.py:266`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/models.py#L266)):
    ```python
    return self.phase == AlarmPhase.FIRING and self.mode == "alert" and not self.disposed
    ```
    Vì `mode == "shadow"`, `is_actionable` luôn là `False`. Do đó `smart_monitor_alarm_active` luôn xuất giá trị `0.0`.
  - **Kết luận:** Hiện tại smart alerting không tạo ra bất kỳ cảnh báo actionable nào và không can thiệp hay chặn các hard rules.

#### Quan sát 7: `DrainPatternMiner` hiện tại không phải Drain và không làm online detector
- **Mã nguồn:** [`src/backend/aiops_its/rca/miner.py:87-146`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/miner.py#L87-L146), [`src/backend/aiops_its/rca/evidence.py:1079-1083`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/evidence.py#L1079-L1083), [`src/backend/aiops_its/agent/gala/bundles.py:352-378`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/bundles.py#L352-L378).
- **Phân tích:**
  - `DrainPatternMiner` trong code chỉ gồm một mảng regex tĩnh thay thế URL, UUID, IP, Timestamp, Hex, Số nguyên thành `<*>`, sau đó băm SHA-256 để lấy `pattern_id`. Lớp này **không có cây Drain (parse tree with fixed depth)**, không có cơ chế so khớp độ tương đồng token (similarity threshold) và không gom cụm trực tuyến như nghiên cứu gốc của LogPAI.
  - Các nhãn `[NEW_PATTERN]` và `[SPIKE]` chỉ được tạo bởi `LogPatternAnalyzer` để chèn header giải thích vào `EvidenceItem` của RCA sau khi incident đã xảy ra ([`evidence.py:1079`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/evidence.py#L1079)), hoặc dùng trong `bundles.py:353` để khử trùng lặp (dedup) log trước khi đưa vào context của LLM.
  - **Khẳng định:** Không có bất kỳ thành phần nào trong codebase sử dụng `DrainPatternMiner` hay `PatternCatalog` làm detector đầu vào để sinh cảnh báo online.

#### Quan sát 8: Mất mát ngữ nghĩa nghiêm trọng, mất parameter và đầu độc ngữ cảnh LLM (Context Starvation)
- **Mã nguồn:** [`src/backend/aiops_its/rca/miner.py:126-127`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/miner.py#L126-L127), [`src/backend/aiops_its/agent/gala/bundles.py:365-372`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/bundles.py#L365-L372).
- **Phân tích:**
  - Dòng 126-127 áp dụng quy tắc: `(re.compile(r"\b\d+\b"), "<*>")`.
  - Hậu quả trực tiếp trên Template Mining:
    - `"HTTP status 200"` $\rightarrow$ `"HTTP status <*>"`
    - `"HTTP status 500"` $\rightarrow$ `"HTTP status <*>"`
    Hai thông điệp có ý nghĩa trái ngược nhau hoàn toàn bị gộp thành một template duy nhất và mang cùng một `pattern_id`. Lỗi 500 xuất hiện sẽ bị hệ thống xem là pattern bình thường của mã 200 đã học trước đó!
    - `"UPS battery 10%"` $\rightarrow$ `"UPS battery <*>%"`
    - `"UPS battery 90%"` $\rightarrow$ `"UPS battery <*>%"`
    Phương thức `mine()` chỉ trả về chuỗi template đã thay thế, **hoàn toàn vứt bỏ các giá trị số (parameters)**. Downstream không có cách nào truy xuất lại giá trị pin 10% hay 90% từ kết quả của miner.
  - **Tác động hạ nguồn nghiêm trọng tới LLM Agent (Gala Context Starvation):**
    - Trong [`src/backend/aiops_its/agent/gala/bundles.py:365-372`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/agent/gala/bundles.py#L365-L372), module này sử dụng template của miner để **khử trùng lặp (deduplicate) log đưa vào prompt cho LLM Agent (Gala)**: chỉ lấy tối đa 1 dòng log đại diện cho mỗi template pattern.
    - Khi một sự cố vi dịch vụ làm bùng nổ đồng thời các mã lỗi HTTP khác nhau (ví dụ: HTTP 500 Internal Error, HTTP 502 Bad Gateway, HTTP 504 Gateway Timeout), do tất cả bị gộp chung thành `HTTP <*>`, **chỉ duy nhất 1 dòng lỗi đầu tiên được chọn, toàn bộ các mã lỗi HTTP khác bị âm thầm loại bỏ khỏi ngữ cảnh của Agent**!
    - Hiện tượng này gây ra **Context Starvation**, trực tiếp làm mù LLM Agent trong việc chẩn đoán bản chất lỗi và chuỗi nguyên nhân gốc rễ đa dịch vụ.

#### Quan sát 9: Sai lệch thống kê, Khóa chết Spike và Bình thường hóa lỗi sự cố trong `PatternCatalog`
- **Mã nguồn:** [`src/backend/aiops_its/rca/miner.py:236, 258-265, 273-278`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/miner.py#L236), [`src/backend/aiops_its/rca/evidence.py:46-47, 508, 1076`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/evidence.py#L46-L47).
- **Phân tích:**
  - Trong `PatternCatalog.evaluate`:
    - Khởi tạo: `baseline_spread = max(rate_per_min * 0.2, 0.1)` (dòng 236).
    - Cập nhật baseline: Khi không phải spike, hàm chỉ cập nhật `baseline_rate` qua EWMA ($\alpha=0.2$): `record.baseline_rate = 0.8 * record.baseline_rate + 0.2 * rate_per_min` (dòng 277).
    - **`baseline_spread` không bao giờ được cập nhật!** Nó mãi mãi giữ giá trị heuristic 20% của tốc độ log trong lần đầu tiên nhìn thấy.
    - Công thức `z_score = (rate_per_min - record.baseline_rate) / record.baseline_spread` (dòng 259) và hiển thị `Z=...σ` (dòng 393) là **hoàn toàn phi thống kê**. Nó không đại diện cho độ lệch chuẩn $\sigma$ thực sự, cũng không phải z-score chuẩn.
  - **Hiện tượng Khóa chết Spike (Permanent Spike Lockout):**
    - Tại dòng 273-278: việc cập nhật baseline rate chỉ diễn ra `if not is_spike:`. Khi lưu lượng của ứng dụng tăng trưởng tự nhiên (traffic scale-up), mọi cửa sổ đo đều có tốc độ cao hơn baseline cũ, khiến `is_spike` luôn là `True`. Hệ thống bị khóa vĩnh viễn không bao giờ cập nhật lại baseline, liên tục báo spike giả!
  - **Hiện tượng Bình thường hóa sự cố (Incident Normalization on Tick 2):**
    - Ngược lại, ở lần đầu gặp mẫu lỗi sự cố mới (`NEW_PATTERN`, ví dụ OutOfMemoryException bùng phát 100 log/phút), tại dòng 236 nó khởi tạo `baseline_rate = rate_per_min = 100.0`.
    - Ở tick tiếp theo (khi sự cố vẫn tiếp diễn ở cường độ 100 log/phút), `rate_per_min - baseline_rate == 0` $\rightarrow$ `z_score = 0.0`. Mẫu lỗi sự cố nghiêm trọng lập tức bị coi là **NORMAL** ngay từ lần quan sát thứ hai!
  - **Vấn đề mẫu bị cắt ngắn (Truncation Bias):**
    - Dữ liệu đầu vào cho analyzer lấy từ `LokiEvidenceClient.query` ([`evidence.py:508`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/evidence.py#L508)), trong đó Loki query bị gán cứng `"limit": 20` và tiếp tục bị chặn bởi `MAX_TOTAL_LOG_BYTES = 20480` (20 KiB, dòng 47).
    - Biến `count` truyền vào `PatternCatalog.evaluate` là số dòng đếm được trong tối đa 20 dòng log này, trong khi `window_minutes` là toàn bộ khoảng thời gian sự cố (ví dụ 15 phút).
    - Một dịch vụ sinh ra 10.000 log lỗi/phút chỉ trả về tối đa 20 dòng, dẫn đến `rate_per_min = 20 / 15 = 1.33 log/min`. Tốc độ này bị sai lệch hàng nghìn lần so với thực tế của log stream, làm hỏng hoàn toàn việc học baseline.

#### Quan sát 10: Xử lý I/O tuần tự trong Worker gây nghẽn PostgreSQL khi mở rộng
- **Mã nguồn:** [`src/backend/aiops_its/detection/smart/worker.py:390-406`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py#L390-L406), [`src/backend/aiops_its/detection/smart/repository.py:65-120`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/repository.py#L65-L120).
- **Phân tích:**
  - Trong `SmartAlertWorker.tick`, worker duyệt qua danh sách chuỗi đo bằng vòng lặp: `for series_item, result in zip(series_items, results):` và gọi `await self._commit_one(...)` **hoàn toàn tuần tự**.
  - Mỗi chuỗi đo (series) thực hiện 2 round-trips mạng và 2 database transactions riêng biệt:
    1. `claim()`: `SELECT ... FOR UPDATE` + `UPDATE smart_monitor_leases` + commit transaction.
    2. `commit_evaluation()`: `UPDATE smart_monitor_alarms` + `INSERT INTO smart_monitor_snapshots` + commit transaction.
  - Với 500 series, worker thực thi 1.000 DB transactions tuần tự. Với RTT mạng nội bộ 2ms, chỉ riêng thời gian chờ I/O DB đã mất tối thiểu 2 giây.
  - Khi mở rộng sang hệ thống Cloud microservices (hàng nghìn Pods) hoặc IoT (hàng nghìn cảm biến), với 5.000 series worker sẽ mất hơn 20 giây cho DB I/O, lập tức vượt quá tick interval (10s-60s), dẫn đến timeout lease, `LostClaimError` và sập dây chuyền toàn bộ worker.
  - **Kết luận:** Đây là nút thắt cổ chai kiến trúc đo lường được từ mã nguồn, không phải ẩn số. Hệ thống bắt buộc phải chuyển sang cơ chế `bulk_claim` và `bulk_commit_evaluation` thực thi theo lô (batch SQL).

#### Quan sát 11: Sự cô lập của Smart Detection so với các Registry đa miền có sẵn
- **Mã nguồn:** [`src/backend/aiops_its/detection/smart/series.py:29-30, 70, 152-166`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/series.py#L29-L30), [`src/backend/aiops_its/detection/smart/prometheus.py:58`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/prometheus.py#L58), [`config/log_profiles.yaml`](file:///d:/AI/Agent_Tutorial/aiops-its/config/log_profiles.yaml), [`config/service_catalog.yaml`](file:///d:/AI/Agent_Tutorial/aiops-its/config/service_catalog.yaml), [`config/signal_families.yaml`](file:///d:/AI/Agent_Tutorial/aiops-its/config/signal_families.yaml).
- **Phân tích:**
  - `series.py` import trực tiếp `LABEL_KEY_BY_KIND` từ `aiops_its.its.topology`. Hàm `entity_label_kind` kiểm tra cứng các nhãn: `device_id`, `switch_id`, `uplink_id`, `cabinet_id`, `site`. Nếu một ứng dụng Cloud đưa vào các nhãn thực thể như `pod`, `instance`, `service`, `container`, hàm sẽ ném ngoại lệ `EntityBindingError` ngay tại startup!
  - `prometheus.py` import `load_configured_topology` từ ITS để tìm danh sách thực thể và truy vấn metric đặc thù ITS: `its_collector_last_poll_timestamp_seconds`.
  - Tuy nhiên, trong codebase **ĐÃ CÓ SẴN các hợp đồng và registry tổng quát đa miền**:
    1. [`LogProfileRegistry`](file:///d:/AI/Agent_Tutorial/aiops-its/config/log_profiles.yaml): hỗ trợ cấu hình bóc tách cho `application_json`, `nginx_access`, `go_logfmt`, `go_plain`, `syslog_rfc5424`, và `its_device_json`.
    2. [`ServiceRegistry`](file:///d:/AI/Agent_Tutorial/aiops-its/config/service_catalog.yaml): quản lý danh mục vi dịch vụ Cloud, workloads, và metric bindings.
    3. [`SignalFamilyRegistry`](file:///d:/AI/Agent_Tutorial/aiops-its/config/signal_families.yaml): chuẩn hóa các họ tín hiệu đo lường (`request_error_rate`, `request_latency`, `its_power`, `its_network`...).
  - **Kết luận:** Không cần phát minh lại kiến trúc song song. Chỉ cần gỡ bỏ ràng buộc trực tiếp vào `its.topology` trong `detection.smart` và nối vào các abstraction có sẵn của hệ thống.

---

## 2. RESEARCH CHÍNH SÁCH LATENCY VÀ TIMING BUDGET

### 2.1. So sánh ba phương án chính sách cảnh báo

| Tiêu chí | Phương án 1: Hai luồng độc lập (Fast-Path Hard Rules + Smart Anomaly) | Phương án 2: Ma trận Policy theo Loại Tín hiệu & Mức độ Chắc chắn | Phương án 3: Cửa sổ trượt N-of-M có giới hạn Gap (Sliding Leaky Bucket) |
| :--- | :--- | :--- | :--- |
| **Cơ chế hoạt động** | Tách đôi: Binary failure (mất nguồn, crash, ping fail) đi qua hard rules Prometheus (for 10-15s). Smart models (Huber forecast, seasonal baseline, peer MAD) đi qua lifecycle chống nhiễu (persistence 3-5). | Phân loại tín hiệu thành 4 lớp: Binary Hard, Statistical Degradation, Peer Outlier, Capacity Forecast. Mỗi lớp có persistence, recovery và yêu cầu corroboration riêng cấu hình qua YAML policy. | Duy trì cửa sổ trượt $M$ quan sát mới nhất. Cảnh báo nổ nếu có ít nhất $N$ quan sát bất thường ($N \le M$), với điều kiện khoảng cách giữa 2 quan sát liên tiếp không vượt quá `max_gap_seconds`. |
| **Ưu điểm** | Đơn giản, tận dụng 100% Prometheus alert rules hiện có, an toàn tuyệt đối cho các sự cố mất nguồn, đứt mạng. | Bao quát toàn diện cả Cloud và IoT, không phân biệt domain, quản lý tập trung chính sách theo SLO và độ rủi ro nghiệp vụ. | Miễn nhiễm với hiện tượng mất 1 gói tin làm reset toàn bộ streak như consecutive count hiện tại; phản ứng nhanh khi lỗi bùng phát dày đặc. |
| **Nhược điểm** | Phân mảnh logic cảnh báo (nửa ở Prometheus rules, nửa ở smart worker); khó tương quan giữa hard alert và smart anomaly. | Cần thiết kế schema policy và refactor lại lifecycle state machine. | Đòi hỏi lưu mảng timestamp/status trong `AlarmState` (tăng dung lượng state lưu trong DB). |
| **Độ phức tạp** | Rất thấp ($\mathcal{O}(1)$). | Trung bình. | Trung bình ($\mathcal{O}(M)$ trong bộ nhớ). |
| **Chi phí vận hành** | Thấp, cấu hình qua file alert rules thông thường. | Rất thấp sau khi có catalog/policy. | Thấp, tốn thêm vài chục byte cho mỗi alarm state. |
| **Độ phù hợp repo** | Tốt cho bước đầu, nhưng không đạt mục tiêu hợp nhất lõi. | **Khuyến nghị cho MVP & Core**. | **Khuyến nghị nâng cấp cho Lifecycle**. |

### 2.2. Đề xuất Kiến trúc Cảnh báo MVP và Hướng nâng cao

#### Kiến trúc MVP (Đề xuất triển khai ngay)
1. **Sửa lỗi `new_alarm`:** Cập nhật `new_alarm` và `_handle_config_change` trong [`lifecycle.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py) để tiếp nhận đầy đủ `persistence_evaluations` và `recovery_evaluations` từ `spec`. Monitor có `persistence_evaluations: 1` sẽ chuyển sang `FIRING` ngay lập tức ở quan sát đầu tiên.
2. **Fast-Path cho Binary Failures:** 
   - Với các sự cố nhị phân có bằng chứng trực tiếp và rõ ràng (Cloud: container crash, process terminated, health check endpoint 503/timeout; IoT: mất nguồn điện lưới, switch/uplink down): Cấu hình monitor với `persistence_evaluations: 1` hoặc sử dụng Direct Prometheus Alert Rules với `for: 10s - 15s`.
   - Với các sự cố suy giảm hiệu năng hoặc dự báo (Cloud: tăng p95 latency, tăng tỷ lệ lỗi 5xx; IoT: camera bitrate trôi, tủ tăng nhiệt, camera RTSP latency lệch nhóm): Cấu hình `persistence_evaluations: 3` (hoặc 4), `recovery_evaluations: 5` để chống nhiễu.
3. **Phân biệt Telemetry Silence với Failure:** Khi không có dữ liệu (sensor/device mất kết nối, log stream im lặng):
   - Đánh dấu trạng thái là `DataStatus.STALE` hoặc phát tín hiệu `TELEMETRY_SILENCE`.
   - Tuyệt đối không suy diễn telemetry silence thành thiết bị bình thường (`NORMAL`), cũng không tự ý suy diễn thành mất nguồn vật lý nếu không có bằng chứng corroboration (ví dụ trạng thái UPS hoặc ping switch).

#### Hướng nâng cao (Giai đoạn tiếp theo)
- Chuyển đổi từ đếm liên tiếp (`anomalous_streak`) sang thuật toán **$N$-of-$M$ Observations with Max Gap Guard**:
  - Trạng thái lưu danh sách timestamp của $M$ quan sát gần nhất.
  - Cảnh báo kích hoạt khi $\ge N$ quan sát bất thường và $\max(t_{i} - t_{i-1}) \le \text{max\_gap}$.
  - Tránh việc 1 quan sát chập chờn hợp lệ làm xóa sạch nỗ lực phát hiện sự cố đang diễn ra.

### 2.3. Ngân sách Thời gian (Timing Budget) End-to-End theo Signal Class & SLO

Để đạt mục tiêu **P1 Notification $p95 \le 30\text{s}$** khi nguồn dữ liệu hỗ trợ, dòng chảy thời gian phải được phân bổ chi tiết cho từng giai đoạn:

```
[Fault Onset] ---> (t_observe) ---> [Source Observation]
              ---> (t_ingest)  ---> [Collector / Agent Ingest]
              ---> (t_scrape)  ---> [Prometheus Scrape / Buffer]
              ---> (t_detect)  ---> [Worker Verdict & State Commit]
              ---> (t_prom_eval)-> [Prometheus Rule Evaluation]
              ---> (t_am_route) -> [Alertmanager group_wait]
              ---> (t_webhook) ---> [API Ingestion & Incident Session]
              ---> (t_notify)  ---> [Notification Delivery (Telegram/OnCall)]
              ---> (t_rca)     ---> [Asynchronous RCA Completion]
```

#### Bảng Phân bổ Ngân sách Thời gian (Target Timing Budget)

| Mốc thời gian / Giai đoạn | P1 Critical Binary (SLO: $\le 30\text{s}$) | P2 Degradation Anomaly (SLO: $\le 180\text{s}$) | P3 Capacity Forecast (SLO: $\le 15\text{m}$) |
| :--- | :--- | :--- | :--- |
| **Fault Onset $\rightarrow$ Observation** | $\le 2\text{s}$ (hardware probe / kernel event) | $\le 10\text{s}$ (metric window rollup) | $\le 60\text{s}$ (disk/thermal gauge poll) |
| **Collector Ingest $\rightarrow$ Scrape** | $\le 5\text{s}$ (Prometheus scrape interval 5s) | $\le 15\text{s}$ (Prometheus scrape interval 15s) | $\le 60\text{s}$ (scrape interval 60s) |
| **Detection & Commit** | $\le 2\text{s}$ (Fast Path / Direct Rule) | $\le 120\text{s}$ (Smart Worker 2 ticks $\times$ 60s) | $\le 300\text{s}$ (Worker 3 ticks $\times$ 60s + Huber fit) |
| **Prometheus Evaluation** | $\le 5\text{s}$ (eval interval 5s, rule `for: 10s`) | $\le 15\text{s}$ (eval interval 15s) | $\le 30\text{s}$ |
| **Alertmanager Routing** | $\le 5\text{s}$ (`group_wait: 5s` cho P1) | $\le 10\text{s}$ (`group_wait: 10s`) | $\le 30\text{s}$ |
| **Webhook $\rightarrow$ Incident Creation** | $\le 1\text{s}$ (PostgreSQL transaction) | $\le 2\text{s}$ | $\le 2\text{s}$ |
| **Notification Dispatch** | $\le 3\text{s}$ (`NotificationPhase.INITIAL`) | $\le 5\text{s}$ | $\le 10\text{s}$ |
| **Tổng thời gian tới Notification** | **$p95 \le 23\text{s} - 28\text{s}$ (Đạt mục tiêu)** | **$p95 \approx 160\text{s} - 175\text{s}$** | **$p95 \approx 8\text{m} - 10\text{m}$** |
| **RCA Completion (Asynchronous)** | $15\text{s} - 45\text{s}$ (LLM + Graph + Evidence) | $20\text{s} - 60\text{s}$ | $30\text{s} - 90\text{s}$ |

*Ghi chú quan trọng:* Hệ thống hiện tại đã hỗ trợ gửi thông báo pha ban đầu (`NotificationPhase.INITIAL`, [`alerts/service.py:210`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/alerts/service.py#L210)) ngay khi nhận được cảnh báo firing, hoàn toàn **không bắt buộc chờ RCA hoàn tất** mới gửi thông báo đầu tiên.

---

## 3. RESEARCH LOG PARSING VÀ SCORING DÙNG CHUNG

### 3.1. So sánh các giải pháp Log Parsing

```
+----------------------------------------------------------------------------------------------------+
|                                 LOG PARSING ARCHITECTURE COMPARISON                                |
+------------------------------------+----------------------------------+----------------------------+
| 1. Current Regex Baseline          | 2. Structured-First + Fallback   | 3. Drain3 (Token Tree)     |
| [Raw Text]                         | [JSON / OTel / Logfmt / Syslog]  | [Unstructured Message]     |
|     |                              |     |                            |     |                      |
|     v                              |     +--> Exact fields preserved  |     v                      |
| Static Regex Sub (\b\d+\b -> <*>)  |     |    (status=500, level=ERR) | Parse Tree (Depth=4)       |
|     |                              |     v                            | Token Similarity (>0.5)    |
|     v                              | [Message Body Only]              | Typed Masking (IP, UUID)   |
| Discard Parameters!                |     |                            | Preserve Status Codes!     |
| HTTP 200 == HTTP 500 (Fatal Merge) |     +--> Sent to Drain3 / Spell  | Dynamic Cluster Catalog    |
+------------------------------------+----------------------------------+----------------------------+
```

| Tiêu chí | Regex Baseline (Hiện tại) | Structured-First Parsing | Drain3 (Token-based Parse Tree) | Spell (LCS Streaming Parser) |
| :--- | :--- | :--- | :--- | :--- |
| **Nguyên lý** | Chuỗi regular expressions tĩnh thay thế token số/IP/path thành `<*>`. | Ưu tiên bóc tách trường cấu trúc (JSON, OTel, logfmt, syslog) trước; phần text tự do mới đưa qua template mining. | Xây dựng cây tiền tố với độ sâu cố định (depth limit, mặc định 4), so khớp token bằng ngưỡng tương đồng (similarity threshold). | Tìm xâu con chung dài nhất (Longest Common Subsequence) theo luồng trực tuyến. |
| **Xử lý mã lỗi số (HTTP 200 vs 500)** | **Thất bại hoàn toàn.** Gộp cả 200 và 500 thành `HTTP status <*>`. | **Hoàn hảo.** Trường `status_code` được giữ nguyên trong canonical event attribute, không bị mask. | **Tốt nếu cấu hình typed masking.** Có thể cấu hình bỏ qua status codes hoặc phân loại số. | **Trung bình.** Có thể gộp nếu độ dài câu lớn và chỉ khác nhau ở mã số. |
| **Lưu giữ Parameters** | Không lưu (chỉ trả về chuỗi template). | Lưu đầy đủ cặp key-value và tham số. | Trích xuất và lưu mảng tham số tương ứng với từng `<*>`. | Không tách tham số tự nhiên như Drain. |
| **Khả năng học Online** | Không (mẫu tĩnh, catalog chỉ học rate). | Không cần học cho phần structured; catalog học theo event_type. | Học trực tuyến mẫu mới, tự động cập nhật cụm log khi xuất hiện cú pháp mới. | Học trực tuyến xâu con chung. |
| **Tài nguyên (CPU / RAM)** | Rất thấp. | Cực thấp (JSON/logfmt native parser). | Thấp - Trung bình (vài MB RAM cho hàng nghìn cụm log). | Trung bình - Cao (tính LCS tốn CPU hơn cây tiền tố). |
| **Khả năng Onboard Service mới** | Kém (phải viết regex riêng nếu log dị biệt). | **Rất cao** (Hầu hết Cloud và IoT hiện đại đều xuất JSON/OTel/logfmt). | **Cao** cho log phi cấu trúc còn lại. | Cao cho log phi cấu trúc. |
| **Nguồn sơ cấp** | Mã nội bộ `rca/miner.py`. | [OTel Log Data Model](https://opentelemetry.io/docs/specs/otel/logs/data-model/) | [Drain Paper (ICWS 2017)](https://jiemingzhu.github.io/pub/pjhe_icws2017.pdf), [Drain3](https://github.com/logpai/Drain3) | [Spell Paper (ICDM 2016)](https://doi.org/10.1109/ICDM.2016.0042) |

### 3.2. Đánh giá False Merge, False Split và Edge Cases

1. **False Merge (Gộp sai các lỗi khác nhau):**
   - *Nguyên nhân hiện tại:* Masking toàn bộ số nguyên `\b\d+\b` biến mã lỗi HTTP (200, 404, 500), mã lỗi thiết bị (Error 0x01 vs Error 0x09), hoặc phần trăm pin UPS (10% vs 90%) thành cùng một khuôn mẫu.
   - *Giải pháp:* Trong Structured-First, các trường `status`, `error_code`, `battery_level` được trích xuất thành thuộc tính độc lập. Đối với message text chạy qua Drain3, áp dụng **Masking có ngữ nghĩa**: chỉ mask số có độ dài bất thường hoặc đi kèm đơn vị (ms, bytes); không mask các token đứng sau từ khóa `status`, `code`, `err`.
2. **False Split (Tách sai cùng một bản chất lỗi):**
   - *Hiện tượng:* Các thông báo lỗi chứa đường dẫn URL động (`/api/v1/orders/123/items` vs `/api/v1/orders/456/items`) hoặc UUID không đúng định dạng chuẩn RFC bị phân tách thành hàng nghìn cluster riêng lẻ, làm bùng nổ số lượng pattern (`cluster budget explosion`).
   - *Giải pháp:* Drain3 kết hợp tiền xử lý URL/Path regex chuyên dụng trước khi đưa vào cây tiền tố.
3. **Địa chỉ IPv6 và Version Firmware/Ứng dụng:**
   - IPv6 chứa dấu hai chấm `:` và ký tự hex (ví dụ `2001:0db8:85a3::8a2e:0370:7334`) thường bị các regex IPv4 hiện tại bỏ qua hoặc cắt nhỏ thành nhiều token rác. Cần bổ sung rule regex IPv6 chuẩn RFC 5952 vào bộ tiền xử lý.
   - Version firmware/app (ví dụ `v2.1.4-build.12`) chứa cả chữ, số và dấu chấm, cần được mask thành `<VERSION>` thay vì để số tự nhiên bị tách.
4. **Multiline Logs và Stack Traces:**
   - Log lỗi trong Cloud thường kèm stack trace nhiều dòng. Nếu tách từng dòng, Drain sẽ sinh ra hàng chục template rác (`at org.springframework...`).
   - *Giải pháp:* Adapter của Loki/OTel phải cấu hình multiline stage gom toàn bộ trace vào một log entry duy nhất; trường `message` giữ dòng exception chính, toàn bộ trace được đưa vào thuộc tính `exception.stacktrace`.
5. **Dịch vụ mới chưa có Profile (Zero-Profile Onboarding):**
   - Khi một ứng dụng lạ xuất hiện, hệ thống kích hoạt **Safe Fallback**:
     1. Thử parse dạng JSON. Nếu thành công, tự động trích xuất các trường phổ biến (`time/timestamp`, `level/severity`, `msg/message`).
     2. Nếu thất bại, chuyển sang chế độ `raw_text` profile.
     3. Đưa thông điệp vào Drain3 với namespace mặc định `default_unprofiled`.
     4. Trường chưa rõ được đánh dấu `explicit unknown fields`. **Tuyệt đối không tự động sinh rule actionable từ LLM hay gán mức P1** cho pattern mới của service chưa có profile.

### 3.3. Chuyển đổi từ Stateless Miner sang Stateful Parser

Hệ thống hiện tại chạy `DrainPatternMiner` hoàn toàn không lưu trạng thái (stateless), chỉ băm chuỗi và tra cứu trong file JSON cục bộ. Để dùng chung cho production, kiến trúc stateful cần đảm bảo:
- **Phân vùng cách ly (Tenant & Service Partitioning):** Mỗi `(application_id, service_id)` sở hữu một không gian mẫu (Template Catalog) độc lập. Không bao giờ trộn lẫn phân phối log của Cloud Service với IoT Camera.
- **Vòng đời & Quản lý bộ nhớ (Cluster Budget & Eviction):** Giới hạn tối đa $K$ cụm mẫu cho mỗi service (ví dụ $K = 500$). Khi vượt ngưỡng, áp dụng chính sách LRU (Least Recently Used) để loại bỏ các template rác không còn xuất hiện.
- **Tính bền vững (Persistence & Concurrency):** Lưu trữ định kỳ trạng thái cây Drain3 vào bảng `log_pattern_catalogs` trong PostgreSQL thông qua snapshot định kỳ hoặc khi shutdown. Sử dụng khóa lạc quan (optimistic locking) hoặc gán partition worker cố định theo service để tránh xung đột ghi đồng thời.
- **Định danh mẫu ổn định (Stable Pattern ID) và Versioning:**
  - `pattern_id` được sinh bằng hàm băm SHA-256 trên chuỗi template chuẩn hóa kết hợp với `parser_version`.
  - Khi nâng cấp parser hoặc quy tắc regex, tăng `parser_version` và duy trì bảng ánh xạ (Migration Mapping) để các pattern cũ không bị cảnh báo nhầm thành `NEW_PATTERN` hàng loạt.

### 3.4. Tách biệt Log Parsing khỏi Novelty và Rate Anomaly Scoring

```
[Log Stream] ---> [Structured Extraction & Drain3] ---> Canonical Event + Pattern ID
                                                              |
                  +-------------------------------------------+
                  |                                           |
                  v                                           v
       [Novelty Detection]                         [Rate Anomaly Scoring]
  Is this pattern new?                       Is current rate anomalous?
  - Check Catalog: first_seen                - Window Exposure & Coverage Gate
  - Tag: NOVEL (Observation only)            - Robust MAD Score (Z_mad >= 3.0)
  - NO P1 Alert without Corroboration!       - Poisson / Negative Binomial test
```

- **Nguyên tắc cốt lõi:** Việc phát hiện khuôn mẫu mới (`NOVEL`) chỉ là phát hiện sự thay đổi về mặt cú pháp (Novelty Detection). Nó **không đồng nghĩa với sự cố nghiêm trọng (Error/Incident)**. Một đợt release phần mềm mới hoặc cấu hình mới có thể sinh ra 10 template mới hoàn toàn bình thường.
- **Chấm điểm tỷ lệ lỗi (Robust Rate Scoring):**
  - Loại bỏ hoàn toàn công thức `baseline_spread = max(rate*0.2, 0.1)` giả tạo trong `miner.py`.
  - Sử dụng **Điểm số MAD vững chắc (Robust MAD-scaled Score)**:
    $$\text{Score}_{\text{MAD}} = \frac{\text{Rate} - \text{Median}(\text{History})}{\text{MAD} \times 1.4826}$$
    với $\text{MAD} = \text{Median}(|\text{Rate}_i - \text{Median}(\text{History})|)$. Điểm số này có khả năng chống chịu ngoại lai cực tốt, không bị các đợt bùng phát lỗi làm phồng baseline như phương pháp tính trung bình/độ lệch chuẩn thông thường.
  - Phải ghi rõ trong báo cáo và UI: đây là **Robust Score**, không tự diễn giải thành xác suất Gaussian hay độ tin cậy $p$-value nếu dữ liệu không chuẩn.
  - Với log hiếm (rare events, baseline = 0): Áp dụng kiểm định phân phối Poisson hoặc Binomial âm (Negative Binomial) với ngưỡng sàn tần suất (`frequency_floor >= 5`), tránh việc xuất hiện 1 log đơn lẻ cũng bị chia cho 0 và nổ cảnh báo.

---

## 4. NGUỒN SƠ CẤP VÀ BENCHMARK PROTOCOL

### 4.1. Nguồn sơ cấp (Primary Sources)

1. **Drain: An Online Log Parsing Approach with Fixed Depth Tree**  
   - Tác giả: Pinjia He, Jieming Zhu, Zibin Zheng, Michael R. Lyu.  
   - Xuất bản: *2017 IEEE International Conference on Web Services (ICWS)*, Honolulu, HI, USA, 2017.  
   - DOI: [10.1109/ICWS.2017.13](https://doi.org/10.1109/ICWS.2017.13). Preprint: [jiemingzhu.github.io/pub/pjhe_icws2017.pdf](https://jiemingzhu.github.io/pub/pjhe_icws2017.pdf).  
   - Truy cập: 09/10/2026.
2. **Drain3 Python Implementation**  
   - Repository chính thức: [https://github.com/logpai/Drain3](https://github.com/logpai/Drain3) (IBM / LogPAI).  
   - Phiên bản khảo sát: v0.9.11+. Giấy phép: MIT License.  
   - Đặc điểm: Hỗ trợ streaming parse, persistence (Kafka, Redis, File), masking có thể cấu hình.
3. **Spell: Streaming Parsing of System Event Logs using Longest Common Subsequence**  
   - Tác giả: Min Du, Feifei Li.  
   - Xuất bản: *2016 IEEE 16th International Conference on Data Mining (ICDM)*, Barcelona, Spain, 2016.  
   - DOI: [10.1109/ICDM.2016.0042](https://doi.org/10.1109/ICDM.2016.0042).  
   - Truy cập: 09/10/2026.
4. **Loghub & LogPAI Benchmark Repositories**  
   - Dataset repository: [https://github.com/logpai/loghub](https://github.com/logpai/loghub).  
   - Logparser toolkit: [https://github.com/logpai/logparser](https://github.com/logpai/logparser).  
   - Tập dữ liệu chuẩn: HDFS, BGL, Thunderbird, Android, Windows, Linux, Apache, Spark.
5. **OpenTelemetry Log Data Model Specification**  
   - Tài liệu chính thức: [https://opentelemetry.io/docs/specs/otel/logs/data-model/](https://opentelemetry.io/docs/specs/otel/logs/data-model/)  
   - Bản phát hành: v1.38.0 (2026). Định nghĩa rõ: Timestamp, ObservedTimestamp, SeverityNumber, SeverityText, Body, Attributes, TraceId, SpanId.
6. **Prometheus Alerting Rules Semantics & Alertmanager Configuration**  
   - Prometheus: [https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)  
   - Alertmanager: [https://prometheus.io/docs/alerting/latest/configuration/](https://prometheus.io/docs/alerting/latest/configuration/)  
   - Quy định về chu kỳ tính toán, chuyển trạng thái PENDING $\rightarrow$ FIRING qua `for`, và gom cụm qua `group_wait`, `group_interval`.

### 4.2. Khảo sát dữ liệu thực tế có sẵn trong repository

Qua rà soát mã nguồn:
- **Dữ liệu có trong repo:**
  - [`tests/fixtures/loki/connection_timeout.json`](file:///d:/AI/Agent_Tutorial/aiops-its/tests/fixtures/loki/connection_timeout.json): 1 dòng log mẫu JSON cho `sample-service`.
  - [`config/log_patterns.json`](file:///d:/AI/Agent_Tutorial/aiops-its/config/log_patterns.json): 4 pattern mẫu tĩnh cho 3 service (`sample-service`, `hotel-geo-service`, `user-service`).
  - [`config/its_smart_benchmark.yaml`](file:///d:/AI/Agent_Tutorial/aiops-its/config/its_smart_benchmark.yaml) và [`benchmark/results/smart-alerting-replay.json`](file:///d:/AI/Agent_Tutorial/aiops-its/benchmark/results/smart-alerting-replay.json): Dữ liệu tổng hợp (synthetic replay) hoàn toàn nội bộ cho 5 ca kiểm thử ITS (camera bitrate, RTSP latency, cabinet thermal, disk fill, missing data gap).
- **Dữ liệu chưa có:** Chưa có tập log thực tế lớn (production trace/logs) của cả Cloud lẫn thiết bị IoT thật trong repo. Mọi benchmark thực tế sẽ cần nạp thêm tập dataset công khai có gán nhãn (ví dụ Loghub HDFS/BGL cho Cloud và IoT device event logs).

### 4.3. Thiết kế Benchmark Replay Protocol dùng chung

#### Hai nhóm kiểm thử ngang hàng (Cohorts)
1. **Cloud Workload Cohort:**
   - *HTTP Service (sample-service / hotelReservation):* Lỗi 5xx tăng vọt, timeout kết nối database, crash loop/workload restart, log bình thường sau release phiên bản mới, đợt burst lưu lượng bình thường (False Alarm check).
   - *Kubernetes / Microservices (Loghub HDFS & BGL subset):* Lỗi tràn bộ nhớ, mất kết nối mạng pod.
2. **IoT / ITS Infrastructure Cohort:**
   - *Field Devices (Camera, PoE Switch, IoT Cabinet):* Mất nguồn lưới tủ, switch ngắt kết nối, camera RTSP latency tăng vọt lệch nhóm, collector bị gián đoạn, firmware cập nhật đổi format log.

#### Nguyên tắc Chronological Split (Không rò rỉ dữ liệu tương lai)
- Dữ liệu chuỗi thời gian của mỗi service/thiết bị được chia thành 3 phần nghiêm ngặt theo trục thời gian thực:
  $$\text{Train Window } [t_0, t_1) \;\longrightarrow\; \text{Validation Window } [t_1, t_2) \;\longrightarrow\; \text{Test Holdout Window } [t_2, t_3)$$
- Tuyệt đối không xáo trộn (no shuffle). Tại thời điểm đánh giá $t$, mô hình chỉ được phép sử dụng dữ liệu xảy ra trước $t$.
- Phải giữ lại một số dịch vụ/thiết bị hoàn toàn không tham gia quá trình tinh chỉnh (Unseen Service Holdout) để đo lường khả năng thích ứng khi onboard mới.

#### Bộ chỉ số đánh giá (Evaluation Metrics)
1. **Chất lượng Log Parsing & Template Mining:**
   - *Grouping Accuracy (GA):* Tỷ lệ các cặp log cùng template ground-truth được gom vào cùng một cụm.
   - *Parsing Accuracy (PA):* Tỷ lệ các dòng log được trích xuất chính xác 100% template và parameters.
   - *False Merge Rate on Status Codes:* Tỷ lệ các log khác biệt về mã lỗi/mã trạng thái bị gộp sai thành một cụm (Mục tiêu: **0.0%**).
2. **Chất lượng Phát hiện & Cảnh báo (Detection & Alert Quality):**
   - *Event/Incident-level Precision, Recall, F1-score.*
   - *Time-to-Detect (TTD) & Time-to-Notify (TTN):* Đo lường $p50, p95, p99$.
   - *False Alerts per Entity-Day:* Số lượng cảnh báo sai trung bình trên mỗi thực thể trong 24 giờ.
   - *Flapping Rate:* Tỷ lệ cảnh báo bị bật/tắt liên tục trong cửa sổ 10 phút.
3. **Hiệu năng Vận hành (System Operational Metrics):**
   - Thông lượng parsing (logs/sec trên 1 CPU core).
   - Mức tiêu thụ RAM tối đa theo số lượng cụm (MB / 10,000 clusters).
   - Tốc độ khởi động lại và khôi phục trạng thái từ DB (Warmup Latency).

---

## 5. THIẾT KẾ MVP DÙNG CHUNG CHO CLOUD VÀ IOT

### 5.1. Mô hình Hợp đồng Dữ liệu Chuẩn hóa (Canonical Contracts)

Tách biệt hoàn toàn tầng Adapter, tầng Lõi Thuật toán và tầng Chính sách Cảnh báo:

```
[Raw Sources: Loki / OTel / Syslog / Device Events]
                        |
                        v
     +------------------------------------+
     |      TELEMETRY SOURCE ADAPTER      |
     |   - Unpack transport & format      |
     |   - Redact sensitive tokens        |
     +------------------------------------+
                        |
                        v
     +------------------------------------+
     |      CANONICAL TELEMETRY EVENT     |  <--- Based on OTel Log Model
     |   - observed_at, ingested_at       |
     |   - source_id, env, tenant, entity |
     |   - severity, event_type           |
     |   - attributes & parameters        |
     |   - trace_id, span_id (optional)   |
     +------------------------------------+
                        |
            +-----------+-----------+
            |                       |
            v                       v
     [Template Mining]      [Signal Extraction]
     (Drain3 / Parser)      (Gauge / Counter / Rate)
            |                       |
            +-----------+-----------+
                        |
                        v
     +------------------------------------+
     |       ALGORITHM CORE ENGINE        |  <--- NO IoT / Cloud branches!
     |   - Seasonal Robust (Median/MAD)   |  <--- Operates only on Canonical
     |   - Robust Linear Forecast (Huber) |       Signals & SeriesKey
     |   - Peer MAD Outlier               |
     |   - Novelty / Rate Spike Scorer    |
     +------------------------------------+
                        |
                        v
     +------------------------------------+
     |          POLICY & LIFECYCLE        |  <--- Config-driven rules
     |   - Persistence & Recovery streaks |  <--- Signal Class SLA matrix
     |   - Corroboration verification     |
     +------------------------------------+
                        |
                        v
     [Actionable Incident & Notifications & RCA]
```

#### Định nghĩa `CanonicalEvent` và `CanonicalSignal`
```python
@dataclass(frozen=True, slots=True)
class CanonicalEvent:
    event_id: str
    observed_at: float          # Thời điểm thiết bị/app tạo log (epoch seconds)
    ingested_at: float          # Thời điểm collector tiếp nhận
    source_id: str              # Telemetry source identifier
    environment: str            # development, pilot, staging, production
    application_id: str         # Tên hệ thống / tenant
    entity_id: str              # Pod ID, Container ID, Hostname, Device ID
    entity_kind: str            # service, pod, host, switch, camera, cabinet
    severity: str               # DEBUG, INFO, WARN, ERROR, FATAL (Chuẩn hóa)
    event_type: str             # Mã sự kiện có cấu trúc (ví dụ: DBTimeout, MainsLost)
    message: str                # Thông điệp text tự do
    attributes: Mapping[str, object]  # Các trường có cấu trúc (HTTP status, port...)
    parameters: tuple[object, ...]    # Tham số trích xuất từ template mining
    trace_id: str | None = None
    span_id: str | None = None
    raw_redacted: str | None = None
    parser_quality: str = "structured" # "structured", "mined_drain3", "raw_fallback"
```

#### Khử bỏ phụ thuộc ITS khỏi `SeriesKey` và `SeriesReader`
Xóa bỏ hoàn toàn phụ thuộc vào `aiops_its.its.topology` trong `series.py` và `prometheus.py`. Thay vào đó, đưa vào giao diện `InventoryProvider` chung:
```python
class InventoryProvider(Protocol):
    def get_entity_kind(self, entity_label: str) -> str: ...
    def get_eligible_entities(self, application_id: str, kind: str) -> list[str]: ...
    def get_entity_metadata(self, entity_id: str) -> Mapping[str, object]: ...
```
- Cloud implementation đọc từ `service_catalog.yaml` hoặc Kubernetes API.
- IoT implementation đọc từ `its.topology`.
- Lõi `SmartAlertWorker` và `SmartDetectionService` chỉ nhận `InventoryProvider` qua Dependency Injection, không import bất kỳ package con nào của ITS.

### 5.2. Ma trận Chính sách Cảnh báo (Policy Matrix)

| Lớp tín hiệu (Signal Class) | Ví dụ sự cố (Cloud & IoT) | Điều kiện kích hoạt (Violation Condition) | Persistence | Recovery | Corroboration yêu cầu | Criticality / Action |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Class 1: Binary Failure (Chắc chắn)** | Cloud: Pod OOMKilled, Database Connection Refused.  IoT: Mất điện lưới tủ kỹ thuật, Switch ngắt nguồn. | Direct health probe = 0 hoặc Error Code đặc thù xuất hiện với bằng chứng rõ ràng. | **1 tick** (Tức thì $\le 10\text{s}$) | 3 ticks | Không cần. Kích hoạt trực tiếp. | **P1 Critical:** Bắn thông báo ngay, tạo Incident khẩn cấp. |
| **Class 2: Statistical Degradation** | Cloud: p95 Latency tăng gấp 3, Tỷ lệ lỗi 5xx tăng.  IoT: Camera bitrate giảm sâu so với lịch tuần. | Metric vượt ngưỡng độ nhạy của Seasonal Median/MAD baseline ($\ge 3.0\sigma$). | **3 ticks** liên tiếp (120s – 180s) | 5 ticks | Không bắt buộc, nhưng tăng độ ưu tiên nếu có nhiều peer cùng bị. | **P2 Warning:** Báo động suy giảm dịch vụ, kích hoạt RCA tìm nguyên nhân. |
| **Class 3: Peer Group Outlier** | Cloud: 1 pod trong cùng Deployment phản hồi chậm gấp 5 lần các pod khác.  IoT: 1 camera có RTSP latency cao vọt so với cùng model tại cùng nút giao. | Điểm số Cross-Peer MAD vượt ngưỡng nhạy cảm ($\ge 3.0\sigma$), tối thiểu 4 peers cùng loại. | **3 ticks** | 5 ticks | Cần kiểm tra peer group metadata phải hoàn toàn đồng nhất. | **P2 Warning:** Đề xuất cô lập hoặc restart thực thể bất thường. |
| **Class 4: Capacity Limit Forecast** | Cloud: Dung lượng đĩa / Table space dự báo đầy trong 2 giờ tới.  IoT: Nhiệt độ tủ dự báo vượt 70°C trong 30 phút tới. | Huber Linear regression dự báo đường biên bi quan chạm giới hạn trong Horizon. | **3 ticks** | 5 ticks | rolling-origin hindcast coverage $\ge 80\%$, sai số lịch sử trong giới hạn. | **P3 Warning (Predictive):** Gán nhãn `predictive: true`, tạo ticket bảo trì chủ động. |
| **Class 5: Telemetry Silence** | Cloud: Service ngừng đẩy metric và log.  IoT: Bộ giám sát tủ im lặng (MQTT LWT offline). | Mất dữ liệu liên tục trong khoảng thời gian `silence_timeout`. | **2 ticks** | 2 ticks | Phân biệt rõ `TELEMETRY_SILENCE`, không suy đoán là crash hay mất nguồn. | **P2 / P3:** Cảnh báo mất khả năng giám sát thực thể. |

### 5.3. Quy trình Triển khai An toàn (Shadow Mode Rollout & Rollback)

1. **Mặc định khi Onboard (Phase 1: Shadow Mode):**
   - Mọi monitor mới (Cloud hay IoT) đều bắt buộc bắt đầu với `mode: shadow` trong cấu hình YAML.
   - Worker chạy tính toán, ghi nhận durable state vào PostgreSQL, xuất metric chẩn đoán ra Prometheus, nhưng metric `smart_monitor_alarm_active` giữ cố định là `0`.
   - **Tiêu chí Shadow Soak (Soak Gate):**
     - Chạy ngâm tối thiểu 7 ngày liên tục trên môi trường thật (hoặc replay qua toàn bộ dataset kiểm thử).
     - Tỷ lệ cảnh báo sai: $\le 0.5$ false alert / entity-week.
     - Zero crash hoặc memory leak trên Worker.
2. **Kích hoạt Production (Phase 2: Alert Mode):**
   - Sau khi đáp ứng tiêu chí ngâm, Operator chuyển cấu hình monitor sang `mode: alert`.
   - Worker tự động cập nhật cấu hình qua cơ chế hot-reload `_apply_reload` mà không cần restart tiến trình.
   - Khi chuyển phase sang `FIRING`, `is_actionable` chuyển thành `True`, Prometheus firing rule kích hoạt và gửi cảnh báo tới Alertmanager.
3. **Rollback khẩn cấp (Phase 3: Fast Rollback):**
   - Nếu phát hiện alert storm hoặc model bị drift: Chỉ cần sửa lại `mode: shadow` hoặc `enabled: false` trong YAML.
   - Worker tự động thu hồi (retire) các alarm chưa giải quyết về trạng thái `RETIRED_UNVERIFIED` ([`worker.py:485-526`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py#L485-L526)), lập tức dập tắt cảnh báo mà không làm mất lịch sử điều tra.

### 5.4. Ví dụ Thực tế: Onboarding 1 Cloud Service và 1 IoT Device mà KHÔNG sửa Core

#### Ví dụ 1: Onboard Cloud Service mới (`payment-api` - Go/HTTP)
Chỉ cần cung cấp cấu hình qua các tệp YAML hiện hữu:
1. **Log Profile** (`config/log_profiles.yaml`):
   ```yaml
   - log_type: payment_json
     parser: json
     field_mapping:
       timestamp: time
       severity: level
       message: msg
       event_type: error_code
     query_templates:
       error_logs: '{service="payment-api", environment="{environment}"} | json | level=~"ERROR|FATAL"'
   ```
2. **Service Catalog** (`config/service_catalog.yaml`):
   ```yaml
   applications:
     fintech-core:
       services:
         payment-api:
           kind: http
           workloads:
             - match: {container: payment-api}
               telemetry:
                 logs:
                   - profile: payment_json
                     templates: [error_logs]
                     priority: 10
           metrics:
             request_error_rate: [http_requests_5xx_rate]
   ```
3. **Smart Monitor** (`config/smart_monitors.yaml` - được tổng quát hóa):
   ```yaml
   - kind: anomaly
     monitor_id: payment-api-error-rate-anomaly
     enabled: true
     mode: shadow
     source_id: vietops-cloud
     segment: k8s-production
     environment: production
     application_id: fintech-core
     entity_label: service
     expression: 'http_requests_5xx_rate'
     value_type: gauge
     unit: rps
     direction: above
     resolution_floor: 0.1
     evaluation_interval_seconds: 60
     persistence_evaluations: 2
     recovery_evaluations: 5
     algorithm: seasonal_robust
     seasonality: daily
     slot_minutes: 15
     sensitivity: 3.0
     retention_days: 7
   ```

#### Ví dụ 2: Onboard IoT Device mới (`smart-energy-meter` - MQTT/Modbus)
1. **Log Profile** (`config/log_profiles.yaml`):
   ```yaml
   - log_type: energy_meter_events
     parser: json
     field_mapping:
       timestamp: ts
       severity: status
       message: event_desc
       event_type: alarm_flag
     query_templates:
       device_events: '{service="energy-collector"} | json | meter_id="{service}"'
   ```
2. **Smart Monitor** (`config/smart_monitors.yaml`):
   ```yaml
   - kind: forecast
     monitor_id: transformer-temperature-forecast
     enabled: true
     mode: shadow
     source_id: vietops-iot
     segment: substation-alpha
     environment: production
     application_id: grid-monitoring
     entity_label: device_id
     expression: 'transformer_winding_temp_celsius'
     value_type: gauge
     unit: celsius
     direction: above
     resolution_floor: 0.5
     evaluation_interval_seconds: 60
     persistence_evaluations: 3
     recovery_evaluations: 5
     algorithm: robust_linear
     metric_family: thermal
     limit: 85.0
     limit_source: "transformer manufacturer technical datasheet"
     fit_window_seconds: 3600
     horizon_seconds: 1200
     hindcast_min_coverage_ratio: 0.8
   ```

*Chứng minh:* Cả hai trường hợp trên đều đi qua cùng một pipeline:
`Prometheus / Loki Query -> Series Key Normalization -> Huber/MAD Detection -> AlarmState Lifecycle -> Exporter / Webhook`.
Tuyệt đối không cần thêm một dòng lệnh `if service == "payment-api"` hay `if device == "energy-meter"` nào trong detector core!

---

## 6. DANH SÁCH SỬA ĐỔI ƯU TIÊN VÀ ĐIỂM ĐỔI KIẾN TRÚC

### 6.1. Danh sách Sửa nhỏ Ưu tiên (Priority Bug Fixes)
1. **Fix Defect `new_alarm`:**
   - *Tệp ảnh hưởng:* [`src/backend/aiops_its/detection/smart/lifecycle.py:54-79, 255-256`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L54-L79), [`worker.py:435-446`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py#L435-L446).
   - *Nội dung sửa:* Thêm `persistence_evaluations` và `recovery_evaluations` vào tham số của `new_alarm` và `_handle_config_change`. Truyền đầy đủ các giá trị này từ `spec` vào `new_alarm` trong `_commit_one`.
2. **Bảo toàn HTTP Status Codes và Trích xuất Parameters trong `DrainPatternMiner`:**
   - *Tệp ảnh hưởng:* [`src/backend/aiops_its/rca/miner.py:87-146`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/miner.py#L87-L146).
   - *Nội dung sửa:* Thay đổi regex thay thế số nguyên. Không mask các mã số 3 chữ số đứng sau các từ khóa HTTP/Status/Code. Bổ sung trích xuất tham số vào `PatternEvaluation`.
3. **Sửa thống kê giả trong `PatternCatalog`:**
   - *Tệp ảnh hưởng:* [`src/backend/aiops_its/rca/miner.py:258-278`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/miner.py#L258-L278).
   - *Nội dung sửa:* Cập nhật spread theo rolling MAD hoặc phương sai thực tế thay vì giữ nguyên giá trị khởi tạo `0.2 * rate`. Đổi nhãn `Z=...σ` thành `Score=... (robust)`. Bổ sung leaky update cho baseline rate ngay cả khi có spike để chống khóa chết vĩnh viễn (permanent spike lockout).
4. **Bỏ gán cứng `limit: 20` khi tính toán tần suất Log:**
   - *Tệp ảnh hưởng:* [`src/backend/aiops_its/rca/evidence.py:508, 1076`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/rca/evidence.py#L508).
   - *Nội dung sửa:* Tách biệt việc lấy mẫu log hiển thị (20 dòng) khỏi việc đếm tổng số lượng log. Sử dụng query đếm của Loki (`count_over_time`) để có tổng số lượng log thực tế trong cửa sổ thời gian.
5. **Khắc phục Dead-End Lockout trong `_handle_config_change`:**
   - *Tệp ảnh hưởng:* [`src/backend/aiops_its/detection/smart/lifecycle.py:226-237, 259-265`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L259-L265).
   - *Nội dung sửa:* Khi một unresolved alarm bị chuyển sang `RETIRED_UNVERIFIED`, khởi tạo ngay alarm song song dưới cấu hình mới. Trong `_advance_retired`, nếu dữ liệu vẫn bất thường thì cho phép chuyển trạng thái theo cấu hình mới thay vì bị khóa vĩnh viễn ở trạng thái đã nghỉ hưu.
6. **Sửa lỗi reset recovery streak khi mạng chập chờn (Jitter Resilience):**
   - *Tệp ảnh hưởng:* [`src/backend/aiops_its/detection/smart/lifecycle.py:205-206`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py#L205-L206).
   - *Nội dung sửa:* Khi thiếu dữ liệu (`missing_data`) trong pha `RECOVERING`, giữ nguyên `normal_streak` (không reset về 0) nếu khoảng trống dữ liệu nằm trong ngưỡng `max_gap_seconds`, tránh giam cầm alarm ở trạng thái `RECOVERING` vô hạn hoặc gây flapping.
7. **Tối ưu hóa Bulk Claims & Batch Commit trong Repository:**
   - *Tệp ảnh hưởng:* [`src/backend/aiops_its/detection/smart/repository.py:65-120`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/repository.py#L65-L120), [`worker.py:390-406`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py#L390-L406).
   - *Nội dung sửa:* Bổ sung `bulk_claim` và `bulk_commit_evaluation` thực thi 1 câu lệnh SQL duy nhất cho toàn bộ danh sách series của monitor thay vì chạy vòng lặp tuần tự từng dòng, giảm tải I/O PostgreSQL từ 1.000 round-trips xuống 2 round-trips cho mỗi tick đánh giá.

### 6.2. Các điểm Đổi Kiến trúc Lớn (Architectural Changes)
1. **Decoupling ITS Topology khỏi Smart Detection Core:**
   - Tách [`src/backend/aiops_its/detection/smart/series.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/series.py) và [`prometheus.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/prometheus.py) khỏi `aiops_its.its.topology`. Định nghĩa `InventoryProvider` protocol tổng quát và kết nối vào `ServiceRegistry` cho Cloud và `Topology` cho ITS.
2. **Nâng cấp từ Stateless Regex sang Stateful Drain3 Engine:**
   - Tích hợp thư viện Drain3 chính thức với persistent storage trên PostgreSQL. Lưu trữ và phân vùng template theo `service_id`.
3. **Cơ chế Lập lịch Worker Đa tần số (Multi-Cadence Scheduler):**
   - Thay thế vòng lặp đơn `run_forever` với sleep 60s bằng một scheduler hàng đợi ưu tiên hỗ trợ đa tần số, cho phép các monitor P1 chạy chu kỳ 5s-10s trong khi monitor forecast chạy chu kỳ 60s-300s.

---

## 7. NHỮNG ĐIỀU CHƯA BIẾT VÀ BẰNG CHỨNG CẦN THU THẬP

### 7.1. Phân loại mức độ bằng chứng hiện tại

| Hạng mục nghiên cứu | Mức độ bằng chứng hiện tại | Bằng chứng đã có trong repo | Bằng chứng còn thiếu cần thu thập |
| :--- | :--- | :--- | :--- |
| **Lifecycle State Transitions & Defects** | **Code Inspection + Unit Test** | Đã xác nhận 100% qua đọc mã nguồn [`lifecycle.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/lifecycle.py), [`worker.py`](file:///d:/AI/Agent_Tutorial/aiops-its/src/backend/aiops_its/detection/smart/worker.py) và test suite unit test. | Cần probe thực nghiệm với `persistence=1` để ghi nhận log hành vi thực tế. |
| **Worker Scheduler & Prometheus Query Timing** | **Code Inspection** | Đã xác nhận chu kỳ ngủ cứng 60s trong `worker.py` và `evaluation_interval_seconds` chỉ truyền vào step PromQL. | Cần benchmark đo lường jitter và thời gian xử lý thực tế dưới tải nhiều monitor. |
| **DrainPatternMiner Semantics Loss** | **Code Inspection + Unit Test** | Đã xác nhận regex `\b\d+\b` gộp HTTP 200/500 và không trích xuất parameters. | Cần chạy replay trên tập log thực tế để đo tỷ lệ False Merge. |
| **Tổng quát hóa cho Cloud Service** | **Giả thuyết Thiết kế (Hypothesis)** | Đã có schema `service_catalog.yaml`, `log_profiles.yaml`, `cloud_topology.yaml`. | Chưa chạy thử nghiệm Smart Series Reader trên Prometheus Cloud metrics thực tế (đang vướng lỗi binding topology ITS). |
| **Dự báo Sự cố (Forecast Accuracy)** | **Synthetic Replay Test** | File `smart-alerting-replay.json` chứa kết quả replay Huber regression trên dữ liệu sinh nhân tạo. | Chưa có dữ liệu thực tế từ cảm biến hay đĩa cứng thật để chứng minh ETA tin cậy. |
| **Giám sát Log-Only vs Multimodal** | **Lý thuyết Observability** | Phân tích logic: Không thể phân biệt mất nguồn và log silence nếu chỉ đọc log. | Cần xây dựng probe thực nghiệm tắt collector để đo phản ứng của hệ thống. |

### 7.2. So sánh Khả năng Chế độ Log-Only vs Multimodal (Logs + Metrics + Traces + Probes)

1. **Chế độ Log-Only:**
   - *Khả năng:* Rất tốt trong việc phát hiện các lỗi ứng dụng có bắn exception tường minh (HTTP 500, NullPointerException, DB Connection Timeout, Panic).
   - *Hạn chế chí mạng:* Khi một dịch vụ chết hẳn (Crash Loop, Host Down, Power Outage, Kernel Panic) hoặc collector bị ngắt, dịch vụ sẽ **hoàn toàn im lặng (Silence)**. Hệ thống log-only không thể phân biệt giữa *"Hệ thống đang hoạt động hoàn hảo nên không có log lỗi"* và *"Hệ thống đã chết hoàn toàn nên không còn phát ra log"*. Hơn nữa, việc dự báo sự cố mất nguồn hay suy giảm phần cứng từ text log là bất khả thi nếu log không chứa metric đo đạc liên tục.
2. **Chế độ Đa phương thức (Multimodal - Khuyến nghị bắt buộc):**
   - Kết hợp nhịp tim (`up` probe / ICMP / HTTP health check) để khẳng định tính sống còn.
   - Kết hợp Metrics để đo lường các chỉ số vật lý liên tục (nhiệt độ, dung lượng đĩa, tỷ lệ lỗi, độ trễ p95) phục vụ dự báo (Forecast) và phát hiện dị biệt (Outlier).
   - Kết hợp Logs để giải thích ngữ cảnh và trích xuất chi tiết nguyên nhân gốc (RCA).
   - Kết hợp Traces để xác định vị trí lan truyền lỗi qua các tầng vi dịch vụ (Blast Radius).

---

## 8. REMAINING QUESTIONS, GAPS VÀ KHUYẾN NGHỊ THỰC HIỆN

### 8.1. Các câu hỏi chưa thể giải đáp hoàn toàn từ codebase
1. **Khả năng chịu tải đồng thời của Asyncpg Connection Pool:** Khi hạ chu kỳ worker xuống 5s-10s với hàng trăm monitors, pool mặc định của asyncpg (10-20 connections) có bị cạn kiệt hay gây nghẽn kết nối với PostgreSQL không? Cần đo lường qua stress test cô lập (isolated probe).
2. **Tuân thủ bảo mật và dữ liệu nhạy cảm:** Cần rà soát chính sách bảo mật (PII/GDPR) đối với trường `raw_redacted` khi lưu trữ đoạn trích log vào bảng PostgreSQL của hệ thống cảnh báo.

### 8.2. Khu vực có bằng chứng yếu hoặc chưa thể kết luận
1. **Độ ổn định của Drain3 dưới luồng log bùng nổ dị biệt (Log Explosion):** Khi vi dịch vụ Cloud bị crashloop sinh ra hàng triệu dòng stack trace dị biệt, mức tiêu thụ RAM của cây phân cụm Drain3 có bị phình to trước khi cơ chế eviction kích hoạt không?
2. **Độ tin cậy của thuật toán dự báo (Storage Capacity Forecast):** Do monitor này đang bị tắt (`enabled: false`) do thiếu exporter lưu lượng đĩa thực tế, độ chính xác của thuật toán `robust_linear` trên chuỗi thời gian đĩa cứng chưa có bằng chứng thực tế tại runtime.

### 8.3. Manh mối kỹ thuật ưu tiên cho người triển khai tiếp theo
- **Ưu tiên 1:** Tách bỏ hoàn toàn import `LABEL_KEY_BY_KIND` ra khỏi `series.py` và tái cấu trúc `prometheus.py` để mở đường cho việc đăng ký monitor Cloud đầu tiên.
- **Ưu tiên 2:** Sửa defect `new_alarm` trong `lifecycle.py` và viết unit test xác nhận `persistence_evaluations: 1` chuyển trạng thái sang `FIRING` ngay tick đầu tiên.
- **Ưu tiên 3:** Tải một tập con dataset chuẩn (Loghub HDFS hoặc BGL) vào thư mục test fixtures để làm baseline benchmark chuẩn hóa trước khi thay thế `DrainPatternMiner`.

### 8.4. Khuyến nghị Thực hiện theo Thứ tự và Điều kiện Chuyển từ Research sang Implementation
Để đảm bảo an toàn tuyệt đối cho hệ thống đang vận hành, quy trình chuyển đổi phải tuân thủ nghiêm ngặt 4 giai đoạn với các điều kiện tiên quyết (Transition Gates):

```
[Phase 1: Core Hotfix] ---> Gate 1 Passed ---> [Phase 2: Registry Decoupling]
                                                        │
                                                        ▼ Gate 2 Passed
[Phase 4: Shadow Soak & Prod] <--- Gate 3 Passed <--- [Phase 3: Drain3 & Robust Scoring]
```

1. **Giai đoạn 1: Hotfix & Khử lỗi cốt lõi (Core Hotfix - Dự kiến 1 tuần)**
   - *Mục tiêu:* Sửa các lỗi nghiêm trọng đã xác minh trong mã nguồn hiện có mà không làm đảo lộn cấu trúc.
   - *Nhiệm vụ:*
     - Vá lỗi `new_alarm` và `_handle_config_change` trong `lifecycle.py` (hỗ trợ `persistence=1` và chống dead-end lockout).
     - Bảo vệ mã HTTP status code (200, 4xx, 5xx) trong `miner.py`.
     - Khắc phục lỗi reset `normal_streak` khi missing data trong `lifecycle.py`.
   - *Điều kiện chuyển tiếp (Gate 1):* 100% unit tests trong `tests/unit/detection/smart/` và `tests/unit/rca/` vượt qua; bổ sung unit test xác nhận monitor `persistence=1` chuyển sang `FIRING` ngay tick đầu tiên.

2. **Giai đoạn 2: Tách trừu tượng đa miền & Tích hợp Registry có sẵn (Decoupling & Registries - Dự kiến 2 tuần)**
   - *Mục tiêu:* Mở đường cho Cloud Services dùng chung lõi smart alerting.
   - *Nhiệm vụ:*
     - Tạo giao diện `EntityInventoryProvider` trong `detection.smart`, gỡ bỏ import `LABEL_KEY_BY_KIND` và `load_configured_topology`.
     - Nối `EntityInventoryProvider` vào `ServiceRegistry` (`service_catalog.yaml`) cho Cloud và `Topology` cho ITS.
     - Tái cấu trúc `worker.py` và `repository.py` sang `bulk_claim` và `bulk_commit_evaluation`.
   - *Điều kiện chuyển tiếp (Gate 2):* Chạy thành công ít nhất 1 monitor Cloud (`payment-api-error-rate-anomaly`) trên môi trường local compose ở chế độ `shadow` mà không phát sinh ngoại lệ `EntityBindingError`.

3. **Giai đoạn 3: Nâng cấp Log Mining sang Drain3 Stateful & Chấm điểm Vững (Robust Scoring - Dự kiến 2 tuần)**
   - *Mục tiêu:* Cung cấp năng lực phân tích log có cấu trúc chuẩn OTel và bảo toàn ngữ cảnh cho LLM Agent.
   - *Nhiệm vụ:*
     - Triển khai pipeline Structured-First (bóc tách JSON/logfmt trước khi template mining).
     - Tích hợp thư viện Drain3 với persistence catalog lưu trên PostgreSQL, phân vùng theo service.
     - Thay thế Z-score giả mạo trong `PatternCatalog` bằng Robust MAD Score.
   - *Điều kiện chuyển tiếp (Gate 3):* Đạt Parsing Accuracy $\ge 90\%$ trên benchmark replay, tỷ lệ mã lỗi HTTP bị mask thành `<*>` đạt tuyệt đối 0.0%.

4. **Giai đoạn 4: Đánh giá Shadow ngâm và Kích hoạt Production (Shadow Soak & Production Rollout - Dự kiến 3 tuần)**
   - *Mục tiêu:* Chứng minh tính ổn định dưới tải thực tế trước khi gửi cảnh báo thật.
   - *Nhiệm vụ:*
     - Chạy ngâm toàn bộ monitor ở chế độ `mode: shadow` tối thiểu 7 ngày liên tục.
     - Đo lường tỷ lệ cảnh báo sai ($\le 0.05$ false alerts / entity-day) và độ trễ thông báo ($p95 \le 25\text{s}$ cho P1).
     - Tổ chức duyệt nghiệm thu (Go/No-Go Gate) trước khi chuyển cấu hình từ `shadow` sang `alert`.

---
*Báo cáo được hoàn thành theo tiêu chuẩn kỹ thuật nghiêm ngặt của dự án AIOps-ITS, không chỉnh sửa product code hoặc cấu hình runtime.*
