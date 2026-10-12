# Kiểm chứng MongoDB Phase 2: ITS inventory và geospatial (2026-10-08)

Ngày kiểm chứng: 2026-10-08 (Asia/Saigon). Repo: `D:\AI\Agent_Tutorial\aiops-its`, chạy bằng Git Bash. Phase 2 đã được kiểm chứng trên stack thật. Inventory nằm trong một document có version ở `its_inventory`. Projection `its_assets` có index `2dsphere` và được bootstrap lúc khởi động. Khi ghi qua API, revision tăng và projection được ghi trong cùng transaction. Các truy vấn nearby và corridor trả đúng kết quả. Simulator theo kịp thay đổi inventory, còn popup live map hiển thị mục "Thiết bị lân cận". Unit suite giữ nguyên 11 failure baseline và không có failure mới.

Các file bằng chứng nằm trong `tmp/p2/`, thư mục này bị git ignore. Gồm `baseline-unit.xml`, `final-unit.xml`, `compare_junit.py`, `compose-up.log` và ảnh chụp trong `shots/`.

## Test và so sánh baseline

```bash
REQUIRE_MONGO=1 uv run pytest tests/unit -q -o addopts="--import-mode=importlib" --junitxml=tmp/p2/final-unit.xml
uv run python tmp/p2/compare_junit.py          # so theo cặp (classname, name)
REQUIRE_MONGO=1 uv run pytest -m mongo -q -o addopts="--import-mode=importlib"   # = make test-mongo
pnpm --dir src/web test --run
pnpm --dir src/web typecheck
```

| Run | Tổng testcase | Pass | Fail/error | Skip |
|---|---:|---:|---:|---:|
| Baseline trước Phase 2 (`baseline-unit.xml`) | 1850 | 1838 | 11 | 1 |
| Full unit final (`final-unit.xml`) | 1922 | 1910 | 11 | 1 |
| Marker Mongo thật (`REQUIRE_MONGO=1 -m mongo`) | 115 | 115 | 0 | 0 |
| Web (Vitest), 46 file | 322 | 322 | 0 | 0 |

Kết quả so sánh: `NEW failures: []`, `RESOLVED: []`. Danh tính 11 failure không đổi: 8 ở `tests/unit/telegram_chat/test_action_service.py`, 2 ở `test_command_service.py`, 1 ở `tests/unit/telemetry/test_prometheus_sources.py`. Test bị skip vẫn là test cũ `tests.unit.benchmarks.test_bench_offline::test_full_suite_completes`. Số testcase tăng thêm 72, gồm test Phase 2 và thay đổi song song trong working tree.

`pnpm typecheck` thoát với mã 2 vì 4 lỗi có sẵn trong `src/features/cloudtopology/*`. Các lỗi này thuộc công việc khác, không phải Phase 2: `api.test.ts(4,17)` TS2322, cùng ba import không dùng ở `CloudTopologyPage.tsx`, `ServiceNode.tsx` và `ServiceTopologyMap.tsx` (TS6133). Không có lỗi type nào trong `src/features/livemap/*`.

## Stack thật: build, bootstrap, tính idempotent

```bash
ITS_MODULE_ENABLED=true docker compose -f infra/local/compose.yaml --profile its up -d --build --wait --wait-timeout 180 \
  mongodb postgres aiops-its-api its-simulator
```

- Lần chạy đầu thoát với mã 1. Docker build không resolve được `ghcr.io/astral-sh/uv:0.8.15` (`failed to do request: Head ... EOF`), là lỗi mạng tạm thời. Ngay sau đó `curl https://ghcr.io/v2/` trả HTTP 405, nghĩa là registry truy cập được. Chạy lại cùng lệnh thì thoát với mã 0, cả 4 container `healthy`, và trong container `ITS_MODULE_ENABLED=true`, `ITS_INVENTORY_BACKEND=db`.
- Trạng thái Mongo trước bootstrap: `its_inventory` không có document nào, `its_assets` có 67 document từ lần chạy trước. Index gồm `_id_`, `location_kind` (`{location: "2dsphere", kind: 1}`) và `kind_site` (`{kind: 1, site_id: 1}`).

| Bước | Log `its_inventory_bootstrap` | Revision của snapshot API |
|---|---|---:|
| Khởi động sau build (09:47:22 UTC) | `outcome=seed-projected` | 0 |
| `docker restart aiops-its-api`, sau 40 giây (09:48:23 UTC) | `outcome=seed-projected` (giống lần đầu) | 0 |
| Khởi động lại khi Mongo đã có inventory sửa qua API (09:59:48 UTC) | `outcome=projected-mongo` | 1 (khớp `its_inventory.revision` = 1) |

