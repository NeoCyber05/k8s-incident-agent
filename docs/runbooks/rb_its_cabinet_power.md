---
id: rb-its-cabinet-power-01
title: "Xử Lý Tủ Kỹ Thuật ITS Mất Nguồn Lưới / Cạn UPS"
service: "its-traffic-network"
symptoms:
  - "ITSCabinetPowerFailure"
  - "mains lost"
  - "UPS exhausted"
  - "mất nguồn lưới"
tags: ["its", "cabinet", "power", "ups"]
severity: "critical"
required_permissions: ["its:field:read", "its:work_order:create"]
verified_date: "2026-09-29"
author: "team-its-ops"
---

# Tóm Tắt Sự Cố
Tủ kỹ thuật mất điện lưới và chuyển sang UPS. Khi UPS cạn thì switch PoE trong tủ tắt, kéo theo mọi camera/cảm biến phía sau offline. Các alert `ITSSwitchDown`, `ITSCameraOffline`, `ITSSensorOffline` của thiết bị sau tủ là **triệu chứng** (bị inhibition gắn vào incident), không phải nguyên nhân.

## Chẩn Đoán
1. `locate_its_upstream_failure` với tủ (ví dụ `CB-01`) hoặc một camera sau tủ: xác nhận lỗi gốc là tủ, lấy blast radius.
2. `inspect_its_field_state` cho site: `mains=LOST`, mức UPS còn lại.
3. `query_its_metric_history` metric `ups_battery` của tủ: tốc độ tụt pin để ước lượng thời gian còn lại trước khi thiết bị tắt.
4. `query_its_device_events` của tủ: thứ tự `mains_lost` → `ups_battery_low` → `device_down`.

## Khắc Phục
- Không có hành động từ xa nào khôi phục được nguồn điện. **Không** đề xuất `its_reset_poe_port`/`its_reboot_device` cho thiết bị sau tủ: tool sẽ từ chối vì lỗi nằm ở upstream.
- Đề xuất `its_create_field_work_order` cho tủ, `category=power`:
  - `P1` khi UPS đã cạn hoặc thiết bị đã offline.
  - `P2` khi còn chạy UPS; ghi rõ % pin và thời gian ước tính.
- Nội dung work order: mã tủ, mã lộ điện (`power_feed` trong topology), kiểm tra aptomat/CB tổng, liên hệ điện lực nếu mất điện khu vực.

## Xác Minh Sau Khắc Phục
- `mains=OK`, thiết bị sau tủ `online` trong `inspect_its_field_state`.
- Incident chuyển `RECOVERY_PENDING` rồi `CLOSED`.
