# Kế Hoạch Triển Khai: Tích Hợp Module IoT / ITS Vào aiops-its (v2)

> **Trạng thái**: v2.1 — Phase 0–5 đã triển khai trên branch `feat/its-iot-module` (chưa commit, 2026-09-28). Phase 6 chưa làm.
> **Thay đổi so với v1**: xem [Phụ lục A — Changelog review](#phụ-lục-a--changelog-review-v1--v2).
> **Điều chỉnh trong lúc triển khai (v2 → v2.1)**: xem [Phụ lục B](#phụ-lục-b--điều-chỉnh-khi-triển-khai-v2--v21) và [Phụ lục C — Bản đồ file](#phụ-lục-c--bản-đồ-file-đã-triển-khai).

## 1. Mục Đích & Bối Cảnh

### 1.1 Bối cảnh hiện tại
* **Thế mạnh hiện có**: nền tảng AIOps cloud-native hoàn chỉnh: Alert Ingestion (outbox/inbox), Evidence Collection (Prometheus, Loki, Jaeger), GALA+ Multi-modal Localizer, LLM ReAct Graph, Telegram Command Center, Action Control Plane.
* **Vấn đề cốt lõi**: chưa có logic nào về IoT/ITS (camera RTSP, cảm biến MQTT, tủ điều khiển). Demo/benchmark chạy trên `sample-service` và cụm AIOpsLab.
* **Mục tiêu từ [Brainstorm Report VDT 2026](docs/brainstorm-260821-1142-aiops-its-vdt2026-report.md)**: phát hiện camera offline, tủ quá nhiệt, dự báo suy giảm ống kính, giảm alert fatigue, hiển thị blast radius trên bản đồ.

### 1.2 Mục tiêu (Goals)
1. **Non-breaking extension**: toàn bộ module ITS bật/tắt qua feature flag `ITS_MODULE_ENABLED`; luồng `sample-service` / AIOpsLab không đổi hành vi khi flag tắt.
2. **Topology là nguồn sự thật (single source of truth)**: quan hệ `Tuyến → Ngã tư → Tủ → Switch PoE → Thiết bị` khai báo một lần trong `config/its_topology.yaml`, được dùng chung bởi simulator, correlation, blast radius, RCA prompt và bản đồ.
3. **Tách Simulator khỏi Collector**: simulator chỉ là *test double* của thiết bị trường; phần chuyển đổi telemetry → metrics (collector) là thành phần production, sau này thay simulator bằng thiết bị thật mà không sửa phần còn lại.
4. **Áp dụng mẫu từ [Ongrid](repo_reference/ongrid)**: Inhibition (`inhibit.go`) và Causal RCA / Patient 0 (`incident-investigator.md`) — nhưng **thích ứng với kiến trúc incident-correlation sẵn có**, không bê nguyên.
5. **Deterministic trước, LLM sau**: blast radius, nhóm alert, ức chế thông báo được tính bằng thuật toán trên topology; LLM chỉ giải thích và đề xuất hành động dựa trên kết quả đó.

### 1.3 Ngoài phạm vi (Non-goals) của plan này
* Kết nối thiết bị thật (RTSP probe bằng ffprobe, MQTT broker, SNMP cho tủ) — chuẩn bị interface, triển khai ở Phase 6.
* Bản đồ Leaflet trên web — plan này chỉ cung cấp API blast radius + toạ độ; UI là plan riêng.
* Health score decay / MTBF maintenance window đầy đủ — chỉ làm lens degradation dạng predictive rule.

### 1.4 Tiêu chí thành công (đo được)
| Chỉ số | Mục tiêu |
|---|---|
| Scenario A (tủ mất nguồn, 2 camera) | **1 incident, 1 thông báo Telegram, 1 RCA run** (thay vì 3/3/3) |
| Scenario D (1 camera hỏng đơn lẻ) | Incident riêng, **không** bị gộp vào tủ |
| Out-of-order (alert camera đến trước alert tủ) | Vẫn hội tụ về 1 incident trong ≤ 1 chu kỳ `group_interval` |
| Thời gian phát hiện (fault → incident) | ≤ 60s ở profile demo |
| RCA top-1 đúng thiết bị gốc | 100% trên 5 scenario chuẩn (chạy 3 lần liên tiếp) |
| Hồi quy | Toàn bộ test hiện có pass khi `ITS_MODULE_ENABLED=false` và `true` |

---

## 2. Kiến Trúc Tích Hợp Tổng Thể

```mermaid
flowchart TD
    subgraph Topo ["0. Topology (Mới)"]
        TopoYaml["config/its_topology.yaml<br/>site, cabinet, switch, device, lat/lon, power_feed, uplink"]
    end

    subgraph Field ["1. Thiết Bị Trường (Mô Phỏng)"]
        Sim["its-simulator (container)<br/>device state machine + scenario engine<br/>REST control :9106"]
    end

    subgraph Collector ["2. ITS Collector (Mới, production component)"]
        Coll["DeviceSource interface<br/>SimulatorSource (MVP) | MQTT/RTSP/SNMP (Phase 6)"]
        PromExp["/metrics :9105<br/>its_device_up, its_cabinet_*, its_camera_*"]
        Logs["JSON event logs → stdout → Alloy → Loki"]
    end

    subgraph Pipe ["3. Telemetry Pipeline Sẵn Có"]
        Prom["Prometheus<br/>rules: its-infrastructure + recording rules"]
        AM["Alertmanager<br/>route ITS group_by site + same-node inhibit"]
        Loki["Loki"]
    end

    subgraph Core ["4. Backend aiops-its (Mở rộng)"]
        Webhook["alerts/api.py"]
        Svc["alerts/service.py"]
        Corr["chat_sessions/correlation.py<br/>+ rule: topology root key"]
        Inh["its/inhibition.py<br/>gate RCA + notification cho alert con"]
        Blast["its/topology.py<br/>blast radius, subgraph"]
        RCA["rca/ + evidence TOPOLOGY item<br/>ITS domain prompt block"]
        Act["actions/ (human-approved)<br/>reset PoE → simulator REST"]
    end

    TopoYaml --> Sim & Coll & Blast
    Sim --> Coll --> PromExp --> Prom --> AM --> Webhook --> Svc
    Coll --> Logs --> Loki
    Svc --> Corr --> Inh
    Blast --> Inh & RCA
    Svc --> RCA --> Act -. remediate .-> Sim
```

**Phân công ức chế (v2.1 — đã sửa so với v2):**
1. **Alertmanager `inhibit_rules`** — **chỉ** dùng cho khử trùng lặp trên cùng một node (Critical nhiệt độ che Warning nhiệt độ của cùng tủ).
2. **Backend topology-aware correlation** — mọi ức chế cha → con (tủ → switch → camera, uplink → switch → camera). Gộp alert con vào incident cha *nhưng vẫn lưu lại* làm triệu chứng (phục vụ blast radius + RCA), xử lý alert đến sai thứ tự, và chặn RCA run/notification trùng.

Lý do không dùng `inhibit_rules` cho cha → con: backend là receiver duy nhất của Alertmanager, nên alert con bị inhibit sẽ **không bao giờ tới webhook** → mất dữ liệu triệu chứng cho blast radius/RCA. Ngoài ra `inhibit_rules` chỉ so khớp label bằng nhau, không hiểu đồ thị phụ thuộc, và không xử lý được alert con đã gửi trước alert cha.

---

## 3. Quyết Định Cần Xác Nhận

> [!IMPORTANT]
> **D1 — Cách chạy simulator**: v1 đề xuất chạy script trên host trước. **Khuyến nghị v2: container trong `infra/local/compose.yaml` ngay từ đầu** (profile `its`), vì:
> * Alloy chỉ thu log container → log simulator chạy trên host sẽ không vào Loki, evidence collection thiếu log.
> * `host.docker.internal` không mặc định có trên Linux/CI.
> * Dev nhanh vẫn được: `python -m its_simulator` trên host + target phụ `host.docker.internal:9105` (giống pattern các job hiện có trong `prometheus.yml`).

> [!IMPORTANT]
> **D2 — Mở rộng schema RCA**: thêm trường tuỳ chọn `causal_chain` và `blast_radius` vào `RcaAnalysisResult` (`rca/schemas.py`) sẽ chạm tới UI web và Telegram formatter. Phương án khuyến nghị: trường **optional**, blast radius lấy từ tính toán deterministic (không để LLM tự liệt kê thiết bị), LLM chỉ viết `causal_chain`.

> [!NOTE]
> **D3 — Timing profile**: dùng hai profile. `demo`: scrape 5s, `for: 15–30s`, `group_wait: 10s`. `prod-like`: scrape 15–30s, `for: 1–2m`. v1 dùng `for: 5s` + scrape 3s → dễ flapping, false positive khi mất 1 lần scrape.

---

## 4. Mô Hình Dữ Liệu ITS

### 4.1 Topology — `[NEW]` `config/its_topology.yaml`
```yaml
sites:
  nga-tu-so:
    display_name: "Ngã Tư Sở"
    route: "Trường Chinh – Tây Sơn – Nguyễn Trãi"
    geo: {lat: 21.0030, lon: 105.8200}
    cabinets:
      CB-01:
        power_feed: EVN-HN-DD-0412     # nguồn cấp ngoài
        ups: {capacity_min: 20}
        switches:
          SW-01:
            uplink: FIBER-NT-01
            ports:
              1: {device: CAM-01}
              2: {device: CAM-02}
              3: {device: IOT-01}
devices:
  CAM-01: {type: camera, model: "Hikvision DS-2CD", heading: "Trường Chinh", geo: {lat: 21.0032, lon: 105.8198}, installed_at: 2026-03-01}
  CAM-02: {type: camera, model: "Hikvision DS-2CD", heading: "Tây Sơn",     geo: {lat: 21.0028, lon: 105.8203}, installed_at: 2026-03-01}
  IOT-01: {type: sensor, kind: traffic_counter, geo: {lat: 21.0030, lon: 105.8201}}
```
* Loader + validator (pydantic) trong `src/backend/aiops_its/its/topology.py`; fail-fast khi device không thuộc cabinet nào, trùng ID, port trùng.
* Cung cấp: `ancestors(device_id)`, `descendants(node_id)`, `blast_radius(node_id) -> {devices, sites, geo_bbox}`, `subgraph_for(alert) -> text/json` cho RCA.
* Cân nhắc map sang `DependencyGraph` của GALA+ (`agent/gala/topology.py`) để localizer tái sử dụng được — làm ở Phase 5, không chặn MVP.

### 4.2 Metrics contract (collector phát ra)
| Metric | Loại | Labels | Ghi chú |
|---|---|---|---|
| `its_device_up` | gauge 0/1 | `device_id, device_type, cabinet_id, site` | Reachability (ping/RTSP) |
| `its_device_info` | gauge =1 | `device_id, model, firmware, installed_at` | Metadata tĩnh, join bằng `group_left` → tránh nhân cardinality |
| `its_camera_bitrate_kbps` | gauge | `device_id, cabinet_id, site` | |
| `its_camera_fps` | gauge | như trên | |
| `its_camera_frame_drop_ratio` | gauge 0–1 | như trên | |
| `its_cabinet_power_supply_ok` | gauge 0/1 | `cabinet_id, site` | Nguồn lưới (v1: `power_status`) |
| `its_cabinet_ups_battery_ratio` | gauge 0–1 | `cabinet_id, site` | Phân biệt "mất lưới còn UPS" vs "sập hẳn" |
| `its_cabinet_temperature_celsius` | gauge | `cabinet_id, site` | |
| `its_cabinet_fan_rpm` | gauge | `cabinet_id, site` | Evidence cho scenario quá nhiệt |
| `its_switch_port_poe_watts` | gauge | `switch_id, port, cabinet_id, device_id` | Evidence cho lỗi PoE |
| `its_collector_last_poll_timestamp_seconds` | gauge | `source` | Phát hiện collector "chết im lặng" |

Quy ước: đơn vị trong tên metric, label `site` (không dùng `intersection`/`location` lẫn lộn như v1), không đưa lat/lon vào label.

---

## 5. Chi Tiết Thay Đổi Theo Phase

Mỗi phase có **Definition of Done (DoD)** và merge độc lập được.

### Phase 0 — Nền móng (0.5 ngày)
* `[MODIFY]` `platform_kernel/config.py`: `ITS_MODULE_ENABLED: bool = False`, `ITS_TOPOLOGY_PATH`.
* `[NEW]` package `src/backend/aiops_its/its/` (`topology.py`, `inhibition.py`, `__init__.py`) — gom logic miền ITS một chỗ thay vì rải vào `alerts/`.
* `[NEW]` `config/its_topology.yaml` + test validator.
* **DoD**: `pytest tests/unit/its/test_topology.py` pass; flag tắt → không import side-effect.

### Phase 1 — Simulator + Collector
* `[NEW]` `src/backend/aiops_its/its/simulator/` *(v2.1: đặt trong backend package để dùng lại image `Dockerfile.backend`)* (package, không phải 1 script):
  * `devices.py`: state machine mỗi thiết bị (`ONLINE → DEGRADED → OFFLINE`), **dẫn xuất trạng thái theo topology** — tủ mất nguồn và UPS cạn ⇒ switch down ⇒ mọi thiết bị con `up=0` tự động (không hard-code "CAM-01, CAM-02").
  * `scenarios/*.yaml`: kịch bản khai báo có timeline + `seed` → tái lập được, dùng chung cho demo và E2E.
  * REST control `:9106`: `POST /scenarios/{name}/start`, `POST /recover`, `POST /devices/{id}/actions/{reset_poe|reboot}` (đích cho Action Control Plane), `GET /state`.
  * `--time-scale N` để nén thời gian (lens degradation 7 ngày → 5 phút).
  * Nhiễu thực tế: jitter, packet loss ngẫu nhiên → kiểm chứng rule không flapping.
* `[NEW]` `src/backend/aiops_its/its/collector/`: interface `DeviceSource` + `SimulatorSource` (poll `GET /state`), expose `/metrics :9105` bằng `prometheus_client`, log sự kiện JSON ra stdout (`event`, `device_id`, `cabinet_id`, `site`, `state_from`, `state_to`).
  * MVP có thể chạy collector chung process với simulator để giảm số container, nhưng **ranh giới code tách rõ**.
* `[MODIFY]` `infra/local/compose.yaml`: service `its-simulator` (profile `its`), healthcheck.
* `[NEW]` `scripts/its-scenario.ps1` wrapper (`-Scenario power_fail -Target CB-01`) theo style các script `.ps1` sẵn có.
* **DoD**: `curl :9105/metrics` có đủ metric contract; scenario chạy 2 lần với cùng seed cho chuỗi trạng thái giống nhau.

### Phase 2 — Telemetry, Rules, Routing
* `[MODIFY]` `infra/local/prometheus/prometheus.yml`:
```yaml
  - job_name: "its-devices"
    scrape_interval: 5s
    metrics_path: "/metrics"
    static_configs:
      - targets: ["its-simulator:9105", "host.docker.internal:9105"]
```
* `[MODIFY]` `infra/local/prometheus/rules.yml` — sửa các lỗi của v1:
  * Thiếu `service` / `environment` / `application_id` → `normalize_alertmanager_item` sẽ gán `unknown-service`, correlation `target_id` hỏng. **Bắt buộc gắn đủ**.
  * Thiếu `signal_family` → evidence planning rơi về `generic` (query HTTP 5xx, vô nghĩa với camera).
  * Không có meta-alert khi collector chết → mất tín hiệu mà không ai biết.
```yaml
  - name: its-recording
    rules:
      - record: its:camera_bitrate_kbps:avg_1h
        expr: avg_over_time(its_camera_bitrate_kbps[1h])

  - name: its-infrastructure
    rules:
      - alert: ITSCabinetPowerFailure
        expr: its_cabinet_power_supply_ok == 0
        for: 15s
        labels:
          severity: critical
          domain: its
          application_id: its-traffic-network
          service: "{{ $labels.cabinet_id }}"
          environment: development
          scope_type: cabinet
          signal_family: its_power
        annotations:
          summary: "Tủ kỹ thuật {{ $labels.cabinet_id }} ({{ $labels.site }}) mất nguồn lưới"
          runbook_hint: check_cabinet_circuit_breaker

      - alert: ITSCameraOffline
        expr: its_device_up{device_type="camera"} == 0
        for: 30s          # dài hơn rule tủ → alert cha thường đến trước
        labels:
          severity: critical
          domain: its
          application_id: its-traffic-network
          service: "{{ $labels.device_id }}"
          environment: development
          scope_type: camera
          signal_family: its_camera_availability
        annotations:
          summary: "Camera {{ $labels.device_id }} mất tín hiệu RTSP/Ping"
          runbook_hint: check_camera_poe_and_cable

      - alert: ITSCabinetOverheating
        expr: its_cabinet_temperature_celsius > 55
        for: 1m
        labels: {severity: warning, domain: its, application_id: its-traffic-network, service: "{{ $labels.cabinet_id }}", environment: development, scope_type: cabinet, signal_family: its_thermal}
        annotations:
          summary: "Tủ {{ $labels.cabinet_id }} quá nhiệt ({{ $value | printf \"%.1f\" }}°C)"
          runbook_hint: check_cabinet_fan

      - alert: ITSCabinetOverheatingCritical
        expr: its_cabinet_temperature_celsius > 65
        for: 30s
        labels: {severity: critical, domain: its, application_id: its-traffic-network, service: "{{ $labels.cabinet_id }}", environment: development, scope_type: cabinet, signal_family: its_thermal}
        annotations:
          summary: "Tủ {{ $labels.cabinet_id }} nhiệt độ nguy hiểm ({{ $value | printf \"%.1f\" }}°C)"
          runbook_hint: check_cabinet_fan

      - alert: ITSCameraLensDegradationPredicted
        # Dự báo bitrate chạm ngưỡng trong 7 ngày tới, dựa trên xu hướng 6h
        expr: predict_linear(its:camera_bitrate_kbps:avg_1h[6h], 7 * 86400) < 1500
        for: 10m
        labels: {severity: info, domain: its, application_id: its-traffic-network, service: "{{ $labels.device_id }}", environment: development, scope_type: camera, signal_family: its_video_quality, predictive: "true"}
        annotations:
          summary: "Camera {{ $labels.device_id }} dự báo suy giảm chất lượng hình ảnh trong 7 ngày"
          runbook_hint: schedule_lens_cleaning

      - alert: ITSCollectorDown
        expr: up{job="its-devices"} == 0 or (time() - its_collector_last_poll_timestamp_seconds) > 60
        for: 30s
        labels: {severity: critical, domain: its, application_id: its-traffic-network, service: its-collector, environment: development, scope_type: collector, signal_family: its_collector}
        annotations:
          summary: "ITS collector không thu được telemetry — mọi alert ITS có thể bị mù"
          runbook_hint: check_its_collector
```
  * Ghi chú: ở profile demo, window của recording/predict được co lại tương ứng với `--time-scale`.
  * `ITSCameraOffline` bị loại khỏi nhóm `ITSCabinetPowerFailure` chỉ khi **UPS cạn**; khi còn UPS, camera vẫn `up=1` → đây là tín hiệu "cảnh báo sớm" đáng giá, đưa vào Scenario A.
* `[NEW]` `infra/local/prometheus/tests/its_rules_test.yml` + chạy `promtool test rules` (unit test cho rule, CI được).
* `[MODIFY]` `infra/local/alertmanager/alertmanager.yml`:
```yaml
route:
  # ... route mặc định giữ nguyên
  routes:
    - matchers: ['domain="its"']
      group_by: ["site", "application_id"]
      group_wait: 10s
      group_interval: 30s
      repeat_interval: 2m   # re-deliver symptom còn firing để backend promote
      receiver: "aiops-its-webhook"

# v2.1: bỏ rule ITSCabinetPowerFailure -> ITSCameraOffline (xem §2).
inhibit_rules:
  - source_matchers: ['alertname="ITSCabinetOverheatingCritical"']
    target_matchers: ['alertname="ITSCabinetOverheating"']
    equal: ["cabinet_id"]
```
  Kiểm tra bằng `amtool check-config`.
* `[MODIFY]` `config/service_catalog.yaml`: application `its-traffic-network`, sinh danh sách service từ topology (hoặc khai báo `kind: its_device`).
* `[MODIFY]` `config/signal_families.yaml`: thêm `its_power`, `its_camera_availability`, `its_video_quality`, `its_thermal`, `its_collector` với `metric_templates` / `log_templates` tương ứng. **(v1 bỏ sót file này.)**
* `[MODIFY]` `config/metric_queries.yaml` + `rca/service_registry.py`:
  * `_METRIC_QUERY_PARAMS` hiện chỉ cho phép `service, environment, application, host, region` → query ITS chỉ dùng được `{service}` (=device_id/cabinet_id theo label ở trên). Nếu cần query theo cabinet khi alert là camera, thêm param `cabinet_id`, `site` (vẫn qua `_safe_id`) — thay đổi nhỏ, có test.
  * Ví dụ: `its_camera_bitrate: 'its_camera_bitrate_kbps{device_id="{service}"}'`, `its_cabinet_temp: 'its_cabinet_temperature_celsius{cabinet_id="{cabinet_id}"}'`.
* **DoD**: `promtool test rules` + `amtool check-config` pass; target `its-devices` UP; scenario A làm alert FIRING đúng label.

### Phase 3 — Topology-aware Correlation & Inhibition (backend)
Thay cho `ITSAlertInhibitor` của v1. Lý do sửa:
* v1 dùng `inc.status == "FIRING"` và `inc.labels` — **không tồn tại**: incident nằm ở `chat_sessions` với `IncidentStatus = OPEN | RECOVERY_PENDING | CLOSED`, gộp theo `correlation_key`.
* v1 chỉ đúng khi alert tủ đến **trước** alert camera; không xử lý thứ tự ngược.
* Ongrid gốc chỉ **chặn notification**, không chặn tạo incident — v1 hiểu lệch.
* Nguồn gây spam thật nằm ở `alerts/service.py`: **mỗi alert mới đều tạo `RcaRun` + `NotificationAttempt`** (dòng tạo `RcaRun.create(... analysis_version=1)`). Phải chặn ở đây.

**Thiết kế:**
1. `[MODIFY]` `chat_sessions/correlation.py` — thêm luật ưu tiên mới (sau `incident_id` / `benchmark_run_id`, trước groupKey), chỉ khi `domain=its` và flag bật:
   *(v2.1: scope = **site**, key `topology:{application_id}:{site}` — để đứt uplink phủ nhiều tủ vẫn hội tụ 1 incident)* ~~`topology:{site}:{cabinet_id}`~~ → mọi alert thuộc cùng một tủ trong cửa sổ incident đang mở rơi vào **cùng một incident**. Tận dụng nguyên `attach_alert` (đã có khoá `FOR UPDATE`, xử lý race insert). Scenario D (1 camera hỏng) vẫn vào incident của tủ nhưng được đánh giá là root riêng ở bước 2 — xem Q&A bên dưới.
2. `[NEW]` `its/inhibition.py` — `TopologyInhibitionPolicy.evaluate(alert, incident_alerts, topology) -> Decision(role=ROOT|SYMPTOM, root_alert_id, reason)`:
   * Alert là SYMPTOM nếu một ancestor trong topology đang có alert firing thuộc tập "cause" (`ITSCabinetPowerFailure`, `ITSSwitchDown`, `ITSUplinkDown`).
   * Bảng luật khai báo trong `config/its_inhibition.yaml` (source/target/relation: `ancestor_of`) — tương tự `inhibit_rules` nhưng dựa trên đồ thị, không chỉ `equal` label.
3. `[MODIFY]` `alerts/service.py` — khi alert là SYMPTOM: **vẫn lưu alert và attach vào incident**, nhưng **không** tạo `RcaRun` mới và **không** enqueue `NotificationAttempt` INITIAL. Ghi `labels["its_role"]="symptom"`, `labels["inhibited_by"]=<alert_id>` (hoặc cột riêng nếu cần query — kèm migration Alembic).
4. **Xử lý out-of-order**: khi alert ROOT đến sau các SYMPTOM đã có RCA run:
   * Supersede notification pending của các symptom (`notification_repo.supersede_pending_attempts` đã có sẵn).
   * RCA run của symptom đang QUEUED → hủy/đánh dấu `SUPERSEDED`; đang RUNNING → để chạy xong nhưng không gửi thông báo.
   * Tạo RCA run mới cho root với context gồm toàn bộ symptom.
5. **Resolve**: root resolved nhưng symptom còn firing sau grace period → symptom được "thăng cấp" thành ROOT (camera không tự hồi sau khi có điện lại = lỗi thật khác) → tạo RCA + thông báo.
6. Observability: counter `aiops_its_alerts_inhibited_total{rule}`, `aiops_its_symptom_promoted_total`; log có `correlation_key`, `root_alert_id`.

**Q&A thiết kế:** *Có nên gộp mọi alert cùng tủ vào 1 incident?* Không nên vô điều kiện. Phương án an toàn: correlation key theo tủ **chỉ khi** có alert "cause" cấp tủ đang firing; nếu không, giữ key mặc định (fingerprint). Đơn giản hoá bằng cách để `TopologyInhibitionPolicy` quyết định key thay vì policy tĩnh → cần truyền topology + alert đang active vào `CorrelationInput` (thêm field optional `topology_root: str | None`, tính trước ở service).

* **DoD**: unit test cho các ca: cha trước con; con trước cha; chỉ con (Scenario D); cha resolve con còn firing; hai site khác nhau không gộp (v2.1); flag tắt → hành vi cũ byte-for-byte (so snapshot correlation key).

### Phase 4 — RCA cho miền ITS (Patient 0)
* `[MODIFY]` `rca/evidence.py`: thêm evidence kind `TOPOLOGY` (ID dạng `ev-topo-...`) chứa subgraph (ancestors + siblings + trạng thái hiện tại) và danh sách blast radius tính deterministic. Nhờ vậy LLM **trích dẫn được** topology theo đúng rule #2 của `SYSTEM_PROMPT` hiện tại.
* `[MODIFY]` `rca/prompts.py`: **không thay** system prompt chung. Thêm `ITS_DOMAIN_BLOCK` nối vào khi `alert.labels.domain == "its"`:
  * Kiến thức phân cấp `Tuyến → Ngã tư → Tủ → Switch PoE → Camera/Sensor` và quy tắc suy luận: nhiều thiết bị cùng cha lỗi đồng thời ⇒ ưu tiên giả thuyết ở cha; thiết bị đơn lẻ lỗi khi siblings OK ⇒ lỗi cục bộ (camera/cáp/PoE port).
  * Quy trình Patient 0 từ `incident-investigator.md`: xác định sự kiện sớm nhất theo thời gian, kiểm chứng bằng evidence, loại trừ giả thuyết.
  * Tách bạch *fact* (có evidence ID) và *suy luận*.
* `[MODIFY]` `rca/schemas.py` (theo D2): optional `causal_chain: list[CausalLink{from_node, to_node, mechanism, evidence_ids}]`; `blast_radius` điền từ topology, không từ LLM. Cập nhật Telegram formatter + web RCA view hiển thị khi có.
* `[MODIFY]` `rca/action_mapper.py` + `config/actions/`: map `runbook_hint` ITS → action. Hành động tác động thiết bị (`reset_poe`, `reboot_camera`) **bắt buộc human approval** qua Action Control Plane; executor gọi REST simulator ở local.
* **DoD**: golden test (LLM provider mock + 1 lần chạy thật) cho 5 scenario: top-1 root cause đúng, mọi `evidence_ids` tồn tại, `blast_radius` khớp topology.

### Phase 5 — Kiểm thử chấp nhận & Demo
* `[NEW]` `scripts/accept-its.ps1` (theo mẫu `accept-gala-plus.ps1`): up stack profile `its` → chạy lần lượt scenario → assert qua API: số incident, số notification, root alert, RCA top-1 → recover → assert incident đóng.
* `[NEW]` `GET /api/v1/its/blast-radius/{incident_id}` → `{devices[], sites[], geo_bbox}` cho UI bản đồ sau này.
* (Tuỳ chọn) map topology ITS vào `DependencyGraph` GALA+ để localizer chạy trên ITS.

### Phase 6 — Thiết bị/giao thức thật (sau MVP)
* `MqttSource` (mosquitto), `RtspProbeSource` (ffprobe, giới hạn concurrency + timeout), `SnmpSource` cho tủ — cùng `DeviceSource` interface; simulator nâng cấp phát MQTT + RTSP (mediamtx) như brainstorm report.

---

## 6. Kịch Bản Lỗi Chuẩn (Scenario Catalog)

| ID | Kịch bản | Kỳ vọng |
|---|---|---|
| A | **Power cascade**: `CB-01` mất lưới → UPS cạn sau N phút → `CAM-01`, `CAM-02`, `IOT-01` offline | Cảnh báo sớm khi mất lưới (còn UPS); sau đó 1 incident, 1 thông báo, symptoms gắn vào; RCA: Patient 0 = nguồn CB-01 |
| B | **Lens degradation**: bitrate `CAM-01` giảm dần (time-scale) | Predictive alert `info`, không page trực; đề xuất lên lịch vệ sinh |
| C | **Overheat**: quạt `CB-01` hỏng (`fan_rpm=0`) → nhiệt 55→65°C, camera vẫn chạy | Warning rồi Critical (critical inhibit warning); RCA chỉ ra quạt qua evidence `fan_rpm` |
| D | **Negative control**: chỉ `CAM-02` offline, tủ & siblings OK | Incident riêng cho CAM-02; RCA: lỗi cục bộ camera/cáp/PoE — khớp ví dụ trong brainstorm |
| E | **Uplink cut**: `FIBER-NT-01` đứt → mọi thiết bị trong site mất kết nối, tủ vẫn có điện | Root = uplink/switch, không phải từng camera |
| F | **Out-of-order**: ép alert camera đến trước alert tủ (tắt `for` của rule camera ở test) | Hội tụ về 1 incident; notification của symptom bị supersede |
| G | **Flapping**: `CAM-01` mất/có tín hiệu mỗi 10s | Không mở/đóng incident liên tục (dựa `for` + `INCIDENT_CLOSE_GRACE_SECONDS`) |
| H | **Collector down** | `ITSCollectorDown` critical; RCA không kết luận "mọi camera hỏng" |

---

## 7. Kế Hoạch Xác Minh

### 7.1 Automated
```powershell
pytest tests/unit/its -v                         # topology, inhibition policy, simulator state machine
pytest tests/unit/chat_sessions -v               # correlation: không hồi quy khi flag tắt
pytest tests/unit/alerts -v                      # gate RCA/notification cho symptom, out-of-order
pytest tests/unit/rca -v                         # TOPOLOGY evidence, prompt block, schema optional fields
pytest tests/integration/its -v                  # ingest payload Alertmanager thật (fixtures) → DB
docker run --rm -v ${PWD}/infra/local/prometheus:/p prom/prometheus promtool test rules /p/tests/its_rules_test.yml
docker run --rm -v ${PWD}/infra/local/alertmanager:/a prom/alertmanager amtool check-config /a/alertmanager.yml
pytest -q                                        # toàn bộ suite, chạy với ITS_MODULE_ENABLED=false và =true
```
Fixture: payload Alertmanager mẫu cho từng scenario đặt ở `tests/fixtures/its/`.

### 7.2 E2E / Manual
```powershell
$env:ITS_MODULE_ENABLED = "true"
$env:INCIDENT_CLOSE_GRACE_SECONDS = "30"      # chỉ cho demo/acceptance
docker compose -f infra/local/compose.yaml --profile its up -d --build
```
1. `http://localhost:9090/targets` → `its-devices` UP (1 target `its-simulator:9105`; không thêm `host.docker.internal:9105` vì container publish cổng ra host → scrape trùng, alert nhân đôi).
2. `./scripts/its-scenario.ps1 -Scenario power_fail` (xem danh sách: `-List`; trạng thái: `-State`).
3. Quan sát và **đối chiếu với bảng mục 1.4**: `GET /api/v1/its/incidents` → 1 incident, `roots = [ITSCabinetPowerFailure@CB-01]`, `symptom_count ≥ 2`; Telegram 1 thẻ INITIAL + 1 thẻ ENRICHMENT có causal chain và blast radius; không có thẻ riêng cho camera.
4. Negative control: `-Scenario camera_fail` → incident riêng, root `ITSCameraOffline@CAM-02`; thử action `-Device CAM-02 -Action reset_poe_port` → camera hồi phục.
5. `./scripts/its-scenario.ps1 -Recover` → incident chuyển `RECOVERY_PENDING` → `CLOSED`, thông báo RESOLVED.
6. `./scripts/accept-its.ps1` chạy catalog (mặc định 6 scenario), xuất báo cáo JSON ở `trace_output/its-acceptance/`.

---

## 8. Rủi Ro & Giảm Thiểu

| Rủi ro | Giảm thiểu |
|---|---|
| Thay đổi correlation làm hồi quy luồng hiện có | Feature flag + luật mới chỉ áp dụng khi `domain=its`; snapshot test correlation key |
| Race alert cha/con | Hai lớp (AM inhibit + backend supersede), `for` của rule con > rule cha, test scenario F |
| LLM bịa thiết bị trong blast radius | Blast radius deterministic từ topology; LLM chỉ viết causal chain, phải trích evidence ID |
| Topology lệch thực tế | Validator fail-fast; Phase 6 thêm đối soát auto-discovery (LLDP/ARP) |
| Cardinality metrics khi lên hàng nghìn thiết bị | Metadata qua `its_device_info`, không đưa geo/model vào label series động |
| Collector chết → im lặng | `ITSCollectorDown` + `its_collector_last_poll_timestamp_seconds` |
| Hành động tác động thiết bị thật | Human approval bắt buộc, audit qua Action Control Plane, allow-list action |

---

## 9. Thứ Tự Triển Khai & Ước Lượng

| Phase | Nội dung | Ước lượng | Phụ thuộc |
|---|---|---|---|
| 0 | Flag, package `its/`, topology + validator | 0.5 ngày | — |
| 1 | Simulator + collector + compose | 2 ngày | 0 |
| 2 | Rules, AM routing/inhibit, catalog, signal families, promtool | 1.5 ngày | 1 |
| 3 | Correlation + inhibition backend, out-of-order, migration | 2.5 ngày | 0, 2 |
| 4 | RCA evidence TOPOLOGY, prompt block, schema, actions | 2 ngày | 3 |
| 5 | Acceptance script, blast radius API | 1 ngày | 1–4 |
| 6 | Giao thức thật (MQTT/RTSP/SNMP) | tách plan riêng | 5 |

---

## Phụ lục A — Changelog review (v1 → v2)

1. **Sai mô hình dữ liệu**: `inc.status == "FIRING"`, `inc.labels` không tồn tại — incident ở `chat_sessions`, gộp theo `correlation_key`. Thiết kế lại dựa trên `IncidentCorrelationPolicy` + `attach_alert`.
2. **Bỏ sót nguồn spam thật**: mỗi alert mới tạo `RcaRun` + notification trong `alerts/service.py` → gate ở đây.
3. **Không xử lý out-of-order / resolve / promotion** của alert con.
4. **Bỏ qua `inhibit_rules` gốc của Alertmanager** → thêm làm lớp 1.
5. **Rule thiếu `service`/`environment`/`application_id`/`signal_family`** → alert sẽ thành `unknown-service`, evidence rơi về query HTTP generic.
6. **Thiếu `config/signal_families.yaml`** và giới hạn placeholder `_METRIC_QUERY_PARAMS` trong `rca/service_registry.py`.
7. **Timing quá gắt** (`scrape 3s`, `for: 5s`) → flapping; thêm profile demo/prod-like.
8. **Lens degradation không có rule** → thêm recording rule + `predict_linear`.
9. **Không có meta-monitoring** collector → thêm `ITSCollectorDown`.
10. **Topology hard-code trong simulator/inhibitor** → `config/its_topology.yaml` làm nguồn sự thật.
11. **Simulator trộn lẫn collector** → tách `DeviceSource` để thay bằng thiết bị thật.
12. **Chạy simulator trên host** làm mất log trong Loki → container từ đầu.
13. **Prompt thay thế toàn bộ** → thêm domain block có điều kiện + evidence `TOPOLOGY` trích dẫn được; blast radius deterministic.
14. **Thiếu scenario đối chứng** (camera hỏng đơn lẻ, đứt uplink, flapping, collector down) và tiêu chí thành công đo được.
15. **Thiếu feature flag, DoD theo phase, rủi ro, ước lượng, `promtool`/`amtool` test.**
16. Đường dẫn `file:///d:/...` tuyệt đối → đổi sang đường dẫn tương đối trong repo.

---

## Phụ lục B — Điều chỉnh khi triển khai (v2 → v2.1)

| # | v2 dự kiến | v2.1 thực tế | Lý do |
|---|---|---|---|
| 1 | AM `inhibit_rules` tủ → camera làm lớp 1 | Chỉ inhibit cùng node (Overheating Critical ⊃ Warning) | Alert bị AM inhibit không tới webhook → backend mất triệu chứng |
| 2 | Correlation key theo tủ `topology:{site}:{cabinet_id}` | Theo site `topology:{application_id}:{site}` | Đứt uplink phủ nhiều tủ vẫn phải hội tụ 1 incident; vai trò ROOT/SYMPTOM vẫn tính theo node |
| 3 | Cột/migration cho `its_role`, `inhibited_by` | `incident_case.context_snapshot["its"]` (JSON, không migration) | Không đổi schema; roles đổi theo thời gian (demote/promote) nên không gắn vào label alert (label nằm trong `content_hash`) |
| 4 | Hủy RCA run của symptom | Run QUEUED → `FAILED` + `error_code=ITS_SUPERSEDED_BY_ROOT`; notification INITIAL/ENRICHMENT pending → `SUPERSEDED`; run đang chạy xong thì không gửi ENRICHMENT | `RcaState` không có CANCELLED; tránh migration |
| 5 | Mở rộng `_METRIC_QUERY_PARAMS` (`cabinet_id`, `site`) | Không cần | Trạng thái cha/anh em lấy từ evidence `TOPOLOGY` (1 instant query theo site); query riêng node dùng `{service}` = node id |
| 6 | Log evidence qua service catalog | Label `log_type: its_device_json` trên rule + profile Loki mới | `_select_log_bindings` ưu tiên label `log_type`; không phải liệt kê thiết bị trong catalog |
| 7 | `blast_radius` là trường schema RCA | Deterministic: lưu ở incident snapshot, API `/api/v1/its/...`, evidence metadata, Telegram; LLM chỉ viết `causal_chain` (optional, lưu trong JSON `root_causes`) | Không migration; LLM không thể bịa thiết bị |
| 8 | `tools/its_simulator/` | `src/backend/aiops_its/its/simulator/` | Dùng lại `Dockerfile.backend` |
| 9 | Lens rule `on(device_id)` | `on(device_id) group_left()` | promtool phát hiện `on()` one-to-one làm rơi label `site`/`cabinet_id` → correlation hỏng |
| 10 | `up{job="its-devices"} == 0` | `max by (job) (up{...}) == 0` | Job có 2 target (container + host) → 1 target luôn DOWN, alert luôn bắn |
| 11 | — | Promotion: symptom còn firing sau khi cause resolve quá `ITS_SYMPTOM_PROMOTION_GRACE_SECONDS` (60s) → ROOT, tạo RCA + INITIAL | AM route ITS `repeat_interval: 2m` đảm bảo có heartbeat để promote |
| 12 | — | Rule thêm: `ITSSwitchDown`, `ITSUplinkDown`, `ITSSensorOffline`, `ITSCameraFrameDrop` | Cần cho scenario E và đồ thị inhibition đầy đủ |
| 13 | Action RCA tự đề xuất ITS action | Chưa nối: action `its_reset_poe_port` / `its_reboot_device` đã đăng ký + executor + allowlist, đề xuất qua Actions API/chat | `SuggestedAction` của RCA chưa có trường `tool`; để plan sau |

## Phụ lục C — Bản đồ file đã triển khai

**Mới**
- `config/its_topology.yaml`, `config/its_inhibition.yaml`, `config/its_scenarios.yaml`
- `src/backend/aiops_its/its/`: `topology.py`, `inhibition.py`, `incidents.py` (coordinator), `evidence.py` (TOPOLOGY evidence), `readings.py`, `field_client.py`, `api.py`
- `src/backend/aiops_its/its/simulator/`: `engine.py`, `scenarios.py`, `app.py`, `__main__.py`
- `src/backend/aiops_its/its/collector/`: `sources.py` (`DeviceSource`), `exporter.py`, `events.py`
- `src/backend/aiops_its/actions/executors/its.py`
- `infra/local/prometheus/its_rules.yml`, `infra/local/prometheus/tests/its_rules_test.yml`
- `scripts/its-scenario.ps1`, `scripts/accept-its.ps1`
- Tests: `tests/unit/its/*`, `tests/unit/actions/test_its_executor.py`, `tests/integration/test_its_alert_correlation.py`

**Sửa**
- `platform_kernel/config.py` (flag + 4 setting ITS)
- `chat_sessions/correlation.py` (luật `topology_scope`)
- `alerts/service.py` (correlate + reconcile + gate RCA/notification + promotion)
- `rca/service.py` (validate citation trong `causal_chain`, chặn ENRICHMENT cho symptom), `rca/schemas.py` (`CausalLink`), `rca/evidence.py` (hook TOPOLOGY), `rca/prompts.py` (`ITS_DOMAIN_BLOCK`)
- `notifications/telegram.py` (causal chain + blast radius cho alert ITS)
- `actions/registry.py`, `apps/action_runner.py`, `config/actions/targets*.yaml`
- `apps/api.py` (router ITS)
- `config/signal_families.yaml`, `config/metric_queries.yaml`, `config/log_profiles.yaml`
- `infra/local/compose.yaml`, `infra/local/prometheus/prometheus.yml`, `infra/local/alertmanager/alertmanager.yml`
- `tests/unit/actions/test_registry.py`, `tests/unit/chat_sessions/test_correlation.py`

**API mới** (chỉ khi `ITS_MODULE_ENABLED=true`, 404 nếu tắt): `GET /api/v1/its/topology`, `GET /api/v1/its/incidents?status=`, `GET /api/v1/its/incidents/{id}/blast-radius`.

## Phụ lục D — Live Map (Bản đồ ITS, 2026-09-28)

**Frontend** `src/web/src/features/livemap/` (route `/map`, lazy-loaded; menu "Bản đồ ITS"):
- Nền bản đồ: Esri World Dark Gray (không cần API key; CARTO hiện đòi key, OSM bị chặn ở mạng dev). Đổi được qua `VITE_ITS_TILE_URL`, `VITE_ITS_TILE_LABELS_URL`, `VITE_ITS_TILE_ATTRIBUTION`, `VITE_ITS_TILE_MAX_NATIVE_ZOOM` (ví dụ tile server nội bộ khi demo offline).
- Hai mức hiển thị: zoom < 16 → một marker cho mỗi nút giao (tình trạng xấu nhất, số thiết bị hoạt động/tổng); zoom ≥ 16 → từng tủ/camera/cảm biến (hình dạng theo loại, màu theo trạng thái, icon lucide, không emoji), đường nối tủ → thiết bị.
- Vùng ảnh hưởng: vòng tròn nét đứt bao mọi node trong `blast_radius` của sự cố (tính từ topology), nhãn ở mép trên; node gốc có vòng xung nhịp.
- Popup thiết bị: trạng thái + lý do, bitrate (% so với chuẩn), FPS, rớt khung hình, PoE / nguồn lưới, UPS, nhiệt độ, quạt; nếu thuộc sự cố: vai trò (nguyên nhân gốc / bị ảnh hưởng), tóm tắt AI, chuỗi nhân quả, link sự cố.
- Panel phải: lớp hiển thị, danh sách nút giao, sự cố ITS đang mở (nguyên nhân gốc, phạm vi, tóm tắt AI, "Định vị"), mạng truyền dẫn (uplink/switch).
- Deep link: `/map?site=nga-tu-so`, `/map?node=CB-01` (mở sẵn popup), `/map?incident=<id>`.
- Làm mới: trạng thái 5s, sự cố 10s + SSE `incident.updated`.

**Backend bổ sung**: `GET /api/v1/its/state` (health từng node, dùng chung logic với evidence RCA qua `its/live.py`); `/api/v1/its/incidents?status=ACTIVE` kèm `root_alerts[].analysis` (tóm tắt RCA mới nhất); tiêu đề incident ITS tự đặt theo nguyên nhân gốc thay vì alert đến đầu tiên.

**Kiểm chứng**: vitest 29 file / 211 test (mới: model, page, popup, Leaflet render thật trong jsdom); `pnpm build` OK; ảnh chụp thật (simulator + Prometheus + API cô lập, Chrome headless) ở `tmp/its-livemap-screenshots/`.

**Triển khai lên stack local (2026-09-28)**: `ITS_MODULE_ENABLED=true` ghi vào `infra/local/.env`; đã recreate api, rca-worker, notification-worker, action-runner, prometheus, web và chạy `its-simulator` (profile `its`); restart alertmanager. Sửa 2 lỗi chỉ lộ ra trên stack thật: (1) scrape trùng qua `host.docker.internal:9105` → bỏ target; (2) `ITSCameraLensDegradationPredicted` pending giả cho camera khỏe khi series mới có ít mẫu → thêm điều kiện đủ lịch sử (≥120 mẫu/15m) và trung bình 5m < 90% chuẩn (promtool có test chống false positive).

## Phụ lục E — Agent ITS trong ReAct graph, ChatOps Telegram, bản đồ (2026-09-29)

- **Incident graph** (`agent/incident/graph.py`): alert ITS (`domain`/`subsystem: its` hoặc tên `ITS*`) có nút topology → vòng ReAct gọi `locate_its_upstream_failure` trước tiên (Patient-0, `its_upstream` trong state), sau đó `search_runbooks` theo loại nút gốc. Alert không có nút (ví dụ `ITSCollectorDown`) đi thẳng tới runbook. Chỉ có hiệu lực khi `RCA_USE_LANGGRAPH=true`.
- **Chat graph** (`agent/chat/graph.py`): bộ lọc ITS (mã nút `CAM-/IOT-/CB-/SW-/FIBER-`, camera, cảm biến, tủ, switch, ngã tư, nhiệt độ, mất điện, bitrate, PoE, UPS, cáp quang…) buộc bước kiểm tra đầu tiên dùng tool ITS thay vì Kubernetes. Khi `locate_its_upstream_failure` kết luận lỗi nằm ở chính thiết bị, graph tự tạo đề xuất `its_reset_poe_port` (chờ phê duyệt).
- **Tool**: `locate_its_upstream_failure` trả thêm `root_kind`, `healthy_upstream`, `recommended_action` (switch + cổng PoE, hoặc phiếu công việc).
- **Telegram**: thông báo ITS có dòng `Why:` giải thích vì sao các thiết bị phía sau bị rớt; thẻ hành động ITS có nút `✅ Approve Reset PoE / Reboot / Work Order` (vẫn giữ bước xác nhận thứ 2).
- **Bản đồ**: `GET /api/v1/its/nodes/{id}/assessment` chạy chính tool của agent; popup nút degraded/offline có mục "Agent đánh giá" (Patient-0, phía trên còn tốt, vùng ảnh hưởng, đề xuất). Vùng ảnh hưởng khi mất điện tủ, sự cố switch hoặc đứt cáp quang: vòng đỏ nét liền.
- Demo: [docs/operations/its-telegram-demo.md](docs/operations/its-telegram-demo.md).
