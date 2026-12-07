/**
 * @file    nexdesk_hw.c
 * @brief   Self-contained STM32F401RE drivers (zero dependency on HAL_TIM):
 *          - TIM1 + DMA2_Stream5 (Ch6 TIM1_UP) -> PA8 (D7) WS2812B 800 kHz
 *            18 RGB effects including 3 Music Visualizers (~40 FPS smooth render)
 *          - USART6 (HAL_UART) -> PC6 (TX) / PC7 (RX) DFPlayer Mini 9600 bps + dynamic queue
 *          - TIM3 Hardware Encoder Mode -> PA6 (D12) / PA7 (D11) EC11
 *          - GPIO Input Pull-up -> PB6 (D10 ENC_SW), PC0 (A5 BTN1)
 */
#include "nexdesk_hw.h"
#include <string.h>

/* ==================== WS2812B (TIM1 + DMA2_Stream5) ==================== */
/* SYSCLK = APB2 Timer Clock = 84 MHz -> ARR = 104 -> 84MHz / 105 = 800 kHz
 * Tighter T0H (24 ticks = 0.286 us) prevents WS2812B-V5/clone bars in parallel
 * from misreading 0-bits as 1-bits (which washes colors out to white). */
#define WS_TIM_ARR     104U
#define WS_BIT_0       24U   /* ~0.286 us */
#define WS_BIT_1       62U   /* ~0.738 us */
#define WS_LEAD_ZEROS  2U
#define WS_TRAIL_ZEROS 56U   /* ~70 us reset pulse (> 50 us) */
#define WS_BUF_LEN     (WS_LEAD_ZEROS + (NEXDESK_LED_COUNT * 24U) + WS_TRAIL_ZEROS)

static uint16_t ws_pwm_buf[WS_BUF_LEN];
static uint8_t  ws_rgb[NEXDESK_LED_COUNT][3];
static uint32_t ws_last_render_ms = 0;
static uint32_t ws_flash_until_ms = 0;
static uint8_t  ws_flash_color[3] = {0, 0, 0};

/* State for Fire, Sparkle & 100 FPS Music Physics */
static uint32_t prng_state = 0xA511E9B3U;
static uint8_t  sparkle_lv[NEXDESK_LED_COUNT];
static int16_t  vu_smooth_x10 = 0;   /* 0..1000 smooth interpolated bar height */
static int16_t  vu_peak_x10   = 0;   /* 0..1000 smooth gravity peak dot */
static uint8_t  vu_peak_hang  = 0U;
static uint32_t vu_last_beat_seen = 0U;
static uint8_t  vu_beat_hue   = 0U;
static uint8_t  vu_beat_flash = 0U;
static int16_t  bc_pos_x100   = 0;   /* 0..800 smooth sweep for BUM-UP / CHAT-DOWN */
static int8_t   bc_dir        = 0;   /* +1 = BUM (UP), -1 = CHAT (DOWN), 0 = idle */
static uint32_t bc_last_hit_ms = 0U;

/* 32-step smooth breathing curve (20..255) */
static const uint8_t BREATHE_LUT[32] = {
   24,  30,  42,  58,  78, 102, 128, 156,
  182, 206, 226, 240, 250, 255, 255, 250,
  240, 226, 206, 182, 156, 128, 102,  78,
   58,  42,  30,  24,  20,  20,  20,  22
};

/* ==================== DFPlayer Mini (USART6) ==================== */
static UART_HandleTypeDef huart6;
static uint8_t  df_current_vol = 255U;
static uint16_t df_queue[10];
static uint8_t  df_q_len = 0U;
static uint8_t  df_q_idx = 0U;
static uint32_t df_next_play_ms = 0U;

/* ==================== EC11 Encoder (TIM3) ==================== */
static uint16_t enc_last_cnt = 0;
static int16_t  enc_accum = 0;

/* -------------------- Internal WS2812B Helpers -------------------- */
static uint8_t fast_rand8(void)
{
  uint32_t x = prng_state;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  prng_state = x;
  return (uint8_t)(x & 0xFFU);
}

static void ws2812_hw_init(void)
{
  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_TIM1_CLK_ENABLE();
  __HAL_RCC_DMA2_CLK_ENABLE();

  /* PA8 (Arduino D7) -> AF1 TIM1_CH1 */
  GPIO_InitTypeDef gi = {0};
  gi.Pin       = GPIO_PIN_8;
  gi.Mode      = GPIO_MODE_AF_PP;
  gi.Pull      = GPIO_NOPULL;
  gi.Speed     = GPIO_SPEED_FREQ_VERY_HIGH;
  gi.Alternate = GPIO_AF1_TIM1;
  HAL_GPIO_Init(GPIOA, &gi);

  /* Configure TIM1 CH1 PWM Mode 1 @ 800 kHz */
  TIM1->CR1   = 0;
  TIM1->PSC   = 0;
  TIM1->ARR   = WS_TIM_ARR;
  TIM1->RCR   = 0;
  TIM1->CCR1  = 0;
  TIM1->CCMR1 = (6U << TIM_CCMR1_OC1M_Pos) | TIM_CCMR1_OC1PE;
  TIM1->CCER  = TIM_CCER_CC1E;
  TIM1->BDTR  = TIM_BDTR_MOE;
  TIM1->CR1   = TIM_CR1_ARPE;
  TIM1->EGR   = TIM_EGR_UG;
  TIM1->SR    = 0;

  memset(ws_pwm_buf, 0, sizeof(ws_pwm_buf));
  memset(sparkle_lv, 0, sizeof(sparkle_lv));
}

