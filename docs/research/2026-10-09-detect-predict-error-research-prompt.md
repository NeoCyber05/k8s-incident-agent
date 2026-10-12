# Prompt research Detect / Predict Error dùng chung cho Cloud và IoT

Sao chép nội dung từ phần bên dưới để giao cho agent research có quyền đọc repo và tìm tài liệu trên Internet.

---

Bạn là research engineer về observability, online anomaly detection và log parsing. Hãy nghiên cứu cách tổng quát hóa Detect / Predict Error trong repo `D:\AI\Agent_Tutorial\aiops-its` để dùng chung cho cloud services và IoT/ITS.

Mục tiêu: một lõi thuật toán và lifecycle dùng chung, có thể onboard application/service/device mới qua adapter, schema mapping, catalog và policy cấu hình; không thêm nhánh domain/service vào thuật toán mỗi lần mở rộng. Cảnh báo nhanh các sự cố nghiêm trọng; kiểm soát false alarm cho tín hiệu nhiễu và forecast; phân cụm log không làm mất trạng thái lỗi có ý nghĩa. Cloud và IoT là hai nhóm acceptance ngang nhau. ITS hiện có là một trường hợp kiểm thử, không phải mô hình mặc định của lõi.

Chỉ research và viết báo cáo. Không sửa product code/config, cài dependency, đổi mode monitor, chạy fault injection hoặc thao tác cluster. Không branch, stage, commit, push. Giữ nguyên thay đổi đang có. Nếu cần prototype/benchmark, đề xuất phạm vi và lệnh để người dùng duyệt trước.

## 0. Phạm vi tổng quát hóa bắt buộc

Phân biệt rõ ba phần: nguồn/định dạng telemetry; thuật toán phát hiện/học baseline; quyết định cảnh báo theo semantics và SLO. Log parsing có thể dùng chung cho cloud và IoT, nhưng cùng một template mới hoặc error rate không mặc định có cùng mức độ nghiêm trọng. Không coi mọi tác vụ Detect/Predict/RCA chỉ là xử lý chuỗi log.

Nghiên cứu flow chung:

`source adapters -> canonical events/signals -> structured extraction/template mining -> novelty/rate/sequence/change detection hoặc forecasting -> policy/lifecycle -> incident/evidence/RCA/notification`.

Ranh giới đề xuất phải được kiểm chứng với code:

- Adapter xử lý transport và format: Loki/OTel/application logs, syslog hoặc device events; dùng adapter hiện có khi phù hợp. Không bắt buộc tích hợp mọi cloud provider.
- Canonical event giữ observed/event time, ingestion time, nguồn, tenant/application/environment/entity, severity, event identity, attributes/parameters, trace/span IDs nếu có, raw evidence đã redaction và parser/version/quality. Tham khảo OTel Log Data Model; trường không có phải được biểu diễn là thiếu, không suy đoán.
- Algorithm core làm việc trên events/signals chuẩn hóa, không import IoT-specific models hoặc branch theo tên service/device. Baseline/state vẫn được phân vùng theo identity và cohort phù hợp; dùng chung code không có nghĩa trộn phân phối cloud và IoT.
- Policy cấu hình signal kind, điều kiện vi phạm, criticality/SLO, freshness, persistence, recovery và các bằng chứng corroboration tùy chọn. Forecast cần target/limit/horizon được khai báo, không suy ra limit vật lý hay SLO chỉ từ log text.
- Agent điều tra trên evidence contract chung và capability discovery. Kiến thức domain đi qua catalogs/profiles/runbooks; service mới có fallback an toàn khi chưa có profile. Nếu đề xuất LLM hỗ trợ khám phá schema, chỉ rõ vai trò, confidence và validation; không coi diễn giải LLM là ground truth hoặc tự ý tạo rule actionable.

Định nghĩa operational boundary: binary failure có bằng chứng rõ, statistical degradation, novelty và predictive signal là các loại tín hiệu, không phải nhánh `if cloud`/`if iot`. P1 dựa trên tác động và policy, không chỉ dựa vào một chữ ERROR trong log.

Đánh giá riêng hai chế độ: log-only và logs + metrics/traces/health probes. Service/device ngừng phát log không tự chứng minh healthy hoặc failure. Nếu log-only không đủ phát hiện outage, nêu rõ cần heartbeat/probe hoặc chỉ kết luận telemetry silence. Forecast từ log cần time series có exposure/coverage; không hứa dự đoán mất nguồn từ template mới.

## 1. Bắt đầu bằng code thực tế

Dùng CodeGraph trước khi đọc indexed code. Khi có staleness banner, đọc trực tiếp các file được nêu. Xác nhận root/current checkout; các nhận định dưới đây là điểm xuất phát được quan sát ngày 09/10/2026, phải kiểm tra lại trong checkout hiện tại.