Sau bootstrap có 67 document trong `its_assets`, trong đó 40 là `kind=device`. Hai lần chạy đầu cho thấy bootstrap idempotent khi Mongo chưa có inventory. Lần thứ ba cho thấy bootstrap đi nhánh `projected-mongo` khi Mongo đã có inventory: nó dựng lại projection từ inventory trên Mongo, không ghi đè bằng seed YAML.

## Ghi qua API và thấy trên geo

Trước khi ghi, `SW-01` chỉ dùng các cổng `1`, `2` và `3` (CAM-01, CAM-02, IOT-01), nên cổng 9 còn trống. Kết quả nearby của CAM-01 lúc đó chỉ có CAM-02 (120.2 m) và IOT-01 (140.9 m).

```bash
curl -s -X POST http://localhost:8000/api/v1/its/inventory/devices/CAM-E2E \
  -H "Authorization: Bearer <inventory admin token>" -H "Content-Type: application/json" \
  -d '{"type":"camera","switch_id":"SW-01","port":"9","geo":{"lat":21.0027,"lon":105.8207}}'
```

HTTP 201. Revision tăng từ 0 lên 1:

```json
{"revision":1,"item":{"id":"CAM-E2E","site_id":"nga-tu-so","switch_id":"SW-01","port":"9","type":"camera","geo":{"lat":21.0027,"lon":105.8207},"attributes":{}}}
```

Trên Mongo, `its_inventory` có `{_id: "current", revision: 1}`. `its_assets` có 68 document, cả 68 đều có `revision: 1`, nghĩa là projection được ghi lại trong cùng transaction. Document mới:

```json
{"_id":"CAM-E2E","kind":"device","site_id":"nga-tu-so","parents":["SW-01"],"display_name":null,"device_type":"camera","revision":1,"location":{"type":"Point","coordinates":[105.8207,21.0027]}}
```

`GET /api/v1/its/geo/nodes/CAM-01/nearby?radius_m=300&kind=device` trả kết quả xếp theo khoảng cách:

```json
{"node_id":"CAM-01","radius_m":300.0,"assets":[
  {"kind":"device","site_id":"nga-tu-so","display_name":null,"device_type":"camera","id":"CAM-E2E","lon":105.8207,"lat":21.0027,"distance_m":20.7},
  {"kind":"device","site_id":"nga-tu-so","display_name":null,"device_type":"camera","id":"CAM-02","lon":105.82066,"lat":21.00368,"distance_m":120.2},
  {"kind":"device","site_id":"nga-tu-so","display_name":null,"device_type":"sensor","id":"IOT-01","lon":105.81958,"lat":21.00226,"distance_m":140.9}]}
```

`GET /api/v1/its/geo/corridors/truong-chinh-giai-phong/assets?buffer_m=150&kind=device` trả:

```
['nga-tu-so', 'nga-tu-vong', 'kim-lien'] 15
['ANPR-03', 'CAM-01', 'CAM-02', 'CAM-03', 'CAM-04', 'CAM-07', 'CAM-08', 'CAM-E2E', 'IOT-01', 'IOT-02', 'IOT-04', 'IOT-05', 'RAD-02', 'TSC-02', 'VMS-02']
```

Simulator theo kịp inventory. Khoảng 12 giây sau POST, endpoint `http://localhost:9105/metrics` (exporter của simulator) đã có series của CAM-E2E:

```
its_device_info{device_id="CAM-E2E",device_type="camera",heading="",installed_at="",model=""} 1.0
its_device_up{cabinet_id="CB-01",device_id="CAM-E2E",device_type="camera",site="nga-tu-so",switch_id="SW-01"} 1.0
its_switch_port_poe_watts{cabinet_id="CB-01",device_id="CAM-E2E",port="9",site="nga-tu-so",switch_id="SW-01"} 9.43
```

## UI: popup "Thiết bị lân cận"

Bật scenario `camera_fail` bằng `POST http://localhost:9106/scenarios/camera_fail/start`. Kết quả: `its_device_up{...CAM-02...} 0.0` và `/api/v1/its/state` báo CAM-02 `health: "offline"`.