static void ws2812_show(void)
{
  uint16_t pos = 0;
  for (uint16_t i = 0; i < WS_LEAD_ZEROS; i++)
  {
    ws_pwm_buf[pos++] = 0;
  }

  for (uint8_t led = 0; led < NEXDESK_LED_COUNT; led++)
  {
    uint8_t grb[3] = { ws_rgb[led][1], ws_rgb[led][0], ws_rgb[led][2] };
    for (uint8_t c = 0; c < 3U; c++)
    {
      uint8_t val = grb[c];
      for (int8_t bit = 7; bit >= 0; bit--)
      {
        ws_pwm_buf[pos++] = (val & (1U << bit)) ? WS_BIT_1 : WS_BIT_0;
      }
    }
  }

  while (pos < WS_BUF_LEN)
  {
    ws_pwm_buf[pos++] = 0;
  }

  TIM1->CR1 &= ~TIM_CR1_CEN;
  TIM1->DIER &= ~TIM_DIER_UDE;
  DMA2_Stream5->CR &= ~DMA_SxCR_EN;
  uint32_t guard = 20000U;
  while ((DMA2_Stream5->CR & DMA_SxCR_EN) && guard--) {}

  DMA2->HIFCR = DMA_HIFCR_CTCIF5 | DMA_HIFCR_CHTIF5 | DMA_HIFCR_CTEIF5 |
                DMA_HIFCR_CDMEIF5 | DMA_HIFCR_CFEIF5;

  DMA2_Stream5->PAR  = (uint32_t)&TIM1->CCR1;
  DMA2_Stream5->M0AR = (uint32_t)ws_pwm_buf;
  DMA2_Stream5->NDTR = WS_BUF_LEN;
  DMA2_Stream5->FCR  = 0;
  DMA2_Stream5->CR   = (6U << DMA_SxCR_CHSEL_Pos) |
                       (1U << DMA_SxCR_MSIZE_Pos) |
                       (1U << DMA_SxCR_PSIZE_Pos) |
                       DMA_SxCR_MINC |
                       (1U << DMA_SxCR_DIR_Pos);

  TIM1->CCR1 = 0;
  TIM1->CNT  = 0;
  TIM1->EGR  = TIM_EGR_UG;
  TIM1->SR   = 0;

  DMA2_Stream5->CR |= DMA_SxCR_EN;
  TIM1->DIER |= TIM_DIER_UDE;
  TIM1->CR1  |= TIM_CR1_CEN;

  guard = 200000U;
  while (!(DMA2->HISR & DMA_HISR_TCIF5) && guard--) {}

  TIM1->DIER &= ~TIM_DIER_UDE;
  TIM1->CCR1  = 0;
  for (volatile uint16_t d = 0; d < 200U; d++) {}
  TIM1->CR1 &= ~TIM_CR1_CEN;
  DMA2_Stream5->CR &= ~DMA_SxCR_EN;
}

static void wheel_rgb(uint8_t pos, uint8_t *r, uint8_t *g, uint8_t *b)
{
  if (pos < 85U)
  {
    *r = (uint8_t)(255U - pos * 3U);
    *g = (uint8_t)(pos * 3U);
    *b = 0U;
  }
  else if (pos < 170U)
  {
    pos -= 85U;
    *r = 0U;
    *g = (uint8_t)(255U - pos * 3U);
    *b = (uint8_t)(pos * 3U);
  }
  else
  {
    pos -= 170U;
    *r = (uint8_t)(pos * 3U);
    *g = 0U;
    *b = (uint8_t)(255U - pos * 3U);
  }
}

static uint8_t scale8(uint8_t v, uint8_t br_pct)
{
  return (uint8_t)(((uint16_t)v * (uint16_t)br_pct) / 100U);
}

static void set_px_scaled(uint8_t idx, uint8_t r, uint8_t g, uint8_t b, uint8_t br)
{
  if (idx >= NEXDESK_LED_COUNT) return;
  ws_rgb[idx][0] = scale8(r, br);
  ws_rgb[idx][1] = scale8(g, br);
  ws_rgb[idx][2] = scale8(b, br);
}

static uint8_t lerp8(uint8_t a, uint8_t b, uint8_t t, uint8_t tmax)
{
  if (tmax == 0U) return a;
  if (t >= tmax) return b;
  return (uint8_t)(a + (((int16_t)b - (int16_t)a) * (int16_t)t) / (int16_t)tmax);
}

/* -------------------- Internal DFPlayer Helpers -------------------- */
static void dfplayer_send_cmd(uint8_t cmd, uint16_t param)
{
  uint8_t pkt[10];
  pkt[0] = 0x7EU;
  pkt[1] = 0xFFU;
  pkt[2] = 0x06U;
  pkt[3] = cmd;
  pkt[4] = 0x00U;
  pkt[5] = (uint8_t)((param >> 8) & 0xFFU);
  pkt[6] = (uint8_t)(param & 0xFFU);

  uint16_t sum = (uint16_t)(pkt[1] + pkt[2] + pkt[3] + pkt[4] + pkt[5] + pkt[6]);
  uint16_t cs  = (uint16_t)(0U - sum);
  pkt[7] = (uint8_t)((cs >> 8) & 0xFFU);
  pkt[8] = (uint8_t)(cs & 0xFFU);
  pkt[9] = 0xEFU;

  HAL_UART_Transmit(&huart6, pkt, 10U, 100U);
}

