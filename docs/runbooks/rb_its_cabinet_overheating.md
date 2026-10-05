---
id: rb-its-cabinet-overheating-01
title: "Xử Lý Tủ Kỹ Thuật ITS Quá Nhiệt / Dự Báo Quá Nhiệt"
service: "its-traffic-network"
symptoms:
  - "ITSCabinetOverheating"
  - "ITSCabinetOverheatingCritical"
  - "ITSCabinetOverheatPredicted"
  - "quạt ngừng quay"
  - "nhiệt độ cao"
tags: ["its", "cabinet", "thermal", "fan", "predictive"]
severity: "high"
required_permissions: ["its:field:read", "its:work_order:create"]
verified_date: "2026-09-29"
author: "team-its-ops"
---

# Tóm Tắt Sự Cố
Nhiệt độ tủ vượt 55°C (cảnh báo) hoặc 65°C (nguy hiểm), hoặc xu hướng tăng dự báo chạm 65°C trong 10 phút. Nguyên nhân thường gặp: quạt hỏng, lọc gió tắc, nắng chiếu trực tiếp. Quá nhiệt kéo dài làm switch và camera tự tắt.

## Chẩn Đoán
1. `inspect_its_field_state` cho tủ: nhiệt độ, `fan` (0 rpm = quạt ngừng quay), điểm sức khỏe và dự báo `overheat` (ETA).
2. `query_its_metric_history` metric `temperature` (60 phút): tốc độ tăng.
3. `query_its_metric_history` metric `fan`: thời điểm quạt dừng, so với thời điểm nhiệt độ bắt đầu tăng.

## Khắc Phục
- Không có hành động từ xa nào làm mát tủ. Không reboot thiết bị trong tủ.
- Đề xuất `its_create_field_work_order` cho tủ, `category=cooling`:
  - `P1` khi > 65°C hoặc ETA dự báo < 30 phút.
  - `P2` khi 55–65°C hoặc có alert dự báo.
- Ghi vào work order: nhiệt độ hiện tại, tốc độ tăng, trạng thái quạt, ETA.

## Xác Minh Sau Khắc Phục
- Nhiệt độ giảm dưới 45°C, `fan > 0`, không còn dự báo `overheat`.
