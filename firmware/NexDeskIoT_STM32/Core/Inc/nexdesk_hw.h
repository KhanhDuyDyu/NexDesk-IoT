/**
 * @file    nexdesk_hw.h
 * @brief   Hardware drivers for NexDesk IoT on STM32F401RE (Nucleo-64):
 *          - 2x WS2812B 8-LED bars in parallel on PA8 (D7) via TIM1_UP + DMA2_Stream5 (800 kHz)
 *            with 18 rich RGB effects (3 Music Visualizers, Thermal, Charge Wave, Pomodoro,
 *            Knight Rider, Fire, Ocean, Police, Sparkle, Cyberpunk, Rainbow, Chase, Breathe...)
 *          - DFPlayer Mini on USART6: PC6 (CN10-4 TX), PC7 (D9 RX) @ 9600 bps + dynamic queue
 *          - EC11 Rotary Encoder on TIM3: PA6 (D12), PA7 (D11), button PB6 (D10)
 *          - External Push Button BTN1 on PC0 (A5)
 */
#ifndef __NEXDESK_HW_H
#define __NEXDESK_HW_H

#include "main.h"
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define NEXDESK_LED_COUNT      8U
#define NEXDESK_MAX_LED_BR     35U  /* USB 5V safe cap (%) */
#define NEXDESK_MAX_DF_VOL     20U  /* USB 5V safe cap (0..30) */

typedef enum {
  LED_MODE_OFF = 0,
  LED_MODE_SOLID,
  LED_MODE_BREATHE,
  LED_MODE_BLINK,
  LED_MODE_CHASE,
  LED_MODE_RAINBOW,
  LED_MODE_DIM,
  /* Music Visualizers (50 FPS WASAPI UDP + 100 FPS STM32 render) */
  LED_MODE_MUSIC_BUMCHAT,
  LED_MODE_MUSIC_VU,
  LED_MODE_MUSIC_CENTER,
  LED_MODE_MUSIC_RAINBOW,
  /* Smart Data-Driven Modes */
  LED_MODE_THERMAL,
  LED_MODE_CHARGE_WAVE,
  LED_MODE_POMO_BAR,
  /* Rich Decorative & Gaming Effects */
  LED_MODE_KNIGHT,
  LED_MODE_FIRE,
  LED_MODE_OCEAN,
  LED_MODE_POLICE,
  LED_MODE_SPARKLE,
  LED_MODE_CYBER
} NexDeskLedMode;

typedef enum {
  LED_BAR_STATUS = 0,
  LED_BAR_CPU,
  LED_BAR_RAM,
  LED_BAR_BATTERY,
  LED_BAR_POMODORO
} NexDeskBarSource;

typedef struct {
  NexDeskLedMode   mode;
  NexDeskBarSource bar_source;
  uint8_t          r;
  uint8_t          g;
  uint8_t          b;
  uint8_t          brightness; /* 0..35 */
  uint8_t          speed;      /* 1..5 */
} NexDeskLedState;

typedef struct {
  uint8_t  metric_percent;   /* for bar_source cpu/ram/bat/pomo */
  uint8_t  vu_level;         /* 0..100 live Bass/Kick level */
  uint8_t  vu_peak;          /* 0..100 slow-falling peak hold */
  uint32_t vu_beat_count;    /* increments on each FFT drum hit */
  uint8_t  vu_beat_type;     /* 1 = BUM (Kick UP), 2 = CHAT (Snare DOWN) */
  uint32_t vu_last_rx_ms;    /* HAL_GetTick() of last $VU frame */
  uint8_t  temp_c;           /* max(CPU, GPU) temp in C */
  uint8_t  bat_pct;          /* 0..100 */
  uint8_t  bat_charging;     /* 1 if AC plugged */
  uint8_t  pomo_running;     /* 1 if running */
  uint16_t pomo_rem_sec;     /* remaining seconds */
  uint16_t pomo_tot_sec;     /* total seconds */
} NexDeskLedContext;

/* Initialize PA8/TIM1+DMA2, PC6/PC7/USART6, PA6/PA7/TIM3, PB6, PC0 */
void NexDesk_HW_Init(void);

/* WS2812B 8-LED parallel strip rendering (call in main loop, ~40 FPS cap) */
void NexDesk_LED_Render(const NexDeskLedState *st, const NexDeskLedContext *ctx);
void NexDesk_LED_FlashFeedback(uint8_t r, uint8_t g, uint8_t b);

/* DFPlayer Mini (USART6 @ 9600 bps, /mp3/0001.mp3 .. /mp3/0205.mp3) */
void NexDesk_DFPlayer_SetVolume(uint8_t volume);
void NexDesk_DFPlayer_PlayTrack(uint16_t track_id);
void NexDesk_DFPlayer_QueueTracks(const uint16_t *tracks, uint8_t count);
void NexDesk_DFPlayer_Tick(void);

/* EC11 Rotary Encoder (returns mechanical clicks since last call: +CW, -CCW) */
int8_t  NexDesk_Encoder_ReadSteps(void);
uint8_t NexDesk_Encoder_BtnPressed(void);

/* External Button BTN1 on PC0 (A5) */
uint8_t NexDesk_Btn1_Pressed(void);

#ifdef __cplusplus
}
#endif

#endif /* __NEXDESK_HW_H */