static void dfplayer_hw_init(void)
{
  __HAL_RCC_USART6_CLK_ENABLE();
  __HAL_RCC_GPIOC_CLK_ENABLE();

  GPIO_InitTypeDef gi = {0};
  gi.Pin       = GPIO_PIN_6 | GPIO_PIN_7;
  gi.Mode      = GPIO_MODE_AF_PP;
  gi.Pull      = GPIO_PULLUP;
  gi.Speed     = GPIO_SPEED_FREQ_VERY_HIGH;
  gi.Alternate = GPIO_AF8_USART6;
  HAL_GPIO_Init(GPIOC, &gi);

  huart6.Instance          = USART6;
  huart6.Init.BaudRate     = 9600U;
  huart6.Init.WordLength   = UART_WORDLENGTH_8B;
  huart6.Init.StopBits     = UART_STOPBITS_1;
  huart6.Init.Parity       = UART_PARITY_NONE;
  huart6.Init.Mode         = UART_MODE_TX_RX;
  huart6.Init.HwFlowCtl    = UART_HWCONTROL_NONE;
  huart6.Init.OverSampling = UART_OVERSAMPLING_16;
  HAL_UART_Init(&huart6);

  HAL_Delay(450U);
  dfplayer_send_cmd(0x09U, 0x0002U); /* Select TF card */
  HAL_Delay(150U);
  NexDesk_DFPlayer_SetVolume(18U);
  HAL_Delay(50U);
}

/* -------------------- Internal Encoder & Button Helpers -------------------- */
static void encoder_and_buttons_hw_init(void)
{
  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_GPIOB_CLK_ENABLE();
  __HAL_RCC_GPIOC_CLK_ENABLE();
  __HAL_RCC_TIM3_CLK_ENABLE();

  GPIO_InitTypeDef gi = {0};
  gi.Pin       = GPIO_PIN_6 | GPIO_PIN_7;
  gi.Mode      = GPIO_MODE_AF_PP;
  gi.Pull      = GPIO_PULLUP;
  gi.Speed     = GPIO_SPEED_FREQ_LOW;
  gi.Alternate = GPIO_AF2_TIM3;
  HAL_GPIO_Init(GPIOA, &gi);

  TIM3->CR1   = 0;
  TIM3->PSC   = 0;
  TIM3->ARR   = 0xFFFFU;
  TIM3->CCMR1 = (1U << TIM_CCMR1_CC1S_Pos) |
                (1U << TIM_CCMR1_CC2S_Pos) |
                (0xAU << TIM_CCMR1_IC1F_Pos) |
                (0xAU << TIM_CCMR1_IC2F_Pos);
  TIM3->CCER  = TIM_CCER_CC1E | TIM_CCER_CC2E;
  TIM3->SMCR  = (3U << TIM_SMCR_SMS_Pos);
  TIM3->CNT   = 0;
  TIM3->CR1  |= TIM_CR1_CEN;
  enc_last_cnt = (uint16_t)TIM3->CNT;
  enc_accum    = 0;

  gi.Pin       = GPIO_PIN_6;
  gi.Mode      = GPIO_MODE_INPUT;
  gi.Pull      = GPIO_PULLUP;
  gi.Alternate = 0;
  HAL_GPIO_Init(GPIOB, &gi);

  gi.Pin       = GPIO_PIN_0;
  gi.Mode      = GPIO_MODE_INPUT;
  gi.Pull      = GPIO_PULLUP;
  gi.Alternate = 0;
  HAL_GPIO_Init(GPIOC, &gi);
}

/* ==================== Public API ==================== */
void NexDesk_HW_Init(void)
{
  ws2812_hw_init();
  encoder_and_buttons_hw_init();

  /* Pure R -> G -> B boot check (0.35s each) to verify crisp WS2812B color output */
  const uint8_t boot_colors[3][3] = {
    { 55U,  0U,  0U },
    {  0U, 55U,  0U },
    {  0U,  0U, 55U }
  };
  for (uint8_t c = 0; c < 3U; c++)
  {
    for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
    {
      ws_rgb[i][0] = boot_colors[c][0];
      ws_rgb[i][1] = boot_colors[c][1];
      ws_rgb[i][2] = boot_colors[c][2];
    }
    ws2812_show();
    HAL_Delay(350U);
  }
  memset(ws_rgb, 0, sizeof(ws_rgb));
  ws2812_show();

  dfplayer_hw_init();
}

void NexDesk_LED_FlashFeedback(uint8_t r, uint8_t g, uint8_t b)
{
  ws_flash_color[0] = r;
  ws_flash_color[1] = g;
  ws_flash_color[2] = b;
  ws_flash_until_ms = HAL_GetTick() + 140U;
}

