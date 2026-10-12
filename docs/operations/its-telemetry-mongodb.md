# ITS telemetry history trên MongoDB

Thiết kế: [MongoDB Phase 1](../superpowers/specs/2026-10-08-mongodb-operational-data-platform-design.md). Phase 1 đã triển khai và kiểm chứng trên stack simulator ngày 2026-10-08; xem [báo cáo kiểm chứng và giới hạn](its-telemetry-mongodb-verification-2026-10-08.md).

## Luồng dữ liệu và cấu hình

Simulator / field gateway → `POST /api/v1/its/telemetry/snapshots` → time series `its_telemetry` → API phân tích. Prometheus tiếp tục cung cấp dữ liệu real-time cho alert rule; Mongo giữ lịch sử lấy mẫu, mặc định 15 giây/mẫu và TTL 7 ngày.

| Biến | Công dụng |
|---|---|
| `MONGODB_URI`, `MONGODB_DATABASE` | Kết nối DB của API/bootstrap; mặc định database `aiops_its` |
| `ITS_TELEMETRY_TTL_SECONDS` | TTL, mặc định `604800`, tối thiểu `3600` |
| `ITS_TELEMETRY_INTERVAL_SECONDS` | Khoảng lấy mẫu của collector, mặc định `15` |
| `ITS_TELEMETRY_INGEST_TOKEN` | Bearer token dùng chung giữa collector và API |
| `ITS_TELEMETRY_INGEST_URL` | Collector chạy trên host: `http://localhost:8000` |
| `ITS_TELEMETRY_INGEST_DOCKER_URL` | Compose ánh xạ sang URL của collector trong container, mặc định `http://aiops-its-api:8000` |
| `ITS_MODULE_ENABLED` | Gate toàn bộ router telemetry; tắt thì trả `404` |

Edge chỉ cần URL/token ingest, không cần credential Mongo. Sink chỉ giữ tối đa một lần gửi nền đang chạy, timeout mặc định 3 giây; bỏ mẫu khi gửi lỗi hoặc còn lần gửi trước, không chặn vòng poll và không có hàng đợi retry bền vững. Thiếu URL hoặc token thì sink không được bật. Xem [sink](../../src/backend/aiops_its/its/collector/telemetry_sink.py) và [Compose](../../infra/local/compose.yaml).

## Document và ý nghĩa số liệu

Ví dụ một document thiết bị (extended JSON):

```json
{"ts":{"$date":"2026-10-08T00:00:00Z"},"meta":{"kind":"device","id":"CAM-01","site":"nga-tu-so","cabinet_id":"CB-01","device_type":"camera"},"up":true,"bitrate_kbps":4000,"frame_drop_ratio":0.01,"metrics":{"catalog_key":1.0}}
```

`meta.kind` gồm `device`, `cabinet`, `switch`, `uplink`; mỗi node trong snapshot tạo một document. Thiết bị down vẫn có `up=false`, cabinet không tới được vẫn có `reachable=false`; các số đo không quan sát được bị bỏ khỏi document, không ghi số 0 giả. Latency phản hồi RTSP được giữ khi quan sát độc lập thành công, kể cả lúc stream down. Xem [mapping](../../src/backend/aiops_its/its/telemetry/documents.py).

Collection có `timeField=ts`, `metaField=meta`, granularity `seconds`; index `node_ts (meta.id ASC, ts DESC)` và `kind_site_ts (meta.kind ASC, meta.site ASC, ts DESC)`. TTL xoá bucket bất đồng bộ sau khi đủ điều kiện hết hạn, không bảo đảm mỗi mẫu biến mất đúng giây TTL. Xem [schema](../../src/backend/aiops_its/its/telemetry/schema.py).

## API

POST nhận body `{"snapshot": <FieldSnapshot.to_dict()>}` và header `Authorization: Bearer <token>`; thành công trả `202` với `inserted`. Token thiếu/sai trả `401`; snapshot sai kiểu, field dư, NaN/Inf hoặc timestamp không hợp lệ trả `422`. GET dùng gate ITS, không yêu cầu ingest token. Xem [router](../../src/backend/aiops_its/its/telemetry/api.py).

| Endpoint | Kết quả |
|---|---|
| `GET /api/v1/its/telemetry/devices/CAM-01/trend?minutes=60&window_seconds=300` | `points`: bitrate/frame-drop trung bình trượt và `up_ratio` qua `$setWindowFields` |
| `GET /api/v1/its/telemetry/sites/availability?hours=24` | `sites`: tỷ lệ mẫu up theo site, số mẫu/thiết bị và tỷ lệ của thiết bị tệ nhất qua `$group` hai tầng |
| `GET /api/v1/its/telemetry/cabinets/CB-01/battery-forecast?minutes=120&window_seconds=1800` | `forecast`: pin mới nhất, `$derivative` theo giờ và `hours_to_empty`; không có mẫu pin trong khoảng thì `404` |

Availability là tỷ lệ trên mẫu đã nhận, không phải uptime liên tục; mất mẫu không tự trở thành downtime. Forecast ngoại suy tốc độ trong cửa sổ hiện tại, không chứng minh nguyên nhân hay bảo đảm thời gian pin thực tế. `hours_to_empty=null` khi không đủ độ dốc, pin không giảm hoặc mẫu mới nhất không xác nhận mất điện lưới; khi điện lưới phục hồi, độ dốc trong cửa sổ vẫn được giữ dù dự báo thời gian cạn pin trở thành null. Khoảng truy vấn là `start <= ts < end`; xem [pipelines](../../src/backend/aiops_its/its/telemetry/analytics.py).

## Vận hành từ repo root (PowerShell)

Chuẩn bị `.env` theo [`.env.example`](../../.env.example), dùng credential phù hợp với Mongo đang chạy. Root project chứa dependency PyMongo; tránh chạy `uv run` trực tiếp trong `src/backend` vì có project/env lồng nhau.

```powershell
docker compose -f infra/local/compose.yaml up -d --wait mongodb
$env:PYTHONPATH = 'src/backend'
uv run python -m aiops_its.mongo_collections
```

`make mongo-up` tương đương khi có Make. API Compose tự bootstrap schema trước Alembic và Uvicorn. Đổi TTL trong `.env`, chạy lại CLI trên; bootstrap dùng `collMod` để cập nhật TTL mà không drop collection. Khi cấu hình container đổi, recreate service API để nhận env mới. Xem [bootstrap](../../src/backend/aiops_its/mongo_collections.py).

Kiểm tra số document bằng helper đọc cấu hình hiện tại, không đưa password vào command:

```powershell
$env:PYTHONPATH = 'src/backend'
@'
import asyncio
from aiops_its.platform_kernel.mongo import get_mongo_database, close_mongo_client
async def main():
    try:
        print(await get_mongo_database()['its_telemetry'].count_documents({}))
    finally:
        await close_mongo_client()
asyncio.run(main())
'@ | uv run python -
```

Chạy test Mongo bắt buộc (Mongo phải đang reachable; cấu hình `MONGODB_TEST_URI` theo môi trường):

```powershell
$env:REQUIRE_MONGO = '1'
uv run pytest -m mongo -q
```

`make test-mongo` tương đương trên shell hỗ trợ Make. `REQUIRE_MONGO=1` buộc test fail thay vì skip khi không kết nối được Mongo. Test này xác minh phạm vi suite Mongo; acceptance simulator/gateway → ingest → lịch sử → ba API vẫn cần kiểm chứng E2E riêng.
