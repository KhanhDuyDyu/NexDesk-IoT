/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Main program body
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "usart.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "nexdesk_hw.h"
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */

/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */
#define RX_QUEUE_LEN  16
#define RX_LINE_MAX   128

static uint8_t  u1_rx_byte = 0;
static char     u1_line_buf[RX_LINE_MAX];
static uint16_t u1_line_idx = 0;

static char     u1_queue[RX_QUEUE_LEN][RX_LINE_MAX];
static volatile uint8_t u1_q_head = 0;
static volatile uint8_t u1_q_tail = 0;

/* Onboard LD2 status: 0 = OFF, 1 = SOLID, 2 = SLOW (600ms), 3 = FAST (150ms) */
static uint8_t  ld2_pattern = 1;
static uint32_t last_led_ms = 0;

/* Live state synced from Laptop/iPhone via ESP32 (pure deep blue until synced) */
static NexDeskLedState led_state = {
  .mode       = LED_MODE_SOLID,
  .bar_source = LED_BAR_STATUS,
  .r          = 0x00U,
  .g          = 0x00U,
  .b          = 0xFFU,
  .brightness = 25U,
  .speed      = 3U
};

static uint32_t last_esp32_rx_ms = 0U;

static uint8_t  tel_cpu_pct   = 0U;
static uint8_t  tel_ram_pct   = 0U;
static uint8_t  tel_bat_pct   = 100U;
static uint8_t  tel_bat_chg   = 0U;
static uint8_t  tel_temp_c    = 45U;
static uint8_t  pomo_pct      = 0U;
static uint8_t  pomo_running  = 0U;
static uint16_t pomo_rem_sec  = 1500U;
static uint16_t pomo_tot_sec  = 1500U;
static uint8_t  vu_level      = 0U;
static uint8_t  vu_peak       = 0U;
static uint32_t vu_beat_count = 0U;
static uint8_t  vu_beat_type  = 0U;
static uint32_t vu_last_rx_ms = 0U;
static uint32_t last_aud_seq   = 0U;
static uint8_t  aud_synced     = 0U;
static uint32_t last_speak_seq = 0U;
static uint8_t  speak_synced   = 0U;

/* Button debounce trackers */
typedef struct {
  uint8_t  prev_pressed;
  uint32_t press_start_ms;
} BtnTracker;

static BtnTracker btn_b1   = {0, 0};
static BtnTracker btn_ext1 = {0, 0};
static BtnTracker btn_enc  = {0, 0};

/* EC11 encoder step batcher (prevents flooding Wi-Fi when spinning fast) */
static int16_t  enc_pending_steps = 0;
static uint32_t enc_last_move_ms  = 0;
/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */
static void debug_print(const char *msg)
{
  HAL_UART_Transmit(&huart2, (uint8_t *)msg, (uint16_t)strlen(msg), 100);
}

static uint8_t calc_xor_checksum(const char *body)
{
  uint8_t cs = 0;
  while (*body)
  {
    cs ^= (uint8_t)(*body++);
  }
  return cs;
}

static void send_frame_to_esp32(const char *body)
{
  char out[RX_LINE_MAX];
  uint8_t cs = calc_xor_checksum(body);
  int len = snprintf(out, sizeof(out), "$%s*%02X\n", body, cs);
  if (len > 0)
  {
    HAL_UART_Transmit(&huart1, (uint8_t *)out, (uint16_t)len, 100);
    debug_print("[STM32 -> ESP32] ");
    debug_print(out);
  }
}

static int parse_kv_int(const char *frame, const char *key, int fallback)
{
  const char *p = strstr(frame, key);
  if (p == NULL)
  {
    return fallback;
  }
  p += strlen(key);
  return atoi(p);
}

static uint8_t hex_nibble(char c)
{
  if (c >= '0' && c <= '9') return (uint8_t)(c - '0');
  if (c >= 'a' && c <= 'f') return (uint8_t)(c - 'a' + 10);
  if (c >= 'A' && c <= 'F') return (uint8_t)(c - 'A' + 10);
  return 0U;
}