void NexDesk_LED_Render(const NexDeskLedState *st, const NexDeskLedContext *ctx)
{
  uint32_t now = HAL_GetTick();
  uint8_t is_music = (st->mode == LED_MODE_MUSIC_BUMCHAT ||
                      st->mode == LED_MODE_MUSIC_VU ||
                      st->mode == LED_MODE_MUSIC_CENTER ||
                      st->mode == LED_MODE_MUSIC_RAINBOW) ? 1U : 0U;
  /* 100 FPS (10ms) for ultra-smooth Bass/Kick interpolation; 40 FPS (25ms) otherwise */
  uint32_t frame_ms = is_music ? 10U : 25U;
  if ((now - ws_last_render_ms) < frame_ms)
  {
    return;
  }
  ws_last_render_ms = now;
  memset(ws_rgb, 0, sizeof(ws_rgb));

  /* Short tactile flash on button press */
  if (now < ws_flash_until_ms)
  {
    for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
    {
      set_px_scaled(i, ws_flash_color[0], ws_flash_color[1], ws_flash_color[2], 22U);
    }
    ws2812_show();
    return;
  }

  uint8_t br = st->brightness;
  if (br > NEXDESK_MAX_LED_BR) br = NEXDESK_MAX_LED_BR;

  if (st->mode == LED_MODE_OFF || br == 0U)
  {
    ws2812_show();
    return;
  }

  uint8_t spd = st->speed;
  if (spd < 1U) spd = 1U;
  if (spd > 5U) spd = 5U;

  /* ==================== 1. MUSIC VISUALIZERS (100 FPS BASS/KICK) ==================== */
  if (is_music)
  {
    int16_t target_x10 = (int16_t)ctx->vu_level * 10;
    if (ctx->vu_last_rx_ms == 0U || (now - ctx->vu_last_rx_ms) > 1500U)
    {
      target_x10 = 0;
    }

    /* Detect fresh drum hit: bt=1 BUM (UP) | bt=2 CHAT (DOWN) — ZERO teleporting! */
    if (ctx->vu_beat_count != vu_last_beat_seen)
    {
      vu_last_beat_seen = ctx->vu_beat_count;
      uint8_t btype = (ctx->vu_beat_type == 2U) ? 2U : 1U;
      bc_last_hit_ms = now;
      if (btype == 1U)
      {
        /* BUM (Kick) -> glide smoothly UP 0 -> 7 (gentle hue drift, NO harsh jump) */
        bc_dir = 1;
        vu_beat_hue = (uint8_t)(vu_beat_hue + 22U);
      }
      else
      {
        /* CHAT (Snare/Clap) -> glide smoothly DOWN 7 -> 0 (NO strobe teleport!) */
        bc_dir = -1;
      }
      vu_beat_flash = 5U;
      if (target_x10 < 720)
      {
        target_x10 = 720;
      }
      if (vu_smooth_x10 < 660)
      {
        vu_smooth_x10 = 660;
      }
    }
    if (vu_beat_flash > 0U) vu_beat_flash--;

    if (st->mode == LED_MODE_MUSIC_BUMCHAT)
    {
      /* Eye-friendly silky glide: BUM runs UP (0->7) | CHAT runs DOWN (7->0)
       * Softened brightness (~72% cap) + quadratic sub-pixel gamma -> ZERO glare! */
      uint8_t soft_br = (uint8_t)(((uint16_t)br * 72U) / 100U);
      if (soft_br < 3U && br > 0U) soft_br = br;

      /* spd=3 -> 35/10ms (~230ms calm silky sweep, never frantic strobing) */
      int16_t vel = (int16_t)(14 + (int16_t)spd * 7);
      uint8_t timed_out = (ctx->vu_last_rx_ms == 0U ||
                           (now - ctx->vu_last_rx_ms) > 1600U ||
                           (now - bc_last_hit_ms) > 2600U) ? 1U : 0U;
      if (timed_out)
      {
        bc_dir = 0;
        bc_pos_x100 = (bc_pos_x100 > 10) ? (bc_pos_x100 - 10) : 0;
      }
      else if (bc_dir > 0)
      {
        bc_pos_x100 += vel;
        if (bc_pos_x100 > 800) bc_pos_x100 = 800;
      }
      else if (bc_dir < 0)
      {
        bc_pos_x100 -= vel;
        if (bc_pos_x100 < 0) bc_pos_x100 = 0;
      }

      if (bc_pos_x100 > 12)
      {
        /* Smooth warm/neon palette going UP; calm complementary cool palette going DOWN */
        uint8_t base_hue = (bc_dir >= 0) ? vu_beat_hue : (uint8_t)(vu_beat_hue + 110U);
        for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
        {
          int16_t lo = (int16_t)i * 100;
          if (bc_pos_x100 > lo)
          {
            int16_t rem = bc_pos_x100 - lo;
            if (rem > 100) rem = 100;
            /* Perceptual quadratic fade-in/out on leading pixel (velvety smooth!) */
            uint16_t gamma_rem = (uint16_t)((rem * rem) / 100);
            uint8_t px_br = (uint8_t)(((uint32_t)soft_br * gamma_rem) / 100U);
            uint8_t rr, gg, bb;
            wheel_rgb((uint8_t)(base_hue + i * 14U), &rr, &gg, &bb);
            if (px_br > 0U) set_px_scaled(i, rr, gg, bb, px_br);
          }
        }
      }
      else
      {
        /* Calm low-glare breathing dot at bottom waiting for next BUM */
        uint8_t idle_br = (uint8_t)(((uint16_t)soft_br * BREATHE_LUT[(now / 110U) & 31U]) / 520U);
        if (idle_br < 2U) idle_br = 2U;
        uint8_t rr, gg, bb;
        wheel_rgb(vu_beat_hue, &rr, &gg, &bb);
        set_px_scaled(0U, rr, gg, bb, idle_br);
      }
      ws2812_show();
      return;
    }

    /* 100 FPS fixed-point physics: instant snap-up on drum hit, silky exponential glide down */
    if (target_x10 > vu_smooth_x10)
    {
      int16_t diff = target_x10 - vu_smooth_x10;
      int16_t step = (diff * 3) / 4;
      if (step < 30) step = diff;
      vu_smooth_x10 += step;
    }
    else if (vu_smooth_x10 > target_x10)
    {
      int16_t diff = vu_smooth_x10 - target_x10;
      int16_t step = diff / 5;
      if (step < 16) step = (diff < 16) ? diff : 16;
      vu_smooth_x10 -= step;
    }
    if (vu_smooth_x10 < 0) vu_smooth_x10 = 0;
    if (vu_smooth_x10 > 1000) vu_smooth_x10 = 1000;

    /* Smooth gravity Peak Hold dot */
    if (vu_smooth_x10 >= vu_peak_x10)
    {
      vu_peak_x10 = vu_smooth_x10;
      vu_peak_hang = 12U; /* 120ms hang at peak before falling */
    }
    else if (vu_peak_hang > 0U)
    {
      vu_peak_hang--;
    }
    else
    {
      vu_peak_x10 = (vu_peak_x10 > 8) ? (vu_peak_x10 - 8) : 0;
    }

    if (st->mode == LED_MODE_MUSIC_VU)
    {
      /* VU Meter 0..7: sub-pixel smooth Green -> Yellow -> Red + silky Peak Hold dot */
      static const uint8_t VU_PAL[8][3] = {
        {   0, 255,  50 }, {  45, 255,   0 }, { 130, 255,   0 }, { 220, 230,   0 },
        { 255, 185,   0 }, { 255, 100,   0 }, { 255,  35,   0 }, { 255,   0,   0 }
      };
      /* 8 LEDs cover 0..1000 -> 125 units per LED for continuous sub-pixel dimming */
      for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
      {
        int16_t lo = (int16_t)i * 125;
        if (vu_smooth_x10 > lo)
        {
          int16_t rem = vu_smooth_x10 - lo;
          if (rem > 125) rem = 125;
          uint8_t px_br = (uint8_t)(((uint32_t)br * (uint32_t)rem) / 125U);
          if (px_br > 0U) set_px_scaled(i, VU_PAL[i][0], VU_PAL[i][1], VU_PAL[i][2], px_br);
        }
      }
      if (vu_peak_x10 > 50)
      {
        uint8_t pk_idx = (uint8_t)((vu_peak_x10 * (NEXDESK_LED_COUNT - 1)) / 1000);
        if (pk_idx >= NEXDESK_LED_COUNT) pk_idx = NEXDESK_LED_COUNT - 1U;
        uint8_t pk_br = (vu_beat_flash > 0U) ? br : (uint8_t)((br * 85U) / 100U);
        set_px_scaled(pk_idx, 255U, 255U, 255U, pk_br);
      }
      else if (vu_smooth_x10 < 15)
      {
        uint8_t idle_br = (uint8_t)(((uint16_t)br * BREATHE_LUT[(now / 90U) & 31U]) / 450U);
        if (idle_br < 2U) idle_br = 2U;
        set_px_scaled(0U, 0U, 200U, 255U, idle_br);
      }
    }
    else if (st->mode == LED_MODE_MUSIC_CENTER)
    {
      /* Center Bass: 4 symmetric rings (#3/#4 outward to #0/#7) + vivid beat color leap */
      uint8_t c_hue = (uint8_t)((vu_beat_hue + (now / 110U)) & 0xFFU);
      for (uint8_t ring = 0; ring < 4U; ring++)
      {
        int16_t lo = (int16_t)ring * 250; /* 4 rings across 0..1000 */
        if (vu_smooth_x10 > lo)
        {
          int16_t rem = vu_smooth_x10 - lo;
          if (rem > 250) rem = 250;
          uint8_t px_br = (uint8_t)(((uint32_t)br * (uint32_t)rem) / 250U);
          uint8_t rr, gg, bb;
          wheel_rgb((uint8_t)(c_hue + ring * 26U), &rr, &gg, &bb);
          if (px_br > 0U)
          {
            set_px_scaled((uint8_t)(3U - ring), rr, gg, bb, px_br);
            set_px_scaled((uint8_t)(4U + ring), rr, gg, bb, px_br);
          }
        }
      }
      if (vu_smooth_x10 < 15)
      {
        uint8_t idle_br = (uint8_t)(((uint16_t)br * BREATHE_LUT[(now / 90U) & 31U]) / 450U);
        if (idle_br < 2U) idle_br = 2U;
        uint8_t rr, gg, bb;
        wheel_rgb(c_hue, &rr, &gg, &bb);
        set_px_scaled(3U, rr, gg, bb, idle_br);
        set_px_scaled(4U, rr, gg, bb, idle_br);
      }
    }
    else
    {
      /* Rainbow Beat: silky height + hue leaps on kick drum hit + peak dot */
      uint8_t base = (uint8_t)((((now * spd) / 65U) + vu_beat_hue) & 0xFFU);
      for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
      {
        int16_t lo = (int16_t)i * 125;
        if (vu_smooth_x10 > lo)
        {
          int16_t rem = vu_smooth_x10 - lo;
          if (rem > 125) rem = 125;
          uint8_t px_br = (uint8_t)(((uint32_t)br * (uint32_t)rem) / 125U);
          uint8_t rr, gg, bb;
          wheel_rgb((uint8_t)(base + i * 28U), &rr, &gg, &bb);
          if (px_br > 0U) set_px_scaled(i, rr, gg, bb, px_br);
        }
      }
      if (vu_peak_x10 > 50)
      {
        uint8_t pk_idx = (uint8_t)((vu_peak_x10 * (NEXDESK_LED_COUNT - 1)) / 1000);
        if (pk_idx >= NEXDESK_LED_COUNT) pk_idx = NEXDESK_LED_COUNT - 1U;
        set_px_scaled(pk_idx, 255U, 255U, 255U, br);
      }
      else if (vu_smooth_x10 < 15)
      {
        uint8_t rr, gg, bb;
        wheel_rgb(base, &rr, &gg, &bb);
        set_px_scaled(0U, rr, gg, bb, (br > 5U) ? 4U : 2U);
      }
    }
    ws2812_show();
    return;
  }

  /* ==================== 2. SMART DATA-DRIVEN MODES ==================== */
  if (st->mode == LED_MODE_THERMAL)
  {
    /* Thermal Gradient: <50C Cyan/Green -> 50-70C Yellow -> 70-82C Orange -> >82C Red Blink */
    uint8_t t = ctx->temp_c;
    uint8_t r = 0, g = 220, b = 120;
    uint8_t eff_br = br;
    if (t < 45U)
    {
      r = 0U; g = 180U; b = 255U; /* Cool cyan */
    }
    else if (t < 55U)
    {
      uint8_t k = (uint8_t)(t - 45U);
      r = lerp8(0U, 40U, k, 10U);
      g = lerp8(180U, 255U, k, 10U);
      b = lerp8(255U, 40U, k, 10U);
    }
    else if (t < 70U)
    {
      uint8_t k = (uint8_t)(t - 55U);
      r = lerp8(40U, 255U, k, 15U);
      g = lerp8(255U, 200U, k, 15U);
      b = lerp8(40U, 0U, k, 15U);
    }
    else if (t <= 82U)
    {
      uint8_t k = (uint8_t)(t - 70U);
      r = 255U;
      g = lerp8(200U, 50U, k, 12U);
      b = 0U;
    }
    else
    {
      r = 255U; g = 0U; b = 0U;
      eff_br = ((now / 180U) & 1U) ? br : 0U; /* Critical overheat blink */
    }
    for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
    {
      set_px_scaled(i, r, g, b, eff_br);
    }
    ws2812_show();
    return;
  }

  if (st->mode == LED_MODE_CHARGE_WAVE)
  {
    /* Battery Charging Wave: solid LEDs for %, top next LED breathes if charging */
    uint8_t pct = (ctx->bat_pct > 100U) ? 100U : ctx->bat_pct;
    uint8_t solid_cnt = (uint8_t)((pct * NEXDESK_LED_COUNT) / 100U);
    uint8_t r = 34U, g = 225U, b = 94U; /* Green > 50% */
    if (pct < 20U)      { r = 255U; g = 30U;  b = 0U; }
    else if (pct < 50U) { r = 255U; g = 180U; b = 0U; }

    for (uint8_t i = 0; i < solid_cnt && i < NEXDESK_LED_COUNT; i++)
    {
      set_px_scaled(i, r, g, b, br);
    }
    if (ctx->bat_charging && solid_cnt < NEXDESK_LED_COUNT)
    {
      uint8_t pulse = (uint8_t)(((uint16_t)br * BREATHE_LUT[(now / 55U) & 31U]) / 255U);
      set_px_scaled(solid_cnt, 0U, 255U, 150U, pulse);
    }
    else if (!ctx->bat_charging && solid_cnt == 0U)
    {
      uint8_t blink_br = ((now / 250U) & 1U) ? br : 0U;
      set_px_scaled(0U, 255U, 0U, 0U, blink_br);
    }
    ws2812_show();
    return;
  }

  if (st->mode == LED_MODE_POMO_BAR)
  {
    /* Pomodoro Countdown Bar: 8 full LEDs count down to 0; <= 60s left blinks amber */
    uint16_t tot = (ctx->pomo_tot_sec > 0U) ? ctx->pomo_tot_sec : 1500U;
    uint16_t rem = (ctx->pomo_rem_sec <= tot) ? ctx->pomo_rem_sec : tot;
    if (ctx->pomo_running && rem > 0U && rem <= 60U)
    {
      uint8_t blink_br = ((now / 240U) & 1U) ? br : 0U;
      for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
      {
        set_px_scaled(i, 255U, 180U, 0U, blink_br);
      }
    }
    else
    {
      uint8_t rem_leds = (uint8_t)(((uint32_t)rem * NEXDESK_LED_COUNT + (tot - 1U)) / tot);
      if (rem_leds > NEXDESK_LED_COUNT) rem_leds = NEXDESK_LED_COUNT;
      for (uint8_t i = 0; i < rem_leds; i++)
      {
        if (ctx->pomo_running && i == (rem_leds - 1U))
        {
          uint8_t pulse = (uint8_t)(((uint16_t)br * BREATHE_LUT[(now / 50U) & 31U]) / 255U);
          set_px_scaled(i, 56U, 189U, 255U, pulse);
        }
        else
        {
          set_px_scaled(i, 30U, 130U, 255U, br);
        }
      }
    }
    ws2812_show();
    return;
  }

  /* ==================== 3. DECORATIVE & GAMING EFFECTS ==================== */
  uint8_t lit = NEXDESK_LED_COUNT;
  if (st->bar_source != LED_BAR_STATUS)
  {
    uint16_t pct = (ctx->metric_percent > 100U) ? 100U : ctx->metric_percent;
    lit = (uint8_t)((pct * NEXDESK_LED_COUNT + 50U) / 100U);
    if (lit == 0U && pct > 0U) lit = 1U;
  }

  if (st->mode == LED_MODE_RAINBOW)
  {
    uint8_t base = (uint8_t)(((now * spd) / 55U) & 0xFFU);
    for (uint8_t i = 0; i < lit; i++)
    {
      uint8_t rr, gg, bb;
      wheel_rgb((uint8_t)(base + i * 32U), &rr, &gg, &bb);
      set_px_scaled(i, rr, gg, bb, br);
    }
  }
  else if (st->mode == LED_MODE_CHASE)
  {
    uint32_t step_ms = 210U - (uint32_t)spd * 30U; /* 180ms .. 60ms */
    uint8_t active = (uint8_t)((now / step_ms) % NEXDESK_LED_COUNT);
    uint8_t prev1  = (active == 0U) ? (NEXDESK_LED_COUNT - 1U) : (active - 1U);
    uint8_t prev2  = (prev1  == 0U) ? (NEXDESK_LED_COUNT - 1U) : (prev1  - 1U);
    set_px_scaled(active, st->r, st->g, st->b, br);
    set_px_scaled(prev1,  st->r, st->g, st->b, (uint8_t)(br / 3U));
    set_px_scaled(prev2,  st->r, st->g, st->b, (uint8_t)(br / 8U));
  }
  else if (st->mode == LED_MODE_KNIGHT)
  {
    /* Back-and-forth comet scanner (0..7..0) with fading trail */
    uint32_t step_ms = 175U - (uint32_t)spd * 25U;
    uint8_t cycle = (uint8_t)((now / step_ms) % 14U);
    uint8_t head  = (cycle < 8U) ? cycle : (uint8_t)(14U - cycle);
    int8_t  dir   = (cycle < 8U) ? 1 : -1;
    set_px_scaled(head, st->r, st->g, st->b, br);
    int8_t t1 = (int8_t)head - dir;
    int8_t t2 = (int8_t)head - (dir * 2);
    if (t1 >= 0 && t1 < (int8_t)NEXDESK_LED_COUNT) set_px_scaled((uint8_t)t1, st->r, st->g, st->b, (uint8_t)(br / 3U));
    if (t2 >= 0 && t2 < (int8_t)NEXDESK_LED_COUNT) set_px_scaled((uint8_t)t2, st->r, st->g, st->b, (uint8_t)(br / 8U));
  }
  else if (st->mode == LED_MODE_FIRE)
  {
    /* Warm fireplace flicker (red base -> orange mid -> golden tip) */
    for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
    {
      uint8_t flick = (uint8_t)(140U + (fast_rand8() % 115U));
      uint8_t heat  = (uint8_t)(255U - i * 24U);
      uint8_t r = (uint8_t)(((uint16_t)255U * flick) / 255U);
      uint8_t g = (uint8_t)(((uint16_t)(heat / 2U) * flick) / 255U);
      uint8_t b = (i >= 6U && (fast_rand8() > 210U)) ? 25U : 0U;
      set_px_scaled(i, r, g, b, br);
    }
  }
  else if (st->mode == LED_MODE_OCEAN)
  {
    /* Gentle rolling deep-blue <-> turquoise <-> cyan wave */
    uint8_t phase = (uint8_t)(((now * spd) / 140U) & 31U);
    for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
    {
      uint8_t w = BREATHE_LUT[(phase + i * 4U) & 31U];
      uint8_t r = 0U;
      uint8_t g = lerp8(25U, 235U, w, 255U);
      uint8_t b = lerp8(140U, 255U, w, 255U);
      set_px_scaled(i, r, g, b, br);
    }
  }
  else if (st->mode == LED_MODE_POLICE)
  {
    /* Red-Blue dual strobe (0..3 Red, 4..7 Blue) */
    uint32_t step_ms = 120U - (uint32_t)spd * 12U;
    uint8_t ph = (uint8_t)((now / step_ms) % 8U);
    if (ph == 0U || ph == 2U)
    {
      for (uint8_t i = 0; i < 4U; i++) set_px_scaled(i, 255U, 0U, 0U, br);
    }
    else if (ph == 4U || ph == 6U)
    {
      for (uint8_t i = 4U; i < 8U; i++) set_px_scaled(i, 0U, 70U, 255U, br);
    }
  }
  else if (st->mode == LED_MODE_SPARKLE)
  {
    /* Soft base glow + random twinkling stars */
    if (fast_rand8() < (uint8_t)(30U + spd * 18U))
    {
      sparkle_lv[fast_rand8() % NEXDESK_LED_COUNT] = 255U;
    }
    for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
    {
      uint8_t s = sparkle_lv[i];
      if (s > 18U) sparkle_lv[i] = (uint8_t)(s - 18U);
      else         sparkle_lv[i] = 0U;
      uint8_t r = lerp8((uint8_t)(st->r / 5U), 255U, s, 255U);
      uint8_t g = lerp8((uint8_t)(st->g / 5U), 255U, s, 255U);
      uint8_t b = lerp8((uint8_t)(st->b / 5U), 255U, s, 255U);
      set_px_scaled(i, r, g, b, br);
    }
  }
  else if (st->mode == LED_MODE_CYBER)
  {
    /* Cyberpunk Neon: Magenta (#FF0080) <-> Purple <-> Electric Cyan (#00F0FF) */
    uint8_t phase = (uint8_t)(((now * spd) / 110U) & 31U);
    for (uint8_t i = 0; i < NEXDESK_LED_COUNT; i++)
    {
      uint8_t w = BREATHE_LUT[(phase + i * 4U) & 31U];
      uint8_t r = lerp8(0U,   255U, w, 255U);
      uint8_t g = lerp8(230U,  10U, w, 255U);
      uint8_t b = lerp8(255U, 150U, w, 255U);
      set_px_scaled(i, r, g, b, br);
    }
  }
  else
  {
    /* Solid / Blink / Breathe / Dim */
    uint8_t eff_br = br;
    if (st->mode == LED_MODE_BLINK)
    {
      uint32_t half_ms = 340U - (uint32_t)spd * 45U;
      eff_br = ((now / half_ms) & 1U) ? br : 0U;
    }
    else if (st->mode == LED_MODE_BREATHE)
    {
      uint32_t step_ms = 110U - (uint32_t)spd * 14U;
      uint8_t idx = (uint8_t)((now / step_ms) & 31U);
      eff_br = (uint8_t)(((uint16_t)br * BREATHE_LUT[idx]) / 255U);
    }
    else if (st->mode == LED_MODE_DIM)
    {
      eff_br = (uint8_t)((br * 4U) / 10U);
      if (eff_br < 3U) eff_br = 3U;
    }

    for (uint8_t i = 0; i < lit; i++)
    {
      set_px_scaled(i, st->r, st->g, st->b, eff_br);
    }
  }

  ws2812_show();
}

