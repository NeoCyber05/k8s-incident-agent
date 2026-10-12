# Kiểm chứng MongoDB Phase 1 và ITS telemetry — 2026-10-08

Ngày kiểm chứng: 2026-10-08 (Asia/Saigon). Repo: `D:\AI\Agent_Tutorial\aiops-its`. Phase 1 đã triển khai và kiểm chứng trên stack thật: ghi lịch sử từ simulator, ba API phân tích, forecast lúc mất điện và recovery. Controller chạy các lệnh; worker chuẩn bị probe và tổng hợp bằng chứng. Unit suite có 11 failure baseline giữ nguyên; không có failure mới.

## Test và so sánh baseline

Các file bằng chứng nằm trong `.superpowers/sdd/2026-10-08-mongodb-p1-foundation-its-telemetry/` (gọi tắt `$ledger` trong các lệnh dưới).

```powershell
$ledger = '.superpowers/sdd/2026-10-08-mongodb-p1-foundation-its-telemetry'
$env:PYTHONPATH = 'src/backend'
$env:REQUIRE_MONGO = '1'
uv run pytest tests/unit -q --junitxml="$ledger/final-unit.xml"
uv run pytest -m mongo -q --junitxml="$ledger/final-mongo.xml"
uv run python "$ledger/e2e-probe.py" compare-unit --output "$ledger/unit-comparison.json"
```

| Run | Tổng testcase | Pass | Fail/error | Skip | Exit |
|---|---:|---:|---:|---:|---:|
| Baseline gốc, ngoài sandbox | 1724 | 1712 | 11 | 1 | 1 |
| Full unit final sau sửa final review | 1840 | 1828 | 11 | 1 | 1 |
| Marker Mongo thật sau final review (`REQUIRE_MONGO=1`) | 60 | 60 | 0 | 0 | 0 |

`unit-comparison.json` đối chiếu theo cặp `classname` + `name`: `new_failures=[]`, `resolved_failures=[]`; helper exit 0. Cả 11 failure có sẵn giữ nguyên identity: 8 ở Telegram action service, 2 ở Telegram command service, 1 ở Prometheus sources; không có error. Không có unit regression mới trong run này; toàn bộ unit suite vẫn chưa xanh. Final unit run gồm cả thay đổi BFF/LLM/web từ công việc song song nên không quy toàn bộ số test tăng cho MongoDB Phase 1. Các thay đổi song song được giữ nguyên, không thuộc phạm vi báo cáo này. Test marker Mongo không skip và bao gồm bootstrap/schema, repository, API, aggregation/window functions cùng kiểm tra query dùng index.

## Stack thật và dữ liệu

Controller build/start profile ITS với MongoDB, PostgreSQL, API và simulator; sau sửa startup grace API, recreate bằng Compose `--wait --wait-timeout 120` trả exit 0 và cả 4 container healthy. Log bootstrap xác nhận `mongo_collection_ready name=its_telemetry`.

```powershell
$env:ITS_MODULE_ENABLED = 'true'
docker compose -f infra/local/compose.yaml --profile its up -d --build mongodb postgres aiops-its-api its-simulator
docker compose -f infra/local/compose.yaml --profile its up -d --wait --wait-timeout 120 mongodb postgres aiops-its-api its-simulator
uv run python "$ledger/e2e-probe.py" observe --output "$ledger/e2e-baseline.json"
uv run python "$ledger/e2e-probe.py" observe --output "$ledger/e2e-fault.json"
```

Probe chỉ đọc Mongo qua `get_mongo_database()` và GET API thực tế tại `localhost:8000`; không in URI, token, header hay request body. Availability và forecast JSON được giữ nguyên trong bằng chứng; trend lưu số point và point cuối. Probe trả exit khác 0 khi lỗi Mongo hoặc endpoint không trả HTTP 200.

| Observation | UTC | Số document | API |
|---|---|---:|---|
| Baseline (`e2e-baseline.json`) | 2026-10-07 23:11:27 | 488 | 3 endpoint HTTP 200 |
| Sau tiếp tục phiên, trạng thái steady | 2026-10-08 04:18:27 | 56669 | 3 endpoint HTTP 200 |
| Fault mới (`e2e-fault.json`) | 2026-10-08 04:20:58 | 57279 | 3 endpoint HTTP 200 |
| Final sau rebuild (`e2e-final.json`) | 2026-10-08 04:29:43 | 59353 | 3 endpoint HTTP 200 |

Số document tăng chứng minh simulator → HTTP ingest → Mongo có ghi lịch sử trong stack này. Baseline có 6 site, availability đều 1.0; CAM-01 có 8 point, point cuối có `bitrate_avg=4060.0375`. Fault probe có 41 point trong cửa sổ 10 phút, `bitrate_avg=4098.733333333333`. Availability tiếp tục trả 6 site trong [0,1].