static void parse_hex_color(const char *frame, uint8_t *r, uint8_t *g, uint8_t *b)
{
  const char *p = strstr(frame, "color=");
  if (p == NULL) return;
  p += 6;
  if (strlen(p) < 6U) return;
  *r = (uint8_t)((hex_nibble(p[0]) << 4) | hex_nibble(p[1]));
  *g = (uint8_t)((hex_nibble(p[2]) << 4) | hex_nibble(p[3]));
  *b = (uint8_t)((hex_nibble(p[4]) << 4) | hex_nibble(p[5]));
}

static void handle_frame_from_esp32(const char *frame)
{
  last_esp32_rx_ms = HAL_GetTick();

  /* Fast-path for 50 FPS Bass/Kick VU packets (skip slow USART2 debug print) */
  if (strncmp(frame, "$VU,", 4) == 0)
  {
    int lv = parse_kv_int(frame, "lv=", 0);
    int pk = parse_kv_int(frame, "pk=", 0);
    int bt = parse_kv_int(frame, "bt=", 0);
    vu_level = (uint8_t)((lv < 0) ? 0 : (lv > 100 ? 100 : lv));
    vu_peak  = (uint8_t)((pk < 0) ? 0 : (pk > 100 ? 100 : pk));
    if (bt > 0)
    {
      vu_beat_type = (uint8_t)((bt == 2) ? 2U : 1U);
      vu_beat_count++;
    }
    vu_last_rx_ms = last_esp32_rx_ms;
    return;
  }

  /* Skip slow blocking USART2 debug print during music modes so 100 FPS never stutters */
  uint8_t in_music = (led_state.mode == LED_MODE_MUSIC_BUMCHAT ||
                      led_state.mode == LED_MODE_MUSIC_VU ||
                      led_state.mode == LED_MODE_MUSIC_CENTER ||
                      led_state.mode == LED_MODE_MUSIC_RAINBOW) ? 1U : 0U;
  if (!in_music)
  {
    debug_print("[ESP32 -> STM32] ");
    debug_print(frame);
    debug_print("\r\n");
  }

  if (strncmp(frame, "$TEL,", 5) == 0)
  {
    int cpu = parse_kv_int(frame, "cpu=", tel_cpu_pct);
    int ct  = parse_kv_int(frame, "ct=", -1);
    int gpu = parse_kv_int(frame, "gpu=", -1);
    int ram = parse_kv_int(frame, "ram=", tel_ram_pct);
    int bat = parse_kv_int(frame, "bat=", tel_bat_pct);
    int chg = parse_kv_int(frame, "chg=", tel_bat_chg);
    tel_cpu_pct = (uint8_t)((cpu < 0) ? 0 : (cpu > 100 ? 100 : cpu));
    tel_ram_pct = (uint8_t)((ram < 0) ? 0 : (ram > 100 ? 100 : ram));
    tel_bat_pct = (uint8_t)((bat < 0) ? 0 : (bat > 100 ? 100 : bat));
    tel_bat_chg = (chg > 0) ? 1U : 0U;
    int hottest = (ct > gpu) ? ct : gpu;
    if (hottest > 10 && hottest < 120)
    {
      tel_temp_c = (uint8_t)hottest;
    }
  }
  else if (strncmp(frame, "$LED,", 5) == 0)
  {
    parse_hex_color(frame, &led_state.r, &led_state.g, &led_state.b);
    int br  = parse_kv_int(frame, "br=", led_state.brightness);
    int spd = parse_kv_int(frame, "spd=", led_state.speed);
    led_state.brightness = (uint8_t)((br < 0) ? 0 : (br > NEXDESK_MAX_LED_BR ? NEXDESK_MAX_LED_BR : br));
    led_state.speed      = (uint8_t)((spd < 1) ? 1 : (spd > 5 ? 5 : spd));

    if (strstr(frame, "mode=off") != NULL || led_state.brightness == 0U)
    {
      led_state.mode = LED_MODE_OFF;
      ld2_pattern = 0;
    }
    else if (strstr(frame, "mode=music_bumchat") != NULL) { led_state.mode = LED_MODE_MUSIC_BUMCHAT; ld2_pattern = 2; }
    else if (strstr(frame, "mode=music_vu") != NULL)      { led_state.mode = LED_MODE_MUSIC_VU;      ld2_pattern = 2; }
    else if (strstr(frame, "mode=music_center") != NULL)  { led_state.mode = LED_MODE_MUSIC_CENTER;  ld2_pattern = 2; }
    else if (strstr(frame, "mode=music_rainbow") != NULL) { led_state.mode = LED_MODE_MUSIC_RAINBOW; ld2_pattern = 2; }
    else if (strstr(frame, "mode=thermal") != NULL)       { led_state.mode = LED_MODE_THERMAL;       ld2_pattern = 1; }
    else if (strstr(frame, "mode=charge_wave") != NULL)   { led_state.mode = LED_MODE_CHARGE_WAVE;   ld2_pattern = 2; }
    else if (strstr(frame, "mode=pomo_bar") != NULL)      { led_state.mode = LED_MODE_POMO_BAR;      ld2_pattern = 1; }
    else if (strstr(frame, "mode=knight") != NULL)        { led_state.mode = LED_MODE_KNIGHT;        ld2_pattern = 2; }
    else if (strstr(frame, "mode=fire") != NULL)          { led_state.mode = LED_MODE_FIRE;          ld2_pattern = 2; }
    else if (strstr(frame, "mode=ocean") != NULL)         { led_state.mode = LED_MODE_OCEAN;         ld2_pattern = 2; }
    else if (strstr(frame, "mode=police") != NULL)        { led_state.mode = LED_MODE_POLICE;        ld2_pattern = 3; }
    else if (strstr(frame, "mode=sparkle") != NULL)       { led_state.mode = LED_MODE_SPARKLE;       ld2_pattern = 2; }
    else if (strstr(frame, "mode=cyber") != NULL)         { led_state.mode = LED_MODE_CYBER;         ld2_pattern = 2; }
    else if (strstr(frame, "mode=blink") != NULL)         { led_state.mode = LED_MODE_BLINK;         ld2_pattern = 3; }
    else if (strstr(frame, "mode=breathe") != NULL)       { led_state.mode = LED_MODE_BREATHE;       ld2_pattern = 2; }
    else if (strstr(frame, "mode=chase") != NULL)         { led_state.mode = LED_MODE_CHASE;         ld2_pattern = 2; }
    else if (strstr(frame, "mode=rainbow") != NULL)       { led_state.mode = LED_MODE_RAINBOW;       ld2_pattern = 2; }
    else if (strstr(frame, "mode=dim") != NULL)           { led_state.mode = LED_MODE_DIM;           ld2_pattern = 1; }
    else                                                  { led_state.mode = LED_MODE_SOLID;         ld2_pattern = 1; }

    if (strstr(frame, "bar=cpu") != NULL)           led_state.bar_source = LED_BAR_CPU;
    else if (strstr(frame, "bar=ram") != NULL)      led_state.bar_source = LED_BAR_RAM;
    else if (strstr(frame, "bar=battery") != NULL)  led_state.bar_source = LED_BAR_BATTERY;
    else if (strstr(frame, "bar=pomodoro") != NULL) led_state.bar_source = LED_BAR_POMODORO;
    else                                            led_state.bar_source = LED_BAR_STATUS;
  }
  else if (strncmp(frame, "$AUD,", 5) == 0)
  {
    int vol   = parse_kv_int(frame, "vol=", 18);
    int mute  = parse_kv_int(frame, "mute=", 0);
    int track = parse_kv_int(frame, "track=", 1);
    uint32_t seq = (uint32_t)parse_kv_int(frame, "seq=", 0);

    NexDesk_DFPlayer_SetVolume((uint8_t)(mute ? 0 : (vol < 0 ? 0 : vol)));
    if (!aud_synced)
    {
      aud_synced   = 1U;
      last_aud_seq = seq;
    }
    else if (seq != last_aud_seq)
    {
      last_aud_seq = seq;
      if (!mute && track > 0)
      {
        NexDesk_DFPlayer_PlayTrack((uint16_t)track);
      }
    }
  }
  else if (strncmp(frame, "$SPEAK,", 7) == 0)
  {
    uint32_t seq = (uint32_t)parse_kv_int(frame, "seq=", 0);
    if (!speak_synced)
    {
      speak_synced   = 1U;
      last_speak_seq = seq;
    }
    else if (seq != last_speak_seq)
    {
      last_speak_seq = seq;
      const char *p = strstr(frame, "tracks=");
      if (p != NULL)
      {
        p += 7;
        uint16_t list[10];
        uint8_t cnt = 0U;
        while (*p && *p != '*' && *p != ',' && cnt < 10U)
        {
          int v = atoi(p);
          if (v > 0) list[cnt++] = (uint16_t)v;
          while (*p && *p != '-' && *p != '*' && *p != ',') p++;
          if (*p == '-') p++;
        }
        if (cnt > 0U)
        {
          NexDesk_DFPlayer_QueueTracks(list, cnt);
        }
      }
    }
  }
  else if (strncmp(frame, "$POMO,", 6) == 0)
  {
    int sec = parse_kv_int(frame, "sec=", 0);
    int tot = parse_kv_int(frame, "tot=", 1500);
    pomo_running = (strstr(frame, "state=running") != NULL) ? 1U : 0U;
    if (tot > 0 && sec >= 0 && sec <= tot)
    {
      pomo_rem_sec = (uint16_t)sec;
      pomo_tot_sec = (uint16_t)tot;
      pomo_pct     = (uint8_t)(((tot - sec) * 100) / tot);
    }
  }
  else if (strncmp(frame, "$MODE,", 6) == 0)
  {
    if (strstr(frame, "name=silent") != NULL)
    {
      ld2_pattern = 0;
      led_state.mode = LED_MODE_OFF;
    }
    else if (ld2_pattern != 0 && strstr(frame, "lenovo=performance") != NULL)
    {
      ld2_pattern = 3;
    }
  }
}

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
  if (huart->Instance == USART1)
  {
    char c = (char)u1_rx_byte;
    if (c == '\n')
    {
      if (u1_line_idx > 0 && u1_line_buf[0] == '$')
      {
        u1_line_buf[u1_line_idx] = '\0';
        uint8_t next_head = (uint8_t)((u1_q_head + 1U) % RX_QUEUE_LEN);
        if (next_head != u1_q_tail)
        {
          strcpy(u1_queue[u1_q_head], u1_line_buf);
          u1_q_head = next_head;
        }
      }
      u1_line_idx = 0;
    }
    else if (c != '\r')
    {
      if (u1_line_idx < (RX_LINE_MAX - 1U))
      {
        u1_line_buf[u1_line_idx++] = c;
      }
      else
      {
        u1_line_idx = 0;
      }
    }
    HAL_UART_Receive_IT(&huart1, &u1_rx_byte, 1);
  }
}

