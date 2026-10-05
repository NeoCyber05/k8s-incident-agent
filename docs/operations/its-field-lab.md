# Tủ ITS lab thật (`lab-vdt`) — vận hành field gateway

Triển khai phần mềm của `plan_its_iot_production_integration.md`. Site mô phỏng chạy như cũ;
site `lab-vdt` (`telemetry_source: real`) do **its-field-gateway** thu thập, simulator bỏ qua.

```
ESP32 / ESP32-CAM ──MQTT──> mosquitto ──> its-field-gateway ──:9107──> Prometheus (job its-field-lab)
Camera RTSP <──ffprobe── its-field-gateway :9108 <── action runner (site real → gateway)
```

## Bật lần đầu

1. Mật khẩu broker (không commit): lệnh ở đầu `infra/local/mosquitto/mosquitto.conf` → `infra/local/mosquitto/passwd`.
2. `cp .env.field.example .env.field`, điền `LAB_CAM01_RTSP`, `MQTT_USERNAME=gateway`, `MQTT_PASSWORD`.
   Đặt `ITS_FIELD_GATEWAY_TOKEN` trong `infra/local/.env` (gateway và action runner cùng đọc).
3. Chạy: `docker compose -f infra/local/compose.yaml --profile its --profile field up -d --build`
   (image backend giờ có `ffmpeg` cho `ffprobe`).
4. Nạp site vào inventory (dry-run trước):
   ```bash
   curl -X POST -H "Authorization: Bearer $ITS_INVENTORY_ADMIN_TOKEN" --data-binary @config/inventory/lab-vdt.yaml \
     "http://localhost:8000/api/v1/its/inventory/import?mode=merge&dry_run=true"
   ```
   Bỏ `dry_run=true` để áp dụng. Simulator và gateway nhận revision mới trong ~10s, không cần restart.
   Có thể sửa trên Web: Infrastructure → nút giao (*Nguồn telemetry: Thiết bị thật*), switch (*Probe host/port*);
   Devices → `attributes`: `rtsp_host`, `rtsp_port`, `rtsp_path`, `rtsp_credential_env`, `power_relay`, `mqtt_node`.
5. Bật scrape: `cp infra/local/prometheus/targets/its-field-lab.example.yml infra/local/prometheus/targets/its-field-lab.yml`.
   Khi file này vắng, job `its-field-lab` không có target → máy không có phần cứng không bị `ITSCollectorDown` giả.
6. `config/actions/targets.yaml` đã có `lab-vdt` trong `its-field.namespaces` — thiếu thì agent không được đề xuất reset/reboot ở site này.

Gateway chạy trên host (khi Docker Desktop không thấy LAN camera):
`uv run python -m aiops_its.its.gateway --mqtt-host localhost --inventory-url http://localhost:8000`
rồi đổi target thành `host.docker.internal:9107`. Trên Windows gateway tự dùng selector event loop (aiomqtt yêu cầu).

## Tín hiệu mới

| Series / sự kiện | Ý nghĩa |
|---|---|
| `its_cabinet_telemetry_up{cabinet_id}` | 0 = bộ giám sát tủ im (LWT `offline` hoặc telemetry > 10s). Khi 0, series nguồn/nhiệt/quạt/UPS của tủ **bị ẩn** → alert `ITSCabinetTelemetryLost` (warning), không phải `ITSCabinetPowerFailure`. |
| `its_device_host_reachable{device_id}` | Chỉ thiết bị thật. 1 = host còn trả lời (TCP refused, lỗi RTSP, MQTT online) dù luồng chết → treo firmware, reset PoE có ích. 0 = im hoàn toàn → mất nguồn/cáp, `locate_its_upstream_failure` đề xuất work order (`host_silent=true`). |
| sự kiện `device_unreachable` | Thêm `probe_stage` (`tcp_timeout`/`tcp_refused`/`rtsp_error`/`no_frames`/`mqtt_stale`), `mqtt_status`, `stream_ok`, `rssi` — log profile `its_device_json` giữ chúng trong `attributes`. |
| sự kiện `cabinet_telemetry_lost/restored` | Bộ giám sát tủ mất/có lại. |

`reset_poe_port`/`reboot_device` trên thiết bị thật = MQTT `power_cycle` relay `power_relay` của tủ (5s), chờ ack 10s:
503 = broker mất, 504 = không ack, 502 = ESP32 từ chối, 409 = thiết bị không có relay / catalog không cho phép.
Work order của site thật lưu ở gateway (`/data/work_orders.json`, mã `FWO-…`).

Xác minh action (`its_device_up`) hiện là "executor báo đã thay đổi"; incident chỉ RESOLVED khi alert hết
(camera khởi động 30–60s + chu kỳ probe 5s + `for` của rule).

## Checklist trước demo (plan §7.2)

- [ ] `curl -s localhost:9107/metrics | grep 'its_device_up{.*CAM-LAB-01'` = 1; nhiệt độ `CB-LAB-01` đổi khi chạm DHT22.
- [ ] `curl -s localhost:9105/metrics | grep -c lab-vdt` = 0 (simulator không xuất site thật).
- [ ] `localhost:9090/targets`: `its-devices` và `its-field-lab` UP.
- [ ] `docker stop aiops-its-field-gateway` → `ITSCollectorDown{job="its-field-lab"}`; site mô phỏng không đổi.
- [ ] Tắt ESP32 → `ITSCabinetTelemetryLost`, không có `ITSCabinetPowerFailure`.
- [ ] `mosquitto_pub` không mật khẩu bị từ chối; `esp32-cab` không publish được `lab/#`.
- [ ] `grep -rE "rtsp://[^ ]*:[^ ]*@" config/ src/` không ra kết quả.
