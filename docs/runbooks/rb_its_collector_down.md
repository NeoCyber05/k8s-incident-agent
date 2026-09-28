---
id: rb-its-collector-down-01
title: "Xử Lý ITS Collector Ngừng Thu Telemetry"
service: "its-traffic-network"
symptoms:
  - "ITSCollectorDown"
  - "collector stall"
  - "telemetry ngừng cập nhật"
  - "FieldStateUnavailable"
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

## Khắc Phục
- Đây là sự cố của hệ thống giám sát, không phải của thiết bị hiện trường: **không** đề xuất reset/reboot thiết bị hay work order hiện trường dựa trên dữ liệu trong khoảng thời gian collector ngừng.
- Khởi động lại collector theo quy trình vận hành nền tảng.
- Trong lúc chờ, báo cho người vận hành rằng trạng thái thiết bị hiện chưa xác định.

## Xác Minh Sau Khắc Phục
- `its_collector_last_poll_timestamp_seconds` cập nhật lại, `inspect_its_field_state` trả số liệu mới.
- Rà lại alert thiết bị bị bỏ sót trong khoảng thời gian mù.
