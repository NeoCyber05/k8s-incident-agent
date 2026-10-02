/*
 * TSC-LAB-01: traffic signal controller stand-in on STM32F429I-DISC1.
 * Application layer only; CubeMX generates the HAL/BSP init (see README.md).
 */
#ifndef TSC_APP_H
#define TSC_APP_H

#include "stm32f4xx_hal.h"

/* Call once after MX_*_Init() and BSP init, with the UART wired to the ESP32 (UART5). */
void tsc_app_init(UART_HandleTypeDef *uart_to_esp32);

/* Call from the main while(1) loop; non-blocking. */
void tsc_app_loop(void);

/* Controller temperature in Celsius; weak default returns a plausible constant.
 * Override with an internal-sensor (ADC1 channel 18) reading if desired. */
float tsc_read_temperature_c(void);

#endif /* TSC_APP_H */