Các điểm vào:

- `src/backend/aiops_its/detection/smart/lifecycle.py`: `new_alarm`, `advance_alarm`, `_advance_ready`, `_advance_missing_data`.
- `src/backend/aiops_its/detection/smart/worker.py`: `_commit_one`, `tick`, `run_forever`.
- `src/backend/aiops_its/detection/smart/config.py`, `models.py`, `service.py`, `series.py`, `prometheus.py`, `exporter.py`, `repository.py`.
- `src/backend/aiops_its/apps/smart_alert_worker.py` và cấu hình tick trong `infra/local/compose.yaml`.
- `config/its_smart_monitors.yaml`.
- `infra/local/prometheus/{prometheus.yml,its_rules.yml,its_smart_rules.yml}`.
- `infra/local/alertmanager/alertmanager.yml`.
- `src/backend/aiops_its/rca/miner.py`: `DrainPatternMiner`, `PatternCatalog`, `LogPatternAnalyzer`.
- Callers trong `rca/evidence.py`, `agent/gala/bundles.py`, đường Alertmanager -> ingestion -> incident -> RCA -> notification.
- Extension points hiện có: `rca/log_profiles.py`, `config/log_profiles.yaml`, `config/service_catalog.yaml`, `config/signal_families.yaml`, các telemetry adapters/catalogs. Xác minh `LogProfileRegistry`, `ServiceRegistry`, `SignalFamilyRegistry`, `_select_log_bindings` và evidence gateway; ưu tiên mở rộng hợp đồng hiện hữu trước khi đề xuất hệ thống song song.
- Cloud evidence/topology/metrics đang có, bao gồm `config/cloud_topology.yaml`, `config/cloud_metric_queries.yaml`; phân biệt topology cấu hình và dependency có quan sát runtime.
- `tests/unit/detection/smart/`, `tests/unit/rca/test_pattern_miner.py`, Prometheus rule tests và benchmark smart-alerting hiện có.

Các quan sát cần xác nhận (ITS config dưới đây chỉ là ví dụ checkout hiện tại, không giới hạn thiết kế):

1. Lifecycle mặc định persistence=3, recovery=5. Lần abnormal đầu tiên đã tăng streak. Với ba quan sát mới, READY, abnormal liên tiếp và cadence đúng 60s, khoảng từ quan sát đầu đến FIRING là 120s; từ sự cố thực tế thường khoảng 120-180s, chưa tính acquisition, processing, export và notification. Không gọi đây là thời gian tối thiểu 3 phút. Missing/duplicate observations có thể kéo dài hơn.
2. `new_alarm(result, mode)` không nhận persistence/recovery của monitor; `_commit_one` chỉ truyền chúng khi đã có state. Kiểm tra monitor persistence=1 có bị PENDING ở lần đầu và config/mode change có cùng vấn đề không. Phân biệt defect này với lựa chọn thuật toán.
3. Worker có tick toàn cục mặc định 60s và sleep sau xử lý. Xác định `evaluation_interval_seconds` điều khiển scheduler, query step hay cả hai. Đừng giả định đổi một trường YAML là đủ giảm latency.
4. Đã có hard rules độc lập: mất nguồn và uplink `for: 15s`, switch `20s`, camera offline `30s`; global scrape/evaluation `5s`. Đây là file mang chú thích demo timing profile, chưa chứng minh cấu hình runtime/production.
5. Route ITS có `group_wait: 10s`, `group_interval: 30s`. Phân biệt alert tạo group mới và alert vào group đang tồn tại. Smart anomaly/forecast/outlier rules không chồng thêm `for`; `keep_firing_for: 2m` liên quan giữ firing khi clear, không phải trì hoãn kích hoạt.
6. Ba smart monitors enabled đang ở `shadow`; storage forecast disabled. Không suy luận chúng hiện gửi actionable alerts hoặc chặn hard rules.
7. `DrainPatternMiner` hiện chỉ regex masking, normalize và hash template; chưa có cây Drain hoặc học cluster online. Tags NEW_PATTERN/SPIKE do catalog/analyzer tạo để enrich RCA evidence. Xác định đầy đủ có callers nào dùng chúng làm detector đầu vào hay không.
8. Regex mọi integer làm `HTTP status 200` và `HTTP status 500` cùng thành `HTTP status <*>`; `UPS battery 10%` và `90%` cùng template. Cặp HTTP minh họa mất semantics. Với UPS, cùng template có thể hợp lý nếu giá trị được giữ làm parameter; phải kiểm tra downstream có giữ và dùng parameter hay đã mất nó.
9. Catalog khởi tạo spread bằng `max(rate*0.2, 0.1)`, cập nhật baseline rate bằng EWMA. Kiểm tra spread có thực sự được ước lượng/cập nhật không trước khi gọi score là Z thống kê hoặc hiển thị sigma. Kiểm tra count đến từ toàn bộ stream hay evidence bị sampling/truncation; duration có lấy từ cửa sổ thật; overlapping windows, không xuất hiện pattern, cold start và baseline học từ incident có gây bias không.

## 2. Research chính sách latency

So sánh ít nhất ba phương án:

- Giữ đường cảnh báo nhanh cho các điều kiện vi phạm đã khai báo, có evidence rõ: availability/power đối với ITS; health check failure, crash hoặc vi phạm SLO tương ứng đối với cloud. Smart anomaly/forecast dùng lifecycle chống nhiễu.
- Policy theo loại tín hiệu và mức độ chắc chắn: persistence ngắn cho binary failure đã đo rõ; dài hơn cho degradation, outlier và forecast. Không chỉ dựa vào nhãn severity được gán sau detection.
- Đếm theo thời gian thực hoặc cửa sổ N-of-M quan sát mới, có max gap; so sánh với consecutive count hiện tại. CUSUM/EWMA/change-point chỉ là ứng viên cho thay đổi thống kê, phải giải thích vì sao phù hợp hơn baseline đơn giản.

Đề xuất một MVP và một hướng nâng cao. Không áp persistence=1 cho mọi monitor. Không yêu cầu chờ đủ nhiều sensor/probe với hard event đáng tin cậy. Corroboration chỉ dùng khi tín hiệu đầu vào mơ hồ. Missing telemetry phải là UNKNOWN/STALE hoặc telemetry-loss, không suy ra mất nguồn, service crash hay tự coi normal.

Đặt mục tiêu thử nghiệm theo signal class/SLO, chẳng hạn P1 notification p95 <=30s khi cadence đầu vào hỗ trợ cho cả cloud và ITS; không áp một ngân sách giống nhau cho mọi nguồn. Nêu rõ giới hạn cần đo. Phân tách các mốc: fault onset, source observation, collector ingest, scrape nếu có, worker verdict/state commit, Prometheus firing, Alertmanager webhook, incident creation, notification delivery, RCA completion. Không bắt cảnh báo đầu tiên chờ RCA hoàn tất. Giữ observation identity, freshness, hysteresis/recovery, durable state, claim fencing, dedup và quan hệ cause/symptom.

## 3. Research log parsing và scoring

So sánh:

- Regex hiện tại làm baseline.
- Structured-first parsing cho JSON/OTel/logfmt/syslog/device events, giữ event_type, severity, error/status code và parameters. Schema mapping nằm ngoài algorithm core.
- Drain3 với masking có kiểu và phân vùng theo nguồn/service/log schema; đánh giá numeric-token parameterization, similarity threshold, depth, cluster budget, persistence, inference/training và drift.
- Một parser online khác, ví dụ Spell, nếu có lợi ích thực tế. Không cần khảo sát hàng chục thuật toán.

Đánh giá false merge, false split, format lạ, IPv6, firmware/application version mới, multiline/stack traces, log deployment bình thường, URL/path có semantics và mã lỗi chứa số. Không mặc định Drain3 giải quyết mọi false merge. NEW_PATTERN là novelty; chỉ nâng thành error bằng evidence về level/event/metric/impact. Kiểm tra application mới chưa có profile: raw-text fallback, explicit unknown fields và abstention khi thiếu evidence; không hard-code regex cho từng app vào core.

Chú ý chuyển từ miner stateless sang stateful: lifetime/ownership của parser, isolation giữa tenants/services, concurrency, restart, template mutation, cluster eviction và stable pattern identity. Đề xuất versioning và mapping/migration catalog để tránh tất cả template bị báo mới sau nâng cấp. Giữ khả năng truy ngược raw evidence đã redaction. Không thêm broker mặc định; ưu tiên hạ tầng Prometheus/Alertmanager/PostgreSQL hiện có.

Tách parsing khỏi novelty/rate anomaly. So sánh scoring hiện tại với robust rate baseline và mô hình count phù hợp cho log hiếm/overdispersed. Định nghĩa exposure/window, warmup, coverage, duplicate/overlap và contamination gates. Nếu dùng MAD-scaled score, giải thích nó là robust score, không tự diễn giải thành xác suất Gaussian. Nếu dữ liệu chỉ là evidence mẫu, không trình bày count/window như rate toàn stream đã được đo.

## 4. Nguồn và benchmark