Container `aiops-its-web` đang chạy bản build cũ hơn mã Phase 2, nên tôi chạy Vite dev server ở cổng 5174, proxy `/api` tới `localhost:8000`. Trình duyệt Chromium headless được điều khiển bằng Playwright 1.57, cài tạm qua `uvx --with playwright` và không thêm vào dependency của project. Kịch bản: mở `/map?node=CAM-02`, đóng popup, bấm marker CAM-02 (`aria-label="CAM-02 · Mất kết nối"`, `data-health="offline"`), rồi đợi `[data-testid="nearby-CAM-02"]` xuất hiện.

Nội dung popup đọc được (trích):

```
CAMERA GIÁM SÁT · NGÃ TƯ SỞ
CAM-02
Mất kết nối
Mất tín hiệu RTSP/ping
...
THIẾT BỊ LÂN CẬN (≤ 300 M)
CAM-E2E  109 m  Hoạt động
CAM-01   120 m  Hoạt động
IOT-01   194 m  Hoạt động
```

Ảnh chụp: `tmp/p2/shots/02-popup-CAM-02.png` (toàn trang) và `tmp/p2/shots/03-popup-CAM-02-nearby.png` (mục lân cận). Popup gọi đúng API mà `src/web/src/features/livemap/api.ts` định nghĩa, `GET /api/v1/its/geo/nodes/CAM-02/nearby?radius_m=300&kind=device&limit=5`. API trả CAM-E2E (109.2 m), CAM-01 (120.2 m) và IOT-01 (193.9 m), khớp với UI. Cuối cùng `POST /recover` trả `{"recovered":true}`. CAM-02 trở về `its_device_up 1.0`, không còn scenario hay fault nào đang chạy.

## Dọn dẹp

```bash
curl -s -X DELETE http://localhost:8000/api/v1/its/inventory/devices/CAM-E2E -H "Authorization: Bearer <inventory admin token>"
```

HTTP 200, `{"revision":2,"deleted":"CAM-E2E"}`. Kiểm tra sau khi xóa:

- Nearby của CAM-01 chỉ còn CAM-02 (120.2 m) và IOT-01 (140.9 m).
- Snapshot có `revision 2` và không còn CAM-E2E trong `devices`.
- Trên Mongo, `its_inventory.revision = 2`, `its_assets` có 67 document, cả 67 đều có `revision: 2`, và không còn document `_id: "CAM-E2E"`.
- Sau 12 giây, simulator không còn series nào chứa `CAM-E2E` (đếm được 0).

## Sự cố trong lúc kiểm chứng và giới hạn còn lại

- **Stack bị dừng từ bên ngoài.** Lúc khoảng 09:54:50 UTC, toàn bộ compose project (khoảng 22 container) nhận lệnh `kill`/`stop` có thứ tự. Lệnh này không do phiên kiểm chứng phát ra, và cluster kind vẫn chạy. Vì CAM-E2E đã nằm trong Mongo, tôi chỉ `docker start` lại mongodb, postgres, aiops-its-api, its-simulator và prometheus (prometheus cần để có trạng thái offline trên UI). Sau đó tôi hoàn tất bước UI và dọn dẹp, rồi `docker stop` đúng 5 container đó để trả stack về trạng thái đã dừng như trước. Lần khởi động lại này cũng là bằng chứng cho `outcome=projected-mongo`.
- **Incident còn mở.** Scenario `camera_fail` đã mở incident `Ngã Tư Sở · CAM-02 · ITSCameraOffline` (opened 09:51:54 UTC, `OPEN`) trong PostgreSQL. Thiết bị đã được recover, nhưng incident chỉ đóng khi Alertmanager và các worker gửi tín hiệu resolved. Các service này đang dừng cùng stack. Tôi không sửa tay PostgreSQL.
- Khi build lần đầu có lỗi mạng tạm thời tới `ghcr.io`. Lỗi này không liên quan đến mã nguồn.
- `pnpm typecheck` còn 4 lỗi có sẵn ở `src/features/cloudtopology/*`, ngoài phạm vi Phase 2.
- Unit suite vẫn còn 11 failure baseline, chưa xanh hoàn toàn.
- Guard "node đang có sự cố" vẫn đọc incident ở PostgreSQL cho tới Phase 4. Inventory PostgreSQL cũ không được import, theo quyết định của người dùng: dữ liệu đó là mock demo.
- Bước UI được làm bằng Chromium headless trên Vite dev server, không qua container `aiops-its-web`. Image web cần được rebuild trước khi demo từ container.
- Không stage, commit hay push. Không sửa trạng thái Git.