void NexDesk_DFPlayer_SetVolume(uint8_t volume)
{
  if (volume > NEXDESK_MAX_DF_VOL) volume = NEXDESK_MAX_DF_VOL;
  if (volume == df_current_vol) return;
  df_current_vol = volume;
  dfplayer_send_cmd(0x06U, (uint16_t)volume);
}

void NexDesk_DFPlayer_PlayTrack(uint16_t track_id)
{
  if (track_id == 0U) return;
  dfplayer_send_cmd(0x12U, track_id);
}

void NexDesk_DFPlayer_QueueTracks(const uint16_t *tracks, uint8_t count)
{
  if (tracks == NULL || count == 0U) return;
  if (count > 10U) count = 10U;
  for (uint8_t i = 0; i < count; i++) df_queue[i] = tracks[i];
  df_q_len = count;
  df_q_idx = 0U;
  df_next_play_ms = HAL_GetTick();
}

void NexDesk_DFPlayer_Tick(void)
{
  if (df_q_idx >= df_q_len) return;
  uint32_t now = HAL_GetTick();
  if ((int32_t)(now - df_next_play_ms) < 0) return;
  uint16_t tid = df_queue[df_q_idx++];
  NexDesk_DFPlayer_PlayTrack(tid);
  uint32_t gap = (tid >= 200U) ? 1550U : 850U;
  df_next_play_ms = now + gap;
}

int8_t NexDesk_Encoder_ReadSteps(void)
{
  uint16_t cur   = (uint16_t)TIM3->CNT;
  int16_t  delta = (int16_t)(cur - enc_last_cnt);
  enc_last_cnt   = cur;

  enc_accum += delta;
  int8_t steps = 0;
  while (enc_accum >= 2)  { enc_accum -= 2; steps++; }
  while (enc_accum <= -2) { enc_accum += 2; steps--; }
  return steps;
}

uint8_t NexDesk_Encoder_BtnPressed(void)
{
  return (HAL_GPIO_ReadPin(GPIOB, GPIO_PIN_6) == GPIO_PIN_RESET) ? 1U : 0U;
}

uint8_t NexDesk_Btn1_Pressed(void)
{
  return (HAL_GPIO_ReadPin(GPIOC, GPIO_PIN_0) == GPIO_PIN_RESET) ? 1U : 0U;
}