Dùng nguồn sơ cấp: paper gốc, source repo, tài liệu chính thức. Ghi rõ implementation/version và ngày truy cập. Không lấy leaderboard/public dataset accuracy làm bảo đảm tổng quát hóa sang cloud/IoT chưa được đo.

Nguồn bắt đầu:

- Drain3: https://github.com/logpai/Drain3
- Drain paper: https://jiemingzhu.github.io/pub/pjhe_icws2017.pdf
- LogPAI parsers: https://github.com/logpai/logparser
- Loghub: https://github.com/logpai/loghub
- Prometheus alert semantics: https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/
- Alertmanager route timing: https://prometheus.io/docs/alerting/latest/configuration/
- OTel Log Data Model: https://opentelemetry.io/docs/specs/otel/logs/data-model/

Đề xuất benchmark replay với tối thiểu hai nhóm ngang nhau: cloud (HTTP service, database/cache/queue hoặc Kubernetes) và IoT/ITS (device/network/power events), đã redaction và có annotation; public datasets bổ sung nếu dữ liệu nội bộ thiếu. Kiểm tra dữ liệu thực sự có trong repo, không giả định đã có mọi nguồn trên. Split theo thời gian, application/service và firmware/version; tune trên validation, giữ test độc lập; chỉ dùng dữ liệu quá khứ để fit tại thời điểm scoring. Có holdout cả service/schema chưa dùng lúc tune. Phân biệt dùng chung implementation với zero-shot detection: cho biết khi nào service mới cần warmup hoặc schema mapping. Ground truth phải định nghĩa cả nhóm template lẫn các semantics cần bảo toàn.

Metrics: grouping/template accuracy hoặc F1 với định nghĩa cụ thể; false merge/split trên mã lỗi; event/incident-level precision-recall, false alerts/entity-day, missed P1, detection/notification latency p50/p95/p99, flapping, duplicate notifications; throughput, CPU, RAM, cold start/restart, pattern-ID stability. Báo cáo riêng từng domain/service và macro aggregate; tránh traffic cloud lớn che chất lượng IoT hoặc ngược lại. Forecast đánh giá lead time, chất lượng ETA và uncertainty/calibration; không lấy phát hiện outage tức thì làm bằng chứng forecast tốt.

Scenarios cloud: HTTP 5xx/error-rate tăng, timeout hoặc database connection exhaustion, workload crash/restart, bình thường sau deployment đổi log, traffic burst bình thường, nguồn log im lặng. Scenarios IoT: power/uplink/switch failure, collector outage, firmware đổi format. Chung: transient failure và recovery, seasonal traffic/degradation, error format mới, missing/stale/out-of-order/duplicate data, restart giữa incident và overlapping log windows. Đề xuất workload và ngưỡng chấp nhận gắn với dataset; không bịa kết quả benchmark.

Acceptance về mở rộng: minh họa onboarding một cloud service và một loại device chưa có bằng cùng contracts/core, chỉ thêm adapter/profile/catalog/policy nếu cần. Liệt kê chính xác config và evidence phải cung cấp; chứng minh không cần sửa detector/lifecycle core bằng design và đề xuất test. Không đánh đồng đổi tên trường với tổng quát hóa, và không claim zero-config trên schema chưa biết.

## 5. Deliverables

Viết báo cáo tiếng Việt tại `docs/research/detect-predict-error-research-report.md`, gồm:

1. Những gì code hiện có làm được, defects đã xác nhận và những gì chưa có runtime evidence; cite file:line.
2. Bảng so sánh phương án với ưu/nhược, dữ liệu cần, độ phức tạp, chi phí vận hành và nguồn.
3. Một thiết kế MVP dùng chung cho cloud/IoT được đề xuất: canonical contracts, adapter/core/policy boundaries, flow, policy matrix, timing budget và rollout/rollback trong shadow mode; ví dụ mapping và onboarding cho cả hai.
4. Benchmark protocol có ground truth, chronological split, metrics và acceptance criteria đề xuất.
5. Danh sách sửa nhỏ ưu tiên và điểm cần đổi kiến trúc, kèm affected contracts/files; kế hoạch implementation sau khi design được duyệt.
6. Những điều chưa biết và bằng chứng cần thu thập. Phân biệt đọc code, isolated probe, offline replay, integration và live E2E; báo cáo khả năng log-only riêng với multimodal, và tổng quát hóa đã kiểm chứng riêng với giả thuyết.

Không dừng ở danh sách thuật toán. Hãy chọn phương án phù hợp repo, chỉ rõ evidence và tradeoff. Kết thúc bằng khuyến nghị thực hiện theo thứ tự cùng các điều kiện để chuyển từ research sang implementation.