Options thực tế: time series `timeField=ts`, `metaField=meta`, `granularity=seconds`, `expireAfterSeconds=604800` (7 ngày). Index thực tế: tự sinh `meta_1_ts_1`, ứng dụng `node_ts` (`meta.id:1, ts:-1`) và `kind_site_ts` (`meta.kind:1, meta.site:1, ts:-1`).

## Scenario UPS và recovery

Chọn `ups_drain` tại CB-02: bắt đầu với khoảng 30% pin và 270 giây dự kiến, cho phép thu nhiều mẫu trước khi cạn. Controller gửi POST start scenario từ bên trong simulator, lấy token từ môi trường của container; token và command chứa giá trị bí mật không được ghi vào báo cáo.

Phiên đầu bắt đầu lúc 23:11:56 UTC nhưng thời gian chạy đã hết trong lúc phiên bị gián đoạn. Probe steady lúc 04:18 UTC có `power_supply_ok=true`, slope 0 và `hours_to_empty=null`; kết quả này không dùng làm bằng chứng fault. Controller chạy lại scenario và thu probe mới khi fault còn hiệu lực.

`GET /api/v1/its/telemetry/cabinets/CB-02/battery-forecast?minutes=30&window_seconds=600` trả HTTP 200 trong fault:

```json
{
  "cabinet_id": "CB-02",
  "window_seconds": 600,
  "forecast": {
    "ts": "2026-10-08T04:20:45.832000Z",
    "ups_battery_ratio": 0.2052,
    "power_supply_ok": false,
    "drain_per_hour": -4.871590560833588,
    "hours_to_empty": 0.04212176648213388
  }
}
```

Độ dốc âm và thời gian dương đáp ứng điều kiện acceptance. `POST /recover` trả HTTP 202 lúc 04:21:50 UTC, `{"recovered":true}`. `recovery-receipt.json` xác nhận CB-02 có điện lưới, pin 0.1316, không còn active scenario. Recovery khôi phục điện, giữ mức pin để tiếp tục nạp; không đặt lại pin tức thì thành 1.0.

## Quyết định và giới hạn

- Dùng `ITS_TELEMETRY_INGEST_DOCKER_URL` cho collector trong Compose; giữ URL host riêng để tránh `localhost` trỏ nhầm container.
- Bootstrap host dùng root project (`uv run --project` khi đứng trong `src/backend`), vì backend có môi trường project lồng nhau chưa có dependency PyMongo mới.
- Giữ RTSP latency đã quan sát độc lập khi stream down; các trường stream chưa quan sát vẫn không ghi. Regression mapper RED rồi GREEN, cùng API/repository 45 pass.
- Chỉ tính `hours_to_empty` khi mẫu pin mới nhất xác nhận mất điện lưới và slope âm; giữ slope cửa sổ làm số đo chẩn đoán. Regression Mongo thật cho discharge → recharge có trailing slope âm nhưng projection null: RED rồi GREEN; mapper/analytics/API 48 pass.
- API mất khoảng 34 giây startup; thêm `healthcheck.start_period: 60s` để readiness không bị đánh giá unhealthy trước khi bootstrap/import/migration hoàn tất. Recreate với `--wait` đã được kiểm chứng thật.
- PostgreSQL tiếp tục phục vụ phần ứng dụng hiện tại trong Phase 1; không phải kiểm chứng hoàn tất chuyển toàn bộ platform sang MongoDB.
- Availability là tỷ lệ mẫu nhận được, không phải uptime liên tục; không zero-fill telemetry thiếu. Forecast ngoại suy cửa sổ quan sát, không là bảo đảm thời gian pin vật lý.
- TTL configuration đã xác nhận trên collection; chưa chờ 7 ngày để chứng minh việc xóa bucket. Live acceptance dùng simulator; chưa có bằng chứng ingest từ gateway thiết bị thật.
- Không stage, commit, push hoặc sửa trạng thái Git trong bước báo cáo này.

Chi phí nếu bốn ruling sai lần lượt là: duy trì hoặc sửa một biến môi trường URL; điều chỉnh một lệnh bootstrap; sửa một ngoại lệ mapping và regression; sửa một điều kiện projection và regression. Các ruling không mở rộng phạm vi migration sang PostgreSQL.

Post-recovery probe trước sửa phát hiện pin đã nạp từ 0.1316 lên 0.1469, nhưng slope âm của cửa sổ 600 giây còn giữ mẫu fault làm `hours_to_empty` vẫn dương khi điện lưới đã phục hồi. `e2e-recovered.json` giữ bằng chứng phát hiện lỗi. Sau sửa regression, Docker rebuild/start trả exit 0, cả bốn service healthy. `e2e-final.json` xác nhận CB-02 trên điện lưới, pin 1.0, slope cửa sổ 4.415142406556228/giờ và `hours_to_empty=null`; CAM-01 có 39 point, ba API HTTP 200. Final review đã approved, không còn P1/P2.

Final full-unit XML đã đối chiếu baseline, không có failure mới. Acceptance Task 13 hoàn tất trong phạm vi simulator và MongoDB Phase 1; các giới hạn nêu trên vẫn áp dụng.