static void ensure_uart1_rx_armed(void)
{
  if (huart1.RxState == HAL_UART_STATE_READY)
  {
    __HAL_UART_CLEAR_OREFLAG(&huart1);
    __HAL_UART_CLEAR_FEFLAG(&huart1);
    __HAL_UART_CLEAR_NEFLAG(&huart1);
    volatile uint32_t dummy = huart1.Instance->DR;
    (void)dummy;
    HAL_UART_Receive_IT(&huart1, &u1_rx_byte, 1);
  }
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
  if (huart->Instance == USART1)
  {
    __HAL_UART_CLEAR_OREFLAG(huart);
    __HAL_UART_CLEAR_FEFLAG(huart);
    __HAL_UART_CLEAR_NEFLAG(huart);
    volatile uint32_t dummy = huart->Instance->DR;
    (void)dummy;
    u1_line_idx = 0;
    HAL_UART_Receive_IT(&huart1, &u1_rx_byte, 1);
  }
}

static void update_ld2_led(void)
{
  uint32_t now = HAL_GetTick();
  /* Neu chua nhan duoc khung nao tu ESP32 trong > 4 giay -> nhay cham 1s bao chua thong UART */
  if (last_esp32_rx_ms == 0U || (now - last_esp32_rx_ms) > 4000U)
  {
    if ((now - last_led_ms) >= 1000U)
    {
      last_led_ms = now;
      HAL_GPIO_TogglePin(LD2_GPIO_Port, LD2_Pin);
    }
    return;
  }

  if (ld2_pattern == 0)
  {
    HAL_GPIO_WritePin(LD2_GPIO_Port, LD2_Pin, GPIO_PIN_RESET);
  }
  else if (ld2_pattern == 1)
  {
    HAL_GPIO_WritePin(LD2_GPIO_Port, LD2_Pin, GPIO_PIN_SET);
  }
  else
  {
    uint32_t period = (ld2_pattern == 3) ? 150U : 600U;
    if ((now - last_led_ms) >= period)
    {
      last_led_ms = now;
      HAL_GPIO_TogglePin(LD2_GPIO_Port, LD2_Pin);
    }
  }
}

