# Firmware — tủ ITS lab `CB-LAB-01`

Firmware cho kịch bản phần cứng trong `plan_its_iot_production_integration.md` (§3, §4.2, §6).
Hợp đồng MQTT phải khớp `src/backend/aiops_its/its/gateway/` và `infra/local/mosquitto/acl`.

| Project | Thiết bị | Vai trò |
|---|---|---|
| `esp32-cabinet/` | ESP32 DevKit (PlatformIO) | Giám sát tủ: lưới 12V, DHT22, quạt + tach, relay NC 2 kênh, cầu UART→MQTT cho STM32, LWT |
| `esp32cam-rtsp/` | ESP32-CAM AI-Thinker (PlatformIO) | `CAM-LAB-02`: RTSP MJPEG `:8554/mjpeg/1`, MQTT status/telemetry, lỗi "treo luồng" |
| `stm32-tsc/` | STM32F429I-DISC1 (STM32CubeIDE) | `TSC-LAB-01`: pha đèn trên LCD, nút cảm ứng [Lỗi pha]/[Treo], heartbeat JSON 1 Hz qua UART5 |

> Chưa build trên phần cứng thật trong repo này — làm Phase 0/7 của plan trước khi demo.

## Bí mật

`include/secrets.h` của mỗi project ESP32 **không commit** (`.gitignore`: `firmware/**/secrets.h`).
Copy từ `include/secrets.example.h`. User/password MQTT tạo bằng `mosquitto_passwd`
(xem đầu `infra/local/mosquitto/mosquitto.conf`).

## esp32-cabinet

```bash
cd firmware/esp32-cabinet
cp include/secrets.example.h include/secrets.h   # sửa Wi-Fi, IP laptop, mật khẩu esp32-cab
pio run -t upload && pio device monitor
```

| Chân | Nối |
|---|---|
| GPIO34 (ADC1) | Giữa cầu phân áp 47k/10k từ rail 12V (12V → ~2,1V) |
| GPIO4 | DHT22 DATA (+ pull-up 10k) |
| GPIO35 | Tach quạt (+ pull-up 10k lên 3V3), 2 xung/vòng |
| GPIO25 | IRF520 SIG (quạt bật > 40°C, tắt < 37°C) |
| GPIO26 / GPIO27 | Relay IN1 (CAM-LAB-01) / IN2 (CAM-LAB-02), module kích mức thấp, tiếp điểm **NC** |
| GPIO16 (RX2) / GPIO17 (TX2) | DISC1 PC12 (UART5 TX) / PD2 (UART5 RX), **chung GND** |

- ESP32 cấp nguồn từ powerbank ("UPS") → mất lưới vẫn báo `power_supply_ok=false`.
- Lệnh chỉ nhận `{"action":"power_cycle","relay":1|2,"duration_s":3..10,"command_id":…}`;
  `command_id` lặp lại (QoS 1 gửi lại) chỉ ack lại, không ngắt nguồn lần hai. Ack `done` gửi sau khi đóng lại nguồn
  (gateway chờ tối đa 10s, `duration_s` mặc định 5s).
- `ups_battery_ratio` là ước lượng theo thời gian chạy UPS (30 phút = `ups_capacity_min` của topology).
- Watchdog 15s.

## esp32cam-rtsp

```bash
cd firmware/esp32cam-rtsp
cp include/secrets.example.h include/secrets.h   # IP tĩnh phải trùng rtsp_host của CAM-LAB-02
pio run -t upload
```

- Lỗi "treo": `uv run python scripts/lab_fault.py hang CAM-LAB-02` hoặc nút bấm GPIO13→GND.
  RTSP đóng (TCP 8554 bị từ chối) nhưng Wi-Fi + MQTT vẫn sống (`stream_ok=false`) → gateway ghi
  `probe_stage=tcp_refused`, `its_device_host_reachable=1` → agent đề xuất reset PoE.
- Không dùng nút BOOT (GPIO0): trên AI-Thinker GPIO0 là XCLK của camera.
- Lỗi chỉ nằm trong RAM: relay ngắt nguồn → board khởi động lại khỏe. `recover` chỉ dùng khi tập dượt.

## stm32-tsc (STM32CubeIDE)

Repo chỉ chứa lớp ứng dụng (`Core/Inc/tsc_app.h`, `Core/Src/tsc_app.c`). Tạo project:

1. STM32CubeIDE → *New STM32 Project* → Board Selector `STM32F429I-DISC1` → *Initialize all peripherals with their default mode* = Yes.
2. Bật **UART5** (Asynchronous, 115200 8N1). Kiểm tra CubeMX gán **PC12 = UART5_TX, PD2 = UART5_RX** và không báo xung đột
   với LTDC/FMC/SPI5/I2C3; đối chiếu schematic UM1670. Có xung đột → chọn UART khác còn trống và đổi dây.
3. Thêm BSP của STM32CubeF4 cho DISC1 vào project: `Drivers/BSP/STM32F429I-Discovery/` (`stm32f429i_discovery.c`, `_lcd.c`,
   `_ts.c`, `_sdram.c`, `_io.c`) + `Drivers/BSP/Components/ili9341`, `stmpe811` + `Utilities/Fonts`.
4. Copy `tsc_app.h`/`tsc_app.c` vào `Core/Inc`, `Core/Src`. Trong `main.c`:

```c
/* USER CODE BEGIN Includes */
#include "tsc_app.h"
/* USER CODE END Includes */
...
  /* USER CODE BEGIN 2 */
  tsc_app_init(&huart5);
  /* USER CODE END 2 */
  while (1)
  {
    /* USER CODE BEGIN 3 */
    tsc_app_loop();
  }
```

5. Nguồn: USB mini-B (ST-LINK) lấy 5V từ LM2596 trên rail lưới → mất lưới thì LCD tắt (hiệu ứng domino).

Hành vi: [Lỗi pha] (hoặc nút B1) → `phase_faults` 3–6, vàng nháy → `ITSDeviceMetricCritical`; bấm lại để xóa.
[Treo] → UART im + LCD đứng → sau 5s gateway coi `TSC-LAB-01` mất → `ITSDeviceOffline`; chạm bất kỳ để phục hồi.
Bộ điều khiển không có relay riêng và catalog chỉ cho `reboot_device` → agent đề xuất work order, không reset PoE.
