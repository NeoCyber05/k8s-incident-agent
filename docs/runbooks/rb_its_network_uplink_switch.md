---
id: rb-its-network-01
title: "Xử Lý Mất Kết Nối Uplink Cáp Quang Hoặc Switch PoE ITS"
service: "its-traffic-network"
symptoms:
  - "ITSUplinkDown"
  - "ITSSwitchDown"
  - "uplink down"
  - "switch unreachable"
  - "đứt cáp quang"
tags: ["its", "network", "uplink", "fiber", "switch"]
severity: "critical"
required_permissions: ["its:field:read", "its:work_order:create"]
verified_date: "2026-09-29"
author: "team-its-ops"
---

# Tóm Tắt Sự Cố
Uplink (cáp quang về trung tâm) hoặc switch PoE trong tủ không phản hồi. Mọi thiết bị phía sau đều mất tín hiệu nhưng có thể vẫn đang chạy tại hiện trường.

## Chẩn Đoán
1. `locate_its_upstream_failure` với một thiết bị bị ảnh hưởng: xác định lỗi gốc là uplink hay switch.
2. `inspect_its_field_state` cho site:
   - Uplink `DOWN`, tủ còn điện → đứt cáp/thiết bị nhà mạng.
   - Switch `DOWN`, uplink `UP`, tủ còn điện → switch hỏng hoặc treo.
   - Tủ mất điện → theo runbook `rb-its-cabinet-power-01`.
3. `query_its_metric_history` metric `availability` của uplink/switch: phát hiện chập chờn (nhiều transition).

## Khắc Phục
- Không đề xuất reset/reboot thiết bị phía sau: không có tác dụng.
- Uplink: `its_create_field_work_order` cho uplink, `category=network`, `P1`. Ghi nhà cung cấp (`provider`) để báo hỏng.
- Switch: `its_create_field_work_order` cho switch, `category=network`, `P1`. Kỹ thuật viên kiểm tra nguồn switch, cổng uplink, khởi động lại switch tại tủ.

## Xác Minh Sau Khắc Phục
- Uplink/switch `UP`, thiết bị phía sau `online`.