static uint8_t poll_button_event(BtnTracker *tr, uint8_t pressed)
{
  /* Returns: 0 = none, 1 = short press, 2 = long hold (>= 800ms) */
  uint32_t now = HAL_GetTick();
  uint8_t ev = 0U;

  if (pressed && !tr->prev_pressed)
  {
    tr->press_start_ms = now;
  }
  else if (!pressed && tr->prev_pressed)
  {
    uint32_t held = now - tr->press_start_ms;
    if (held >= 800U)      ev = 2U;
    else if (held >= 35U)  ev = 1U;
  }
  tr->prev_pressed = pressed;
  return ev;
}

static void poll_all_inputs(void)
{
  /* 1. Nut xanh co san B1 (PC13): ngan = Pomodoro, giu = Coding Mode */
  uint8_t b1_ev = poll_button_event(
      &btn_b1, (HAL_GPIO_ReadPin(B1_GPIO_Port, B1_Pin) == GPIO_PIN_RESET) ? 1U : 0U);
  if (b1_ev == 1U)
  {
    NexDesk_LED_FlashFeedback(56U, 189U, 248U);
    send_frame_to_esp32("BTN,id=3,act=press");
  }
  else if (b1_ev == 2U)
  {
    NexDesk_LED_FlashFeedback(168U, 85U, 247U);
    send_frame_to_esp32("BTN,id=2,act=hold");
  }

  /* 2. Nut nhan roi BTN1 (PC0 / A5): ngan = Mo VS Code (BTN 1), giu = Mute (BTN 5) */
  uint8_t ext_ev = poll_button_event(&btn_ext1, NexDesk_Btn1_Pressed());
  if (ext_ev == 1U)
  {
    NexDesk_LED_FlashFeedback(34U, 197U, 94U);
    send_frame_to_esp32("BTN,id=1,act=press");
  }
  else if (ext_ev == 2U)
  {
    NexDesk_LED_FlashFeedback(245U, 158U, 11U);
    send_frame_to_esp32("BTN,id=5,act=hold");
  }

  /* 3. Nut giua cua num xoay EC11 (PB6 / D10): doi che do Encoder */
  uint8_t enc_btn_ev = poll_button_event(&btn_enc, NexDesk_Encoder_BtnPressed());
  if (enc_btn_ev >= 1U)
  {
    NexDesk_LED_FlashFeedback(255U, 255U, 255U);
    send_frame_to_esp32("ENC,dir=click,step=1");
  }

  /* 4. Xoay num EC11 (PA6/PA7): gom nhip 110ms de gui muot qua Wi-Fi */
  int8_t steps = NexDesk_Encoder_ReadSteps();
  if (steps != 0)
  {
    enc_pending_steps += steps;
    enc_last_move_ms = HAL_GetTick();
  }
  if (enc_pending_steps != 0 && (HAL_GetTick() - enc_last_move_ms) >= 110U)
  {
    char cmd[48];
    const char *dir = (enc_pending_steps > 0) ? "cw" : "ccw";
    int cnt = (enc_pending_steps > 0) ? enc_pending_steps : -enc_pending_steps;
    if (cnt > 8) cnt = 8;
    snprintf(cmd, sizeof(cmd), "ENC,dir=%s,step=%d", dir, cnt);
    send_frame_to_esp32(cmd);
    enc_pending_steps = 0;
  }
}

