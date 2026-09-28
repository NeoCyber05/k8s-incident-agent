---
id: rb-its-device-offline-01
title: "Xử Lý Camera / Cảm Biến ITS Mất Tín Hiệu (Treo PoE, Chập Chờn)"
service: "its-traffic-network"
symptoms:
  - "ITSCameraOffline"
  - "ITSSensorOffline"
  - "device unreachable"
  - "mất tín hiệu RTSP"
  - "flapping"
tags: ["its", "camera", "sensor", "poe", "offline"]
severity: "high"
required_permissions: ["its:field:read", "actions:execute:its_reset_poe_port", "actions:execute:its_reboot_device"]
verified_date: "2026-09-29"
author: "team-its-ops"
---

# Tóm Tắt Sự Cố
Một camera hoặc cảm biến không phản hồi RTSP/ping. Nguyên nhân thường gặp khi hạ tầng phía trên vẫn khỏe: thiết bị treo, cổng PoE treo, lỏng cáp.

## Chẩn Đoán
1. `locate_its_upstream_failure` với thiết bị. **Bắt buộc** trước khi đề xuất hành động.
   - Lỗi gốc là tủ/switch/uplink → xử lý theo runbook tương ứng, không reset thiết bị.
   - Lỗi gốc là chính thiết bị (`remote_remediation_applicable=true`) → tiếp bước 2.
2. `inspect_its_field_state` cho thiết bị: `poe=0W` gợi ý cổng PoE treo (reset PoE thường khôi phục được); `poe>0W` mà vẫn DOWN gợi ý lỗi phần cứng/firmware (reset PoE ít tác dụng).
3. `query_its_metric_history` metric `availability`:
   - Nhiều transition, `up_ratio` trung bình → chập chờn: nghi cáp/đầu nối, reset không giải quyết triệt để.
   - DOWN liên tục từ một thời điểm → treo.

## Khắc Phục
1. `poe=0W` hoặc chập chờn: đề xuất `its_reset_poe_port` (rủi ro thấp, mất hình khoảng 1 phút).
2. `poe>0W`, hoặc vẫn DOWN sau reset: đề xuất `its_reboot_device` một lần.
3. Nếu vẫn DOWN hoặc chập chờn: `its_create_field_work_order`, `category=device_hardware`, `P1` với camera tại nút giao trọng điểm, `P2` với cảm biến.

## Xác Minh Sau Khắc Phục
- `inspect_its_field_state` thiết bị `online`, bitrate về gần baseline.
- Không còn transition mới trong `query_its_metric_history` 10 phút sau.
