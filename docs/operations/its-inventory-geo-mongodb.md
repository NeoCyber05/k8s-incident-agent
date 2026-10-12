# ITS inventory và geospatial trên MongoDB

Thiết kế: [MongoDB Phase 2](../superpowers/specs/2026-10-08-mongodb-operational-data-platform-design.md), implementation plan `docs/superpowers/plans/2026-10-08-mongodb-p2-inventory-geospatial.md`.

## Mô hình

| Collection | Nội dung | Ghi |
|---|---|---|
| `its_inventory` | 1 document `_id: "current"`: `revision`, `document` (cùng shape `config/its_topology.yaml`), `updated_at` | `replace_one`/`insert_one` có điều kiện `revision` (optimistic concurrency), retry tối đa `MAX_APPLY_ATTEMPTS = 10` lần với backoff lũy thừa có jitter |
| `its_assets` | 1 document/node: `kind`, `site_id`, `parents`, `device_type`, `location` (GeoJSON Point `[lon, lat]`), `revision` | Ghi lại trong **cùng transaction** với `its_inventory` |

Index `its_assets`: `location_kind` (`location: 2dsphere, kind: 1`), `kind_site` (`kind: 1, site_id: 1`). Uplink không có toạ độ nên không có `location`; index 2dsphere bỏ qua chúng. Validator `its_assets` ràng buộc `kind` theo đúng enum `NodeKind` của topology và `location.coordinates` phải có đúng 2 số. Xem [schema](../../src/backend/aiops_its/its/assets/schema.py), [documents](../../src/backend/aiops_its/its/assets/documents.py).

## Ghi inventory

Mọi write đi qua `InventoryService.apply`: đọc document + revision hiện tại, chạy hàm thay đổi thuần, validate bằng `parse_topology`, rồi ghi document mới với điều kiện `revision` cũ trong một transaction cùng việc ghi lại `its_assets`. Thua race (revision đã đổi) thì đọc lại và thử lại, tối đa 10 lần; hết lượt thử thì trả lỗi `InventoryConcurrencyError` → HTTP `409`. Giá trị BSON không biểu diễn được (ví dụ ICCID 20 chữ số viết không có dấu ngoặc trong YAML nên bị parse thành số nguyên vượt `int64`) bị chặn với HTTP `422` (`TopologyConfigurationError`) **trước khi ghi**, không phải chờ Mongo báo lỗi. Xem [service](../../src/backend/aiops_its/its/inventory/service.py).

Guard "node đang có sự cố mở" (chặn xoá/import đè lên node đó) vẫn đọc PostgreSQL (`list_topology_incidents`) cho tới khi incident chuyển sang MongoDB ở Phase 4; guard chỉ đọc, rollback transaction Postgres ngay sau khi đọc xong thay vì giữ idle trong lúc Mongo apply/retry. Xem [api.py](../../src/backend/aiops_its/its/inventory/api.py).

## Khởi động

Command API: `mongo_collections` → `alembic upgrade head` → `python -m aiops_its.its.inventory.bootstrap` → uvicorn. Outcome trong log `its_inventory_bootstrap outcome=`:
- `yaml-projected`: `ITS_INVENTORY_BACKEND=yaml` — chỉ đọc `config/its_topology.yaml`; sửa YAML cần restart để `its_assets` cập nhật.
- `seed-projected`: backend `db` (mặc định trong compose) nhưng chưa ai sửa inventory qua API — projection dựng từ YAML seed, revision 0.
- `projected-mongo`: backend `db`, inventory đã có ít nhất một lần ghi qua MongoDB.

Dữ liệu inventory PostgreSQL cũ (bảng `its_inventory`, mock demo) **không được import** vào MongoDB — không đọc, không ghi; bảng này bị drop ở Phase 9. Xem [bootstrap](../../src/backend/aiops_its/its/inventory/bootstrap.py).

## API geo

| Endpoint | Truy vấn |
|---|---|
| `GET /api/v1/its/geo/nearby?lat=21.0026&lon=105.8209&radius_m=300&kind=device` | `$geoNear` |
| `GET /api/v1/its/geo/nodes/CAM-01/nearby?radius_m=300&device_type=camera` | `$geoNear`, loại trừ chính node |
| `GET /api/v1/its/geo/corridors/truong-chinh-giai-phong/assets?buffer_m=150&kind=device` | `$geoWithin`: `$or` polygon từng đoạn + `$centerSphere` từng site |

Xem [router](../../src/backend/aiops_its/its/assets/api.py), [repository](../../src/backend/aiops_its/its/assets/repository.py).

## Live map

Popup node trên bản đồ: với node không phải `cabinet` và có health `degraded`/`critical`/`offline`, mục "Thiết bị lân cận (≤ 300 m)" gọi `nodes/{id}/nearby` để liệt kê thiết bị có thể thay thế/khắc phục tạm, kèm khoảng cách (m) và trạng thái sức khoẻ của từng thiết bị lân cận. Xem [NodePopup](../../src/web/src/features/livemap/NodePopup.tsx), [api.ts](../../src/web/src/features/livemap/api.ts).

## Kiểm tra nhanh

```bash
docker exec aiops-its-mongodb mongosh --quiet -u aiops_its -p aiops_its_secret --authenticationDatabase admin aiops_its --eval '
db.its_assets.aggregate([{ $geoNear: { near: { type: "Point", coordinates: [105.82088, 21.00262] },
  key: "location", distanceField: "d", maxDistance: 300, spherical: true, query: { kind: "device" } } },
  { $project: { d: { $round: ["$d", 1] } } }])'
```

## Giới hạn

- Giá trị số trong `document` phải nằm trong phạm vi `int64` (BSON không có số nguyên lớn hơn 8 byte); giá trị kiểu ICCID/serial dài cần viết dưới dạng chuỗi trong YAML, không để YAML tự suy ra số nguyên. Đã kiểm chứng: key bắt đầu bằng `$` và key có dấu chấm trong các object con (ví dụ `attributes`) lưu và đọc lại bình thường trên Mongo 8 — không có giới hạn như vậy.
- Corridor dùng phép chiếu equirectangular cục bộ; sai số không đáng kể với tuyến vài km trong đô thị.