static uint8_t current_bar_metric(void)
{
  switch (led_state.bar_source)
  {
    case LED_BAR_CPU:      return tel_cpu_pct;
    case LED_BAR_RAM:      return tel_ram_pct;
    case LED_BAR_BATTERY:  return tel_bat_pct;
    case LED_BAR_POMODORO: return pomo_pct;
    default:               return 100U;
  }
}
/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{

  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_USART1_UART_Init();
  MX_USART2_UART_Init();
  /* USER CODE BEGIN 2 */
  debug_print("\r\n=== NexDesk STM32F401RE Main Firmware Booting ===\r\n");
  NexDesk_HW_Init();
  NexDesk_DFPlayer_PlayTrack(1U); /* Phat 0001.mp3 chao mung (neu co the nho) */
  debug_print("HW Ready: 2x WS2812B(PA8) | DFPlayer(PC6/PC7) | EC11(PA6/PA7/PB6) | BTN1(PC0)\r\n");
  ensure_uart1_rx_armed();
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
    ensure_uart1_rx_armed();
    while (u1_q_tail != u1_q_head)
    {
      handle_frame_from_esp32(u1_queue[u1_q_tail]);
      u1_q_tail = (uint8_t)((u1_q_tail + 1U) % RX_QUEUE_LEN);
    }
    update_ld2_led();
    NexDeskLedContext lctx = {
      .metric_percent = current_bar_metric(),
      .vu_level       = vu_level,
      .vu_peak        = vu_peak,
      .vu_beat_count  = vu_beat_count,
      .vu_beat_type   = vu_beat_type,
      .vu_last_rx_ms  = vu_last_rx_ms,
      .temp_c         = tel_temp_c,
      .bat_pct        = tel_bat_pct,
      .bat_charging   = tel_bat_chg,
      .pomo_running   = pomo_running,
      .pomo_rem_sec   = pomo_rem_sec,
      .pomo_tot_sec   = pomo_tot_sec
    };
    NexDesk_LED_Render(&led_state, &lctx);
    NexDesk_DFPlayer_Tick();
    poll_all_inputs();
  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  /** Configure the main internal regulator output voltage
  */
  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE2);

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSI;
  RCC_OscInitStruct.HSIState = RCC_HSI_ON;
  RCC_OscInitStruct.HSICalibrationValue = RCC_HSICALIBRATION_DEFAULT;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSI;
  RCC_OscInitStruct.PLL.PLLM = 16;
  RCC_OscInitStruct.PLL.PLLN = 336;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV4;
  RCC_OscInitStruct.PLL.PLLQ = 7;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  /** Initializes the CPU, AHB and APB buses clocks
  */
  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_2) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */

/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  /* User can add his own implementation to report the HAL error return state */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}
#ifdef USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* User can add his own implementation to report the file name and line number,
     ex: printf("Wrong parameters value: file %s on line %d\r\n", file, line) */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */
