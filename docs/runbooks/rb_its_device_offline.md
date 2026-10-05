---
id: rb-its-device-offline-01
title: "Xử Lý Camera / Cảm Biến ITS Mất Tín Hiệu (Treo PoE, Chập Chờn)"
service: "its-traffic-network"
symptoms:
  - "ITSCameraOffline"
  - "ITSSensorOffline"
  - "ITSDeviceOffline"
  - "device unreachable"
  - "mất tín hiệu RTSP"
  - "flapping"
tags: ["its", "camera", "sensor", "poe", "offline", "probe_stage", "real-device"]
severity: "high"
required_permissions: ["its:field:read", "actions:execute:its_reset_poe_port", "actions:execute:its_reboot_device"]
verified_date: "2026-10-04"
author: "team-its-ops"
---

# Tóm Tắt Sự Cố
Một camera hoặc cảm biến không phản hồi RTSP/ping. Nguyên nhân thường gặp khi hạ tầng phía trên vẫn khỏe: thiết bị treo, cổng PoE treo, lỏng cáp.

## Chẩn Đoán
1. `locate_its_upstream_failure` với thiết bị. **Bắt buộc** trước khi đề xuất hành động.
   - Lỗi gốc là tủ/switch/uplink → xử lý theo runbook tương ứng, không reset thiết bị.
   - Lỗi gốc là chính thiết bị (`remote_remediation_applicable=true`) → tiếp bước 2.
2. `inspect_its_field_state` cho thiết bị: `poe=0W` gợi ý cổng PoE treo (reset PoE thường khôi phục được); `poe>0W` mà vẫn DOWN gợi ý lỗi phần cứng/firmware (reset PoE ít tác dụng).
3. Thiết bị thật (site `telemetry_source: real`, ví dụ `lab-vdt`): đọc `host_silent` của `locate_its_upstream_failure` và `probe_stage` trong sự kiện `device_unreachable` (`query_its_device_events`):
   - `probe_stage=tcp_refused` / `rtsp_error` / `no_frames`, hoặc `mqtt_status=online` → host còn sống, chỉ luồng/dịch vụ chết → **treo firmware**: đề xuất `its_reset_poe_port` (relay ngắt nguồn 5s).
   - `probe_stage=tcp_timeout` và MQTT im lặng (`host_silent=true`) trong khi tủ có lưới và switch UP → **mất nguồn cục bộ / rút cáp**: reset/reboot không chữa được → `its_create_field_work_order` `category=device_hardware`.
   - `stream_ok=false` + `rssi` rất yếu (< -80 dBm) → nghi Wi-Fi, ghi vào work order.
4. `query_its_metric_history` metric `availability`:
   - Nhiều transition, `up_ratio` trung bình → chập chờn: nghi cáp/đầu nối, reset không giải quyết triệt để.
   - DOWN liên tục từ một thời điểm → treo.

## Khắc Phục
0. `host_silent=true` (thiết bị thật không trả lời TCP lẫn MQTT): bỏ qua bước 1–2, mở work order ngay.
1. `poe=0W` hoặc chập chờn: đề xuất `its_reset_poe_port` (rủi ro thấp, mất hình khoảng 1 phút).
2. `poe>0W`, hoặc vẫn DOWN sau reset: đề xuất `its_reboot_device` một lần.
3. Nếu vẫn DOWN hoặc chập chờn: `its_create_field_work_order`, `category=device_hardware`, `P1` với camera tại nút giao trọng điểm, `P2` với cảm biến.

## Xác Minh Sau Khắc Phục
- `inspect_its_field_state` thiết bị `online`, bitrate về gần baseline.
- Không còn transition mới trong `query_its_metric_history` 10 phút sau.
