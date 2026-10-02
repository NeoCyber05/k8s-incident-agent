/*
 * TSC-LAB-01 application: signal phases on the 2.4" LCD, two touch buttons
 * that inject demo faults, and a 1 Hz JSON heartbeat over UART5 to the ESP32
 * cabinet monitor, which forwards it to MQTT (its/lab-vdt/TSC-LAB-01/telemetry).
 *
 *   [Loi pha] (or user button B1/PA0): phase_faults jumps to 3..6 and the
 *             signal falls back to flashing yellow -> ITSDeviceMetricCritical.
 *   [Treo]   : UART goes silent and the LCD freezes -> ITSDeviceOffline.
 *             Touch anywhere to recover.
 *
 * LD3 (green, PG13) blinks with each heartbeat; LD4 (red, PG14) lights on fault.
 * JSON line: {"ts":123,"phase":"green","phase_faults":0,"temperature_c":36.0}\n
 */
#include "tsc_app.h"

#include <stdio.h>
#include <string.h>

#include "stm32f429i_discovery.h"
#include "stm32f429i_discovery_lcd.h"
#include "stm32f429i_discovery_ts.h"

typedef enum { PHASE_GREEN, PHASE_YELLOW, PHASE_RED, PHASE_FLASHING } Phase;

static const uint32_t PHASE_MS[] = {10000, 3000, 10000, 0};
static const char *PHASE_NAME[] = {"green", "yellow", "red", "flashing_yellow"};

#define HEARTBEAT_MS 1000U
#define FLASH_MS 500U
#define LIGHT_X 120
#define LIGHT_R 32
#define BUTTON_Y 270
#define BUTTON_H 44

static UART_HandleTypeDef *uart;
static Phase phase = PHASE_GREEN;
static uint32_t phase_started;
static uint32_t last_heartbeat;
static uint32_t last_flash;
static uint8_t flash_on;
static uint32_t phase_faults;
static uint8_t faulted;
static uint8_t hung;
static uint8_t touch_was_down;
static uint8_t button_was_down;

__weak float tsc_read_temperature_c(void) { return 36.0f; }

static void draw_light(int y, uint32_t on_color, uint8_t on) {
  BSP_LCD_SetTextColor(on ? on_color : LCD_COLOR_DARKGRAY);
  BSP_LCD_FillCircle(LIGHT_X, y, LIGHT_R);
}

static void draw_buttons(void) {
  BSP_LCD_SetTextColor(LCD_COLOR_ORANGE);
  BSP_LCD_FillRect(4, BUTTON_Y, 112, BUTTON_H);
  BSP_LCD_SetTextColor(LCD_COLOR_RED);
  BSP_LCD_FillRect(124, BUTTON_Y, 112, BUTTON_H);
  BSP_LCD_SetBackColor(LCD_COLOR_ORANGE);
  BSP_LCD_SetTextColor(LCD_COLOR_BLACK);
  BSP_LCD_DisplayStringAt(16, BUTTON_Y + 14, (uint8_t *)"Loi pha", LEFT_MODE);
  BSP_LCD_SetBackColor(LCD_COLOR_RED);
  BSP_LCD_SetTextColor(LCD_COLOR_WHITE);
  BSP_LCD_DisplayStringAt(156, BUTTON_Y + 14, (uint8_t *)"Treo", LEFT_MODE);
}

static void draw(void) {
  char line[32];
  uint8_t red = phase == PHASE_RED;
  uint8_t yellow = phase == PHASE_YELLOW || (phase == PHASE_FLASHING && flash_on);
  uint8_t green = phase == PHASE_GREEN;
  draw_light(60, LCD_COLOR_RED, red);
  draw_light(135, LCD_COLOR_YELLOW, yellow);
  draw_light(210, LCD_COLOR_GREEN, green);
  BSP_LCD_SetBackColor(LCD_COLOR_BLACK);
  BSP_LCD_SetTextColor(LCD_COLOR_WHITE);
  snprintf(line, sizeof(line), "TSC-LAB-01 loi:%lu ", (unsigned long)phase_faults);
  BSP_LCD_DisplayStringAt(0, 4, (uint8_t *)line, CENTER_MODE);
}

static void set_phase(Phase next) {
  phase = next;
  phase_started = HAL_GetTick();
  draw();
}

static void inject_phase_fault(void) {
  faulted = 1;
  phase_faults = 3 + (HAL_GetTick() % 4); /* 3..6, matches the catalog's sim fault range */
  BSP_LED_On(LED4);
  set_phase(PHASE_FLASHING);
}

static void clear_phase_fault(void) {
  faulted = 0;
  phase_faults = 0;
  BSP_LED_Off(LED4);
  set_phase(PHASE_RED);
}

static void enter_hang(void) {
  hung = 1;
  BSP_LED_On(LED4);
  BSP_LCD_SetBackColor(LCD_COLOR_BLACK);
  BSP_LCD_SetTextColor(LCD_COLOR_RED);
  BSP_LCD_DisplayStringAt(0, 240, (uint8_t *)"  TREO  ", CENTER_MODE);
}

static void leave_hang(void) {
  hung = 0;
  BSP_LED_Off(LED4);
  BSP_LCD_Clear(LCD_COLOR_BLACK);
  draw_buttons();
  set_phase(faulted ? PHASE_FLASHING : PHASE_RED);
}

static void send_heartbeat(void) {
  char json[128];
  float temperature = tsc_read_temperature_c();
  int len = snprintf(json, sizeof(json),
                     "{\"ts\":%lu,\"phase\":\"%s\",\"phase_faults\":%lu,\"temperature_c\":%d.%d}\n",
                     (unsigned long)(HAL_GetTick() / 1000U), PHASE_NAME[phase], (unsigned long)phase_faults,
                     (int)temperature, (int)((temperature - (int)temperature) * 10.0f));
  if (len > 0) HAL_UART_Transmit(uart, (uint8_t *)json, (uint16_t)len, 50);
  BSP_LED_Toggle(LED3);
}

static void handle_inputs(void) {
  TS_StateTypeDef touch;
  BSP_TS_GetState(&touch);
  uint8_t down = touch.TouchDetected != 0;
  uint8_t pressed = down && !touch_was_down;
  touch_was_down = down;

  uint8_t button = BSP_PB_GetState(BUTTON_KEY) == GPIO_PIN_SET;
  uint8_t button_pressed = button && !button_was_down;
  button_was_down = button;

  if (hung) {
    if (pressed || button_pressed) leave_hang();
    return;
  }
  if (button_pressed) {
    faulted ? clear_phase_fault() : inject_phase_fault();
    return;
  }
  if (!pressed || touch.Y < BUTTON_Y || touch.Y > BUTTON_Y + BUTTON_H) return;
  if (touch.X < 120) {
    faulted ? clear_phase_fault() : inject_phase_fault();
  } else {
    enter_hang();
  }
}

void tsc_app_init(UART_HandleTypeDef *uart_to_esp32) {
  uart = uart_to_esp32;
  BSP_LED_Init(LED3);
  BSP_LED_Init(LED4);
  BSP_PB_Init(BUTTON_KEY, BUTTON_MODE_GPIO);

  BSP_LCD_Init();
  BSP_LCD_LayerDefaultInit(0, LCD_FRAME_BUFFER);
  BSP_LCD_SelectLayer(0);
  BSP_LCD_DisplayOn();
  BSP_LCD_Clear(LCD_COLOR_BLACK);
  BSP_LCD_SetFont(&Font16);
  BSP_TS_Init(BSP_LCD_GetXSize(), BSP_LCD_GetYSize());

  draw_buttons();
  set_phase(PHASE_RED);
  last_heartbeat = HAL_GetTick();
}

void tsc_app_loop(void) {
  uint32_t now = HAL_GetTick();
  handle_inputs();
  if (hung) return; /* frozen LCD, silent UART: the ESP32 stops bridging, gateway marks it down */

  if (phase == PHASE_FLASHING) {
    if (now - last_flash >= FLASH_MS) {
      last_flash = now;
      flash_on = !flash_on;
      draw();
    }
  } else if (now - phase_started >= PHASE_MS[phase]) {
    set_phase(phase == PHASE_GREEN ? PHASE_YELLOW : phase == PHASE_YELLOW ? PHASE_RED : PHASE_GREEN);
  }

  if (now - last_heartbeat >= HEARTBEAT_MS) {
    last_heartbeat = now;
    send_heartbeat();
  }
}
