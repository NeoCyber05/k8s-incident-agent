# Demo ChatOps ITS trên Telegram

Kịch bản demo cho module ITS: agent truy vết topology để tìm Patient-0, Telegram chỉ báo một sự cố cho mỗi nguyên nhân gốc, và bản đồ `/map` hiển thị cùng kết luận đó.

## Chuẩn bị

`infra/local/.env`:

```env
ITS_MODULE_ENABLED=true
RCA_USE_LANGGRAPH=true   # bắt buộc: RCA đi qua ReAct graph (agent/incident/graph.py)
```

Nếu `RCA_USE_LANGGRAPH=false` thì RCA chạy đường legacy: vẫn có bằng chứng TOPOLOGY, nhưng không có bước ReAct `locate_its_upstream_failure` và cũng không có runbook được chọn theo Patient-0.

Khởi động stack cùng simulator (profile `its`), API, rca-worker, notification-worker, action-runner, telegram-chat-worker và web. Chat Telegram phải ở **system scope** (chưa chọn target Kubernetes), vì chỉ system scope mới có tool ITS.

```powershell
./scripts/its-scenario.ps1 -Recover   # đưa thiết bị về trạng thái khỏe
./scripts/its-scenario.ps1 -State
```

## Scenario A — Tủ CB-01 mất điện (`power_fail`)

```powershell
./scripts/its-scenario.ps1 -Scenario power_fail
```

Luồng xử lý:
1. Prometheus bắn `ITSCabinetPowerFailure` (CB-01), `ITSSwitchDown` (SW-01) và `ITSCameraOffline` (CAM-01, CAM-02), `ITSSensorOffline` (IOT-01).
2. Bộ correlation gom tất cả vào **1 incident**, lấy CB-01 làm root; các alert còn lại là symptom nên không gửi thông báo riêng và không chạy RCA riêng.
3. Trong ReAct graph, alert ITS kích hoạt `locate_its_upstream_failure(node_id=…)` trước mọi bước khác. Kết quả: Patient-0 = CB-01. Sau đó agent tìm runbook theo loại nút gốc (`ITSCabinetPowerFailure …`).

Telegram nhận **một** tin nhắn cho CB-01, có đoạn:

```
Causal chain:
  CB-01 → SW-01: …
Blast radius (CB-01): 3 device(s) [CAM-01, CAM-02, IOT-01] · site nga-tu-so
Why: SW-01 lost power with cabinet CB-01, so PoE to CAM-01, CAM-02, IOT-01 dropped. They are symptoms of CB-01, not separate faults.
```

Trên `/map?node=CB-01`: vòng tròn **đỏ nét liền** bao CB-01 và 3 thiết bị. Click CAM-01 để xem mục "Agent đánh giá": `Patient-0: CB-01 · mains lost… — CAM-01 chỉ là triệu chứng`, kèm đề xuất phiếu sửa chữa (power). Trên Telegram: `/menu` → **📡 Tình trạng ITS** → bấm CB-01 hoặc CAM-01.

## Scenario B — Camera CAM-02 treo PoE (`camera_fail`)

```powershell
./scripts/its-scenario.ps1 -Recover
./scripts/its-scenario.ps1 -Scenario camera_fail
```

Trên điện thoại, hỏi bot: **"Tại sao CAM-02 chết?"**

1. Câu hỏi khớp bộ lọc ITS (mã thiết bị, camera, tủ, switch, ngã tư, nhiệt độ, mất điện, bitrate…), nên bước kiểm tra đầu tiên chỉ được dùng tool ITS, không query Kubernetes. Câu hỏi "tại sao" có tên nút nên agent gọi `locate_its_upstream_failure(CAM-02)`.
2. Tool trả về: SW-01, CB-01, FIBER-NTS-01 vẫn khỏe; lỗi nằm ở chính CAM-02, đề xuất reset PoE cổng 2 của SW-01.
3. Graph tự tạo đề xuất `its_reset_poe_port(CAM-02)`. Đây chỉ là yêu cầu phê duyệt, chưa có gì chạy. Bot trả lời kiểu: *"SW-01, CB-01, FIBER-NTS-01 vẫn hoạt động tốt; nghi CAM-02 bị treo PoE. Tạo đề xuất reset cổng 2 của switch SW-01 để bạn phê duyệt."*
4. Thẻ hành động hiện ra với các nút **[✅ Approve Reset PoE]** và **[Từ chối]**. Bấm Approve, xác nhận ở bước 2, action-runner reset cổng PoE trên simulator và kiểm chứng rằng CAM-02 đã online lại.

Với Scenario A, nếu hỏi "Tại sao CAM-01 chết?" thì bot **không** đề xuất reset PoE vì lỗi nằm ở tủ phía trên. Tool đề xuất sẽ từ chối và gợi ý tạo phiếu công việc cho CB-01.

## Kịch bản khác (`config/its_scenarios.yaml`)

| Scenario | Điều cần xem |
|---|---|
| `uplink_cut` | Patient-0 = FIBER-NTS-01; vòng đỏ nét liền; bot giải thích thiết bị vẫn có điện nhưng mất đường truyền |
| `overheat` | Dự báo quá nhiệt trong popup CB-01; đề xuất phiếu công việc `cooling` |
| `lens_degrade` | Hỏi "bitrate CAM-01 giảm?" → `inspect_its_field_state` / `query_its_metric_history` |
| `out_of_order` | Alert camera đến trước alert tủ nhưng vẫn gom về 1 incident trên CB-01 |
| `flapping` | Hỏi "CAM-01 chập chờn bao lâu?" → `query_its_metric_history` |
| `collector_down` | `ITSCollectorDown` không có nút topology nên graph bỏ qua bước truy vết và đi thẳng tới runbook |
| `vms_pixel_fault` | VMS-01 (Cầu Giấy) hỏng điểm ảnh; `ITSDeviceMetricCritical` nổ ngay, không qua ngưỡng warning trước |
| `road_fog` | WX-02 (Mai Dịch) tầm nhìn tụt dưới 80 m; alert `ITSDeviceMetricCritical` trực tiếp trên trạm khí tượng |
| `signal_controller_fault` | TSC-02 (Kim Liên) lỗi pha đèn tín hiệu; `phase_faults` vượt ngưỡng critical |
| `cabinet_power_maidich` | CB-07 (Mai Dịch) mất lưới; CB-06 cùng nút giao vẫn hoạt động bình thường, chứng minh blast radius đúng theo tủ |
