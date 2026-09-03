---
id: rb-k8s-crashloop-db-pool-01
title: "Xử Lý Sự Cố Pod CrashLoopBackOff Do Cạn Kiệt Database Connection Pool"
service: "checkout"
symptoms:
  - "CrashLoopBackOff"
  - "Too many connections"
  - "PoolTimeout"
  - "DBConnectionError"
tags: ["kubernetes", "postgres", "connection-pool", "database"]
severity: "high"
required_permissions: ["k8s:pods:get", "k8s:deployments:restart", "db:pool:read"]
verified_date: "2026-08-15"
author: "team-sre@company.com"
---

# Tóm Tắt Sự Cố
Hướng dẫn chẩn đoán và xử lý khi dịch vụ thanh toán / checkout bị lỗi liên tục do cạn kiệt pool kết nối cơ sở dữ liệu.

## Các Bước Chẩn Đoán Ban Đầu (5 Phút Đầu)
1. Kiểm tra logs gần nhất của service để tìm từ khóa `PoolTimeout` hoặc `remaining connection slots are reserved`:
   `kubectl logs -n prod -l app=checkout --tail=100`
2. Kiểm tra metric số lượng active connections trên cơ sở dữ liệu PostgreSQL/RDS.
3. Xác định xem có rò rỉ connection (leak) hay do lưu lượng truy cập tăng đột biến.

## Các Bước Khắc Phục (Remediation)
1. Tạm thời khởi động lại Pod để giải phóng các pool connection bị treo:
   `kubectl rollout restart deployment/checkout -n prod`
2. Tăng cấu hình `max_overflow` hoặc `pool_size` trong file cấu hình dịch vụ nếu lưu lượng tăng thật sự.
3. Kích hoạt PgBouncer hoặc proxy connection pooling nếu số lượng pod scale out vượt quá khả năng chịu tải của DB.
