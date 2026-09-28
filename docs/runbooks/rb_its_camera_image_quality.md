---
id: rb-its-camera-image-quality-01
title: "Xử Lý Camera ITS Rớt Khung Hình / Suy Giảm Chất Lượng Hình Ảnh (Bẩn Ống Kính)"
service: "its-traffic-network"
symptoms:
  - "ITSCameraFrameDrop"
  - "ITSCameraLensDegradationPredicted"
  - "bitrate giảm"
  - "rớt khung hình"
  - "lens"
tags: ["its", "camera", "video", "lens", "predictive"]
severity: "medium"
required_permissions: ["its:field:read", "actions:execute:its_reboot_device", "its:work_order:create"]
verified_date: "2026-09-29"
author: "team-its-ops"
---

# Tóm Tắt Sự Cố
Camera vẫn online nhưng hình kém: tỉ lệ rớt khung hình > 10%, hoặc bitrate giảm dần về dưới 60% baseline (ống kính bẩn/mờ, hơi nước, lệch nét).

## Chẩn Đoán
1. `inspect_its_field_state` cho camera: bitrate so với baseline, `frame_drop`, dự báo `lens_degradation`.
2. `query_its_metric_history`:
   - `bitrate` (60–360 phút): giảm **đều** theo thời gian → bẩn ống kính; giảm **đột ngột** → lỗi encoder/mạng.
   - `frame_drop`: tăng đột ngột cùng lúc với camera khác trên cùng switch → nghi băng thông switch/uplink (`inspect_its_topology` để xem các camera cùng switch).

## Khắc Phục
- Rớt khung hình đột ngột, chỉ một camera → đề xuất `its_reboot_device`.
- Bitrate giảm đều hoặc có alert dự báo → `its_create_field_work_order`, `category=optics`, `P3` (bảo trì lau ống kính theo lịch), nâng `P2` nếu đã dưới 60% baseline.
- Reset PoE không cải thiện chất lượng hình, không đề xuất.

## Xác Minh Sau Khắc Phục
- Bitrate ≥ 90% baseline, `frame_drop` < 1%.
