---
id: rb-its-collector-down-01
title: "Xử Lý ITS Collector Ngừng Thu Telemetry"
service: "its-traffic-network"
symptoms:
  - "ITSCollectorDown"
  - "collector stall"
  - "telemetry ngừng cập nhật"
  - "FieldStateUnavailable"
  - "ITSCabinetTelemetryLost"
  - "cabinet_telemetry_lost"
tags: ["its", "collector", "telemetry", "monitoring"]
severity: "critical"
required_permissions: ["its:field:read"]
verified_date: "2026-09-29"
author: "team-its-ops"
---

# Tóm Tắt Sự Cố
Collector không còn thu telemetry từ thiết bị hiện trường. Mọi alert thiết bị ITS có thể "mù": thiết bị hỏng sẽ không báo, số liệu live hiển thị là số cũ.

## Chẩn Đoán
1. `inspect_its_field_state`: lỗi `FieldStateUnavailable` hoặc số liệu không thay đổi → xác nhận mất telemetry.
2. `query_its_device_events` (bất kỳ tủ nào): không có sự kiện mới trong khoảng thời gian collector ngừng.
3. Kiểm tra container/pod `its-collector` (logs, restart count) và kết nối tới nguồn thiết bị.
4. Label `job` cho biết collector nào: `its-devices` = simulator, `its-field-lab` = field gateway thiết bị thật (MQTT + RTSP). Gateway chết không ảnh hưởng site mô phỏng và ngược lại.
5. `ITSCabinetTelemetryLost` (một tủ): chỉ bộ giám sát tủ (ESP32) im lặng — MQTT LWT `offline` hoặc telemetry cũ > 10s. Series nguồn/nhiệt của tủ bị **ẩn** trong lúc này, nên **không** kết luận mất điện lưới. Nếu camera trong tủ vẫn `UP` → lỗi ở bộ giám sát/Wi-Fi của nó; nếu tất cả thiết bị trong tủ cùng `DOWN` → có thể tủ mất nguồn hoàn toàn (UPS cạn), cần người tới hiện trường.

## Khắc Phục
- Đây là sự cố của hệ thống giám sát, không phải của thiết bị hiện trường: **không** đề xuất reset/reboot thiết bị hay work order hiện trường dựa trên dữ liệu trong khoảng thời gian collector ngừng.
- Khởi động lại collector theo quy trình vận hành nền tảng (`docker compose restart its-field-gateway` với tủ lab; kiểm tra `mosquitto` cùng lúc).
- `ITSCabinetTelemetryLost` kéo dài: `its_create_field_work_order` `category=other`, `P3` để kiểm tra bộ giám sát tủ.
- Trong lúc chờ, báo cho người vận hành rằng trạng thái thiết bị hiện chưa xác định.

## Xác Minh Sau Khắc Phục
- `its_collector_last_poll_timestamp_seconds` cập nhật lại, `inspect_its_field_state` trả số liệu mới.
- Rà lại alert thiết bị bị bỏ sót trong khoảng thời gian mù.
