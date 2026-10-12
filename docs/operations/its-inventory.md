# Quản lý thiết bị ITS (inventory)

Topology ITS (nút giao, uplink, tủ, switch, thiết bị) và catalog loại thiết bị
được lưu trong MongoDB (document `its_inventory/current`); chi tiết mô hình dữ liệu,
concurrency và API geo đi kèm xem [ITS inventory và geospatial trên MongoDB](its-inventory-geo-mongodb.md).
`config/its_topology.yaml` chỉ còn là dữ liệu seed: khi chưa có bản ghi nào, hệ thống
dùng file này (revision 0); lần ghi đầu tiên sẽ lưu toàn bộ vào MongoDB.

Mọi process nhận thay đổi trong tối đa ~5 giây (simulator: ~10 giây), với điều kiện
process đó có `MONGODB_URI`/`MONGODB_DATABASE` để kết nối MongoDB (compose đã cấu hình
sẵn hai biến này cho `aiops-its-api` và các worker ITS). Thiếu `MONGODB_URI`, process sẽ
thử kết nối `localhost:27017`, refresh thất bại sau 5s mỗi lần và âm thầm phục vụ lại
topology YAML trong repo.

## Cấu hình

| Biến | Ý nghĩa |
|---|---|
| `ITS_INVENTORY_BACKEND` | `db` (mặc định trong compose) hoặc `yaml` (chỉ đọc file) |
| `ITS_INVENTORY_ADMIN_TOKEN` | Bearer token cho mọi thao tác ghi. Để trống = khóa ghi |

## Thêm thiết bị bằng API

```bash
TOKEN=aiops-its-inventory-admin-local
API=http://localhost:8000/api/v1/its/inventory

# Xem port trống của SW-01
curl -s $API/devices?site=nga-tu-so | jq '.[] | {id, switch_id, port}'

# Thêm camera vào port 8 của SW-01
curl -s -X POST $API/devices/CAM-10 -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"type":"camera","switch_id":"SW-01","port":"8","model":"Axis Q1798",
       "heading":"Láng","geo":{"lat":21.0029,"lon":105.8207},
       "attributes":{"baseline_bitrate_kbps":4096}}'
```

Lỗi thường gặp: `409` port đã có thiết bị / node còn phụ thuộc / node đang có sự cố mở;
`422` dữ liệu sai (loại không tồn tại, uplink khác site, tọa độ ngoài phạm vi...).

## Thêm loại thiết bị

```bash
curl -s -X POST $API/device-types/vms -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{
  "label_vi": "Biển báo điện tử VMS", "icon": "signpost", "poe_watts": 25,
  "allowed_actions": ["reboot_device"],
  "metrics": [
    {"key": "pixel_fault_pct", "label_vi": "Điểm ảnh lỗi", "unit": "%",
     "direction": "above", "warning": 5, "critical": 15,
     "sim": {"normal": [0, 2], "fault": [20, 40]}}
  ]}'
```

- `direction: above` = giá trị cao là xấu; `below` = giá trị thấp là xấu.
- `icon` thuộc: `cctv, scan-line, radio, traffic-cone, signpost, cloud-sun, gauge, cpu`.
- `sim` chỉ dùng cho simulator.
- Loại `camera` là built-in: chỉ sửa được `label_vi`, `icon`.

## Nhập / xuất hàng loạt (YAML)

```bash
curl -s $API/export -o its_inventory.yaml             # xuất
# sửa file, rồi xem trước thay đổi:
curl -s -X POST "$API/import?mode=merge&dry_run=true" -H "Authorization: Bearer $TOKEN" \
  --data-binary @its_inventory.yaml | jq .changes
curl -s -X POST "$API/import?mode=merge" -H "Authorization: Bearer $TOKEN" --data-binary @its_inventory.yaml
```

- `merge`: thêm/cập nhật, không xóa gì.
- `replace`: file là toàn bộ inventory; node không có trong file bị xóa
  (bị chặn nếu node đang có sự cố mở).

## Kết nối thiết bị thật

Collector đọc dữ liệu qua giao diện `DeviceSource` (`src/backend/aiops_its/its/collector/sources.py`).
Một connector thật (MQTT, SNMP, ONVIF/RTSP probe...) cần:

1. Cài `async def poll(self) -> FieldSnapshot | None`.
2. Với mỗi thiết bị, trả `DeviceReading` có `device_id` trùng ID trong inventory,
   `up`, và (từ Plan 2) `metrics={"<key>": value}` với `key` đúng như khai báo trong catalog loại thiết bị.
3. Đăng ký thiết bị trong inventory trước (UI/API), nếu không collector sẽ bỏ qua.

## Metric tùy chỉnh chạy qua hệ thống thế nào

1. Thiết bị (hoặc simulator) gửi `DeviceReading.metrics = {"pixel_fault_pct": 18.0}`.
2. Collector xuất `its_device_metric{device_id, metric}` và ngưỡng `its_device_metric_threshold{level, direction}` lấy từ catalog.
3. Prometheus: `ITSDeviceMetricCritical` / `ITSDeviceMetricWarning` (một cặp rule cho mọi loại; không cần sửa khi thêm loại).
4. Bản đồ, Telegram `/its`, điểm sức khỏe và agent đọc cùng ngưỡng; agent xem lịch sử bằng `query_its_metric_history(metric="custom:pixel_fault_pct")`.

Metric gửi lên mà không có trong catalog sẽ bị bỏ qua.

## Hành động từ xa (reboot / reset PoE)

- Chỉ thực hiện được nếu loại thiết bị cho phép (`allowed_actions`).
- Loại mới dùng `resource_kind = FieldDevice`.
- **Nút giao mới phải được thêm vào allowlist** `config/actions/targets.yaml` (`its-field.namespaces`) trước khi
  agent được đề xuất hành động từ xa ở đó — đây là ranh giới bảo mật có chủ đích; giám sát thì hoạt động ngay.

## Kịch bản demo mới

| Kịch bản | Mô tả |
|---|---|
| `vms_pixel_fault` | VMS-01 (Cầu Giấy) hỏng điểm ảnh |
| `road_fog` | WX-02 (Mai Dịch) tầm nhìn < 80 m |
| `signal_controller_fault` | TSC-02 (Kim Liên) lỗi pha đèn |
| `cabinet_power_maidich` | CB-07 mất lưới; CB-06 cùng nút giao không bị ảnh hưởng |

```bash
curl -X POST localhost:9106/scenarios/vms_pixel_fault/start
curl -X POST localhost:9106/recover
```
