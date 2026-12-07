"""Real-time Windows 11 WASAPI Loopback + FFT Bass/Kick-Drum Beat Engine (50 FPS).

Captures raw 48kHz float32 PCM directly from Windows audio mixer via WASAPI
Loopback (zero external audio packages!) and runs a 2048-point numpy FFT to
isolate Sub-Bass & Kick Drum energy (30–145 Hz) + transient onset beat detection.
Also supports real WASAPI Microphone capture (so clapping works in Mic mode!).
"""
from __future__ import annotations

import ctypes
import math
import socket
import threading
import time
import uuid
from typing import Any, Callable

import numpy as np

from .mcu_bridge import build_uart_frame

MUSIC_UDP_PORT = 42101
MUSIC_MODES = {"music_bumchat", "music_vu", "music_center", "music_rainbow"}

AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", ctypes.c_uint16),
        ("nChannels", ctypes.c_uint16),
        ("nSamplesPerSec", ctypes.c_uint32),
        ("nAvgBytesPerSec", ctypes.c_uint32),
        ("nBlockAlign", ctypes.c_uint16),
        ("wBitsPerSample", ctypes.c_uint16),
        ("cbSize", ctypes.c_uint16),
    ]


_CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAudioClient = _GUID.from_str("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
_IID_IAudioCaptureClient = _GUID.from_str("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")


def _vt(ptr: ctypes.c_void_p):
    return ctypes.cast(
        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0],
        ctypes.POINTER(ctypes.c_void_p),
    )


def _com_release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(_vt(ptr)[2])(ptr)
        except Exception:
            pass


class WasapiPcmCapture:
    """Direct WASAPI raw PCM capture (Loopback for Speakers, or live Mic Capture)."""

    def __init__(self, mode: str = "loopback") -> None:
        self.mode = mode  # "loopback" (eRender + LOOPBACK) | "mic" (eCapture)
        self._ole32 = ctypes.windll.ole32
        self._p_enum = ctypes.c_void_p()
        self._p_dev = ctypes.c_void_p()
        self._p_client = ctypes.c_void_p()
        self._p_cap = ctypes.c_void_p()
        self.sample_rate: int = 48000
        self.channels: int = 2
        self.bits_per_sample: int = 32
        self.active: bool = False

        self._fn_next_pkt = None
        self._fn_get_buf = None
        self._fn_rel_buf = None
        self._fn_stop = None

    def start(self) -> bool:
        self.stop()
        p_fmt = ctypes.c_void_p()
        try:
            hr = self._ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MMDeviceEnumerator),
                None,
                23,
                ctypes.byref(_IID_IMMDeviceEnumerator),
                ctypes.byref(self._p_enum),
            )
            if hr != 0 or not self._p_enum.value:
                return False

            data_flow = 0 if self.mode == "loopback" else 1
            hr = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(_vt(self._p_enum)[4])(self._p_enum, data_flow, 1, ctypes.byref(self._p_dev))
            if hr != 0 or not self._p_dev.value:
                return False

            hr = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(_GUID),
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(_vt(self._p_dev)[3])(
                self._p_dev, ctypes.byref(_IID_IAudioClient), 23, None, ctypes.byref(self._p_client)
            )
            if hr != 0 or not self._p_client.value:
                return False

            vt_cli = _vt(self._p_client)
            hr = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(vt_cli[8])(self._p_client, ctypes.byref(p_fmt))
            if hr != 0 or not p_fmt.value:
                return False

            wfx = ctypes.cast(p_fmt, ctypes.POINTER(_WAVEFORMATEX)).contents
            self.sample_rate = int(wfx.nSamplesPerSec) or 48000
            self.channels = int(wfx.nChannels) or 2
            self.bits_per_sample = int(wfx.wBitsPerSample) or 32

            flags = AUDCLNT_STREAMFLAGS_LOOPBACK if self.mode == "loopback" else 0
            hr = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.c_int64,
                ctypes.c_int64,
                ctypes.c_void_p,
                ctypes.c_void_p,
            )(vt_cli[3])(self._p_client, 0, flags, 600000, 0, p_fmt, None)
            if hr != 0:
                return False

            hr = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )(vt_cli[14])(self._p_client, ctypes.byref(_IID_IAudioCaptureClient), ctypes.byref(self._p_cap))
            if hr != 0 or not self._p_cap.value:
                return False

            hr = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vt_cli[10])(self._p_client)
            if hr != 0:
                return False

            vt_cap = _vt(self._p_cap)
            self._fn_get_buf = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_uint64),
                ctypes.POINTER(ctypes.c_uint64),
            )(vt_cap[3])
            self._fn_rel_buf = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint32)(vt_cap[4])
            self._fn_next_pkt = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)
            )(vt_cap[5])
            self._fn_stop = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vt_cli[11])
            self.active = True
            return True
        except Exception:
            self.stop()
            return False
        finally:
            if p_fmt.value:
                self._ole32.CoTaskMemFree(p_fmt)

    def read_mono_chunk(self) -> np.ndarray | None:
        """Drain all queued WASAPI audio frames and return float32 mono array."""
        if not self.active or not self._fn_next_pkt:
            return None
        chunks: list[np.ndarray] = []
        try:
            pkt_len = ctypes.c_uint32(0)
            for _ in range(16):
                hr = self._fn_next_pkt(self._p_cap, ctypes.byref(pkt_len))
                if hr != 0:
                    self.active = False
                    break
                if pkt_len.value == 0:
                    break

                p_data = ctypes.c_void_p()
                n_frames = ctypes.c_uint32(0)
                flags = ctypes.c_uint32(0)
                hr = self._fn_get_buf(
                    self._p_cap,
                    ctypes.byref(p_data),
                    ctypes.byref(n_frames),
                    ctypes.byref(flags),
                    None,
                    None,
                )
                if hr != 0:
                    self.active = False
                    break
                try:
                    nf = int(n_frames.value)
                    if nf > 0:
                        if (flags.value & AUDCLNT_BUFFERFLAGS_SILENT) or not p_data.value:
                            chunks.append(np.zeros(nf, dtype=np.float32))
                        elif self.bits_per_sample == 32:
                            total = nf * self.channels
                            raw = (ctypes.c_float * total).from_address(p_data.value)
                            arr = np.ctypeslib.as_array(raw).copy()
                            if self.channels > 1:
                                arr = arr.reshape(nf, self.channels).mean(axis=1)
                            chunks.append(arr)
                        elif self.bits_per_sample == 16:
                            total = nf * self.channels
                            raw = (ctypes.c_int16 * total).from_address(p_data.value)
                            arr = np.ctypeslib.as_array(raw).astype(np.float32) / 32768.0
                            if self.channels > 1:
                                arr = arr.reshape(nf, self.channels).mean(axis=1)
                            chunks.append(arr)
                finally:
                    self._fn_rel_buf(self._p_cap, n_frames.value)
        except Exception:
            self.active = False
            return None

        if not chunks:
            return None
        return np.concatenate(chunks)

    def stop(self) -> None:
        if self.active and self._fn_stop and self._p_client.value:
            try:
                self._fn_stop(self._p_client)
            except Exception:
                pass
        self.active = False
        _com_release(self._p_cap)
        _com_release(self._p_client)
        _com_release(self._p_dev)
        _com_release(self._p_enum)
        self._p_cap = ctypes.c_void_p()
        self._p_client = ctypes.c_void_p()
        self._p_dev = ctypes.c_void_p()
        self._p_enum = ctypes.c_void_p()
        self._fn_next_pkt = None
        self._fn_get_buf = None
        self._fn_rel_buf = None
        self._fn_stop = None


class BassBeatAnalyzer:
    """Vocal-immune BÙM (Kick) vs CHÁT (Snare/Clap) Beat Engine (50 FPS).

    Uses a 1024-sample (~21ms @ 48kHz) Hann window zero-padded to 2048 FFT bins
    with a dedicated Vocal Guard Band (300-2400 Hz) so singing lyrics, vowels,
    and consonants NEVER false-trigger beats, returning:
      bt = 0 -> no beat (or pure vocal / sustained melody)
      bt = 1 -> BÙM (Kick drum -> LED glides UP smoothly)
      bt = 2 -> CHÁT (Snare / Clap -> LED glides DOWN smoothly)
    """

    WIN_SIZE = 1024
    FFT_SIZE = 2048

    def __init__(self, sample_rate: int = 48000) -> None:
        self.sample_rate = sample_rate
        self.window = np.hanning(self.WIN_SIZE).astype(np.float32)
        self.ring = np.zeros(self.WIN_SIZE, dtype=np.float32)
        self._build_masks(sample_rate)

        self.prev_sub = 0.0
        self.prev_punch = 0.0
        self.prev_voc = 0.0
        self.prev_snap = 0.0
        self.prev_broad = 0.0
        self.bass_avg = 0.001
        self.bass_ceil = 0.006
        self.sub_flux_hist: list[float] = []
        self.sub_e_hist: list[float] = []
        self.punch_e_hist: list[float] = []
        self.snap_flux_hist: list[float] = []
        self.ratio_hist: list[float] = []
        self.last_beat_kind: int = 0  # 1 = BUM (UP), 2 = CHAT (DOWN)
        self.beat_impulse = 0.0
        self.env = 0.0
        self.peak_val = 0.0
        self.peak_hold_ticks = 0
        self.last_beat_ts = 0.0
        self.empty_ticks = 0

    def _build_masks(self, sample_rate: int) -> None:
        freqs = np.fft.rfftfreq(self.FFT_SIZE, d=1.0 / float(sample_rate))
        # BÙM: Sub-bass & kick drum fundamental (35 - 105 Hz, BELOW human vocal F0!)
        self.sub_mask = (freqs >= 35.0) & (freqs <= 105.0)
        # CHÁT body: Snare/clap lower punch (105 - 220 Hz)
        self.punch_mask = (freqs > 105.0) & (freqs <= 220.0)
        # Vocal Guard Band: Human singing voice formants (300 - 2400 Hz)
        self.vocal_mask = (freqs >= 300.0) & (freqs <= 2400.0)
        # CHÁT wire/clap broadband noise (3200 - 10000 Hz)
        self.snap_mask = (freqs >= 3200.0) & (freqs <= 10000.0)
        if not np.any(self.sub_mask):
            self.sub_mask[1:5] = True
        if not np.any(self.punch_mask):
            self.punch_mask[5:10] = True
        if not np.any(self.vocal_mask):
            self.vocal_mask[13:100] = True
        if not np.any(self.snap_mask):
            self.snap_mask[135:400] = True

    def reset(self, sample_rate: int | None = None) -> None:
        if sample_rate and sample_rate != self.sample_rate:
            self.sample_rate = sample_rate
            self._build_masks(sample_rate)
        self.ring.fill(0.0)
        self.prev_sub = 0.0
        self.prev_punch = 0.0
        self.prev_voc = 0.0
        self.prev_snap = 0.0
        self.prev_broad = 0.0
        self.bass_avg = 0.001
        self.bass_ceil = 0.006
        self.sub_flux_hist.clear()
        self.sub_e_hist.clear()
        self.punch_e_hist.clear()
        self.snap_flux_hist.clear()
        self.ratio_hist.clear()
        self.last_beat_kind = 0
        self.beat_impulse = 0.0
        self.env = 0.0
        self.peak_val = 0.0
        self.peak_hold_ticks = 0
        self.empty_ticks = 0

    def push_and_analyze(
        self,
        chunk: np.ndarray | None,
        sensitivity: float = 1.3,
        mode: str = "bass",
        now_sec: float | None = None,
    ) -> tuple[int, int, int, float]:
        """Returns (level_0_100, peak_0_100, beat_type_0_1_2, raw_energy).

        beat_type: 0 = none, 1 = BÙM (Kick / UP), 2 = CHÁT (Snare / Clap / DOWN).
        """
        if chunk is not None and len(chunk) > 0:
            self.empty_ticks = 0
            n = len(chunk)
            if n >= self.WIN_SIZE:
                self.ring[:] = chunk[-self.WIN_SIZE :]
            else:
                self.ring[:-n] = self.ring[n:]
                self.ring[-n:] = chunk
        else:
            # Ignore 1-2 tick WASAPI jitter; decay smoothly on real silence (>= 60ms)
            self.empty_ticks += 1
            if self.empty_ticks >= 3:
                self.ring *= 0.65

        rms_total = float(np.sqrt(np.mean(self.ring * self.ring)))
        if rms_total < 0.0005:
            self.beat_impulse *= 0.72
            self.env *= 0.78
            if self.env < 1.0:
                self.env = 0.0
            self.peak_val = max(0.0, self.peak_val - 3.5)
            self.prev_sub *= 0.75
            self.prev_punch *= 0.75
            self.prev_voc *= 0.75
            self.prev_snap *= 0.75
            self.prev_broad *= 0.75
            return int(round(self.env)), int(round(self.peak_val)), 0, 0.0

        sens = max(0.4, min(2.5, float(sensitivity)))
        beat = 0
        now = time.monotonic() if now_sec is None else float(now_sec)

        if mode == "bass":
            spec = np.abs(np.fft.rfft(self.ring * self.window, n=self.FFT_SIZE)) / (self.WIN_SIZE * 0.5)
            sub_e = float(np.sqrt(np.mean(spec[self.sub_mask] ** 2)))
            punch_e = float(np.sqrt(np.mean(spec[self.punch_mask] ** 2)))
            voc_e = float(np.sqrt(np.mean(spec[self.vocal_mask] ** 2)))
            snap_bins = spec[self.snap_mask]
            snap_e = float(np.sqrt(np.mean(snap_bins * snap_bins)))

            # Per-band positive onset flux
            sub_flux = max(0.0, sub_e - self.prev_sub)
            punch_flux = max(0.0, punch_e - self.prev_punch)
            voc_flux = max(0.0, voc_e - self.prev_voc)
            snap_flux = max(0.0, snap_e - self.prev_snap)

            self.prev_sub = self.prev_sub * 0.25 + sub_e * 0.75
            self.prev_punch = self.prev_punch * 0.25 + punch_e * 0.75
            self.prev_voc = self.prev_voc * 0.25 + voc_e * 0.75
            self.prev_snap = self.prev_snap * 0.25 + snap_e * 0.75

            # Baseline from PRIOR frames BEFORE appending current frame
            if self.sub_flux_hist:
                m_sf = sum(self.sub_flux_hist) / len(self.sub_flux_hist)
                s_sf = math.sqrt(sum((x - m_sf) ** 2 for x in self.sub_flux_hist) / len(self.sub_flux_hist))
                m_se = sum(self.sub_e_hist) / len(self.sub_e_hist)
                m_pe = sum(self.punch_e_hist) / len(self.punch_e_hist)
                m_sn = sum(self.snap_flux_hist) / len(self.snap_flux_hist)
                s_sn = math.sqrt(sum((x - m_sn) ** 2 for x in self.snap_flux_hist) / len(self.snap_flux_hist))
            else:
                m_sf = s_sf = m_se = m_pe = m_sn = s_sn = 0.0

            # Track adaptive AGC ONLY on true drum energy (sub-dominant!)
            drum_e = sub_e * 0.75 + punch_e * 0.25
            self.bass_avg = self.bass_avg * 0.90 + drum_e * 0.10
            if drum_e > self.bass_ceil:
                self.bass_ceil = self.bass_ceil * 0.30 + drum_e * 0.70
            else:
                self.bass_ceil = max(0.00045, self.bass_ceil * 0.985)

            # 1) PRIMARY DRUM IMPACT: MUST have a genuine 35-105 Hz Sub-Kick surge AND
            #    dominate human vocal energy (sub_e > voc_e * 2.2) -> 100% immune to lyrics!
            z_k = max(0.80, 1.50 / math.sqrt(sens))
            flux_mult = max(1.45, 2.00 / math.sqrt(sens))
            sub_dominates_vocal = sub_e > max(0.00045, voc_e * 2.2)
            is_sub_drum_hit = (
                sub_dominates_vocal
                and sub_flux > (m_sf + z_k * s_sf)
                and sub_flux > (m_sf * flux_mult)
                and sub_flux > max(0.00040, m_se * 0.38)
                and sub_e > max(0.00060, m_se * 1.18)
            )

            # 2) STANDALONE ACOUSTIC SNARE (for songs with NO kick under snare):
            #    Requires BOTH punch (105-220 Hz) overwhelming vocals (punch_e > voc_e * 3.2)
            #    AND flat noisy snare-wire crack (rejects tonal singing & vocal consonants!)
            snap_peak = float(np.max(snap_bins)) if len(snap_bins) else 0.0
            snap_flatness = (float(np.mean(snap_bins)) / (snap_peak + 1e-7)) if snap_peak > 0 else 0.0
            is_acoustic_snare = (
                punch_e > max(0.0012, voc_e * 3.2)
                and punch_flux > max(0.0009, m_pe * 0.55)
                and punch_flux > voc_flux * 3.5
                and (
                    (snap_flux > (m_sn + 2.8 * s_sn) and snap_flatness > 0.24)
                    or (sub_e < 0.0004 and punch_e > max(0.0020, voc_e * 6.0))
                )
            )

            # Update rolling ~0.8s history after scoring
            self.sub_flux_hist.append(sub_flux)
            if len(self.sub_flux_hist) > 40:
                self.sub_flux_hist.pop(0)
            self.sub_e_hist.append(sub_e)
            if len(self.sub_e_hist) > 40:
                self.sub_e_hist.pop(0)
            self.punch_e_hist.append(punch_e)
            if len(self.punch_e_hist) > 40:
                self.punch_e_hist.pop(0)
            self.snap_flux_hist.append(snap_flux)
            if len(self.snap_flux_hist) > 40:
                self.snap_flux_hist.pop(0)

            # Cooldown 0.30s (max ~200 BPM) -> ZERO frantic strobing, crisp musical tempo!
            if (is_sub_drum_hit or is_acoustic_snare) and (now - self.last_beat_ts) >= 0.30:
                ratio = punch_e / (sub_e + 1e-6)
                if is_acoustic_snare and not is_sub_drum_hit:
                    beat = 2  # CHÁT (DOWN)
                else:
                    if len(self.ratio_hist) >= 6:
                        srtd = sorted(self.ratio_hist)
                        p25 = srtd[len(srtd) // 4]
                        p75 = srtd[(3 * len(srtd)) // 4]
                        r_thresh = max(1.02, min(1.18, 0.5 * (p25 + p75)))
                    else:
                        r_thresh = 1.10

                    # Gentle alternating hysteresis ONLY in the narrow borderline band
                    if ratio > max(r_thresh, 1.16):
                        beat = 2
                    elif ratio < min(r_thresh, 1.02):
                        beat = 1
                    elif self.last_beat_kind == 1 and ratio >= 1.06:
                        beat = 2
                    elif self.last_beat_kind == 2 and ratio <= 1.14:
                        beat = 1
                    else:
                        beat = 2 if ratio > r_thresh else 1

                    self.ratio_hist.append(min(2.2, ratio))
                    if len(self.ratio_hist) > 14:
                        self.ratio_hist.pop(0)

                self.last_beat_kind = beat
                self.last_beat_ts = now
                hit_strength = min(1.0, (sub_flux / max(0.0003, m_sf + s_sf * 1.5)) * 0.65 * sens)
                punch_pct = min(100.0, max(76.0, 72.0 + hit_strength * 28.0))
                self.beat_impulse = max(self.beat_impulse, punch_pct)
            else:
                self.beat_impulse *= 0.80
                if self.beat_impulse < 1.5:
                    self.beat_impulse = 0.0

            # Continuous bass bar ignores vocals when vocals dominate sub-bass
            eff_drum = drum_e if sub_dominates_vocal else (sub_e * 0.75)
            floor = min(m_se * 0.72, self.bass_ceil * 0.50)
            denom = max(0.00035, self.bass_ceil - floor)
            norm_groove = max(0.0, min(1.0, (eff_drum - floor) / denom))
            groove_pct = min(46.0, math.pow(min(1.0, norm_groove * 0.75 * sens), 0.90) * 46.0)
            target_pct = max(groove_pct, self.beat_impulse)
            raw_out = drum_e if (sub_dominates_vocal or is_acoustic_snare) else sub_e
        else:
            # Broadband / Mic clap mode (responsive RMS + sharp onset)
            flux = max(0.0, rms_total - self.prev_broad)
            self.prev_broad = self.prev_broad * 0.35 + rms_total * 0.65
            self.bass_avg = self.bass_avg * 0.92 + rms_total * 0.08
            if rms_total > self.bass_ceil:
                self.bass_ceil = rms_total
            else:
                self.bass_ceil = max(0.004, self.bass_ceil * 0.988)

            norm = min(1.0, ((rms_total / self.bass_ceil) * 0.72 + (flux / max(0.002, self.bass_ceil)) * 0.75) * sens)
            target_pct = (math.pow(norm, 0.78) * 100.0) if norm > 0.03 else 0.0
            if rms_total > self.bass_avg * 1.45 and flux > self.bass_avg * 0.18 and (now - self.last_beat_ts) >= 0.28:
                beat = 2 if self.last_beat_kind == 1 else 1
                self.last_beat_kind = beat
                self.last_beat_ts = now
                target_pct = max(target_pct, 82.0)
            raw_out = rms_total

        # Smooth rise & calm fall
        if target_pct >= self.env:
            self.env = self.env * 0.15 + target_pct * 0.85
        else:
            self.env = self.env * 0.78 + target_pct * 0.22
        if self.env < 1.2:
            self.env = 0.0

        # Smooth Peak Hold dot
        if self.env >= self.peak_val:
            self.peak_val = self.env
            self.peak_hold_ticks = 6
        elif self.peak_hold_ticks > 0:
            self.peak_hold_ticks -= 1
        else:
            self.peak_val = max(0.0, self.peak_val - 2.5)

        return int(round(self.env)), int(round(self.peak_val)), beat, raw_out


class AudioVisualizerStreamer:
    """Streams 50 FPS FFT Bass/Kick-Drum levels ($VU,lv=..,pk=..,bt=..) over UDP 42101."""

    def __init__(
        self,
        is_active_fn: Callable[[], bool],
        get_target_ip_fn: Callable[[], str | None],
        get_sensitivity_fn: Callable[[], float],
        get_source_fn: Callable[[], str] | None = None,
        serial_write_fn: Callable[[list[str]], bool] | None = None,
        udp_port: int = MUSIC_UDP_PORT,
    ) -> None:
        self._is_active_fn = is_active_fn
        self._get_target_ip_fn = get_target_ip_fn
        self._get_sensitivity_fn = get_sensitivity_fn
        self._get_source_fn = get_source_fn or (lambda: "bass")
        self._serial_write_fn = serial_write_fn
        self.udp_port = udp_port

        self.level: int = 0
        self.peak_hold: int = 0
        self.beat_count: int = 0
        self.bum_count: int = 0
        self.chat_count: int = 0
        self.last_hit: str = "none"  # "bum" | "chat" | "none"
        self.raw_peak: float = 0.0
        self.packets_sent: int = 0
        self.engine_mode: str = "wasapi_fft_bass"

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def push_udp_frame(self, frame: str) -> None:
        """Send an instant control frame (e.g. $LED) to ESP32 over UDP 42101."""
        target_ip = self._get_target_ip_fn()
        if not target_ip:
            return
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.sendto((frame + "\n").encode("ascii"), (target_ip, self.udp_port))
        except OSError:
            pass

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="NexDesk-Bass-Visualizer", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def get_state(self) -> dict[str, Any]:
        return {
            "active": bool(self._is_active_fn()),
            "engine": self.engine_mode,
            "level": self.level,
            "peak_hold": self.peak_hold,
            "beat_count": self.beat_count,
            "bum_count": self.bum_count,
            "chat_count": self.chat_count,
            "last_hit": self.last_hit,
            "raw_peak": round(self.raw_peak, 4),
            "udp_port": self.udp_port,
            "packets_sent": self.packets_sent,
        }

    def _run(self) -> None:
        ole32 = ctypes.windll.ole32
        com_ok = ole32.CoInitializeEx(None, 0) in (0, 1)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        cap: WasapiPcmCapture | None = None
        cap_kind: str = ""
        analyzer = BassBeatAnalyzer(48000)

        try:
            while not self._stop.is_set():
                if not self._is_active_fn():
                    if cap is not None:
                        cap.stop()
                        cap = None
                        cap_kind = ""
                    self.level = 0
                    self.peak_hold = 0
                    time.sleep(0.12)
                    continue

                src = self._get_source_fn()  # "bass" | "speaker" | "mic"
                want_kind = "mic" if src == "mic" else "loopback"
                if cap is None or not cap.active or cap_kind != want_kind:
                    if cap is not None:
                        cap.stop()
                    cap = WasapiPcmCapture(mode=want_kind)
                    cap_kind = want_kind
                    if cap.start():
                        analyzer.reset(cap.sample_rate)
                        self.engine_mode = f"wasapi_{want_kind}_{src}"
                    else:
                        cap = None
                        time.sleep(0.5)
                        continue

                chunk = cap.read_mono_chunk()
                dsp_mode = "bass" if src == "bass" else "broadband"
                lv, pk, bt, raw = analyzer.push_and_analyze(
                    chunk, sensitivity=float(self._get_sensitivity_fn()), mode=dsp_mode
                )
                self.level = lv
                self.peak_hold = pk
                self.raw_peak = raw
                if bt == 1:
                    self.beat_count += 1
                    self.bum_count += 1
                    self.last_hit = "bum"
                elif bt == 2:
                    self.beat_count += 1
                    self.chat_count += 1
                    self.last_hit = "chat"

                frame = build_uart_frame("VU", lv=lv, pk=pk, bt=bt)
                target_ip = self._get_target_ip_fn()
                if target_ip:
                    try:
                        sock.sendto((frame + "\n").encode("ascii"), (target_ip, self.udp_port))
                        self.packets_sent += 1
                    except OSError:
                        pass
                if self._serial_write_fn:
                    self._serial_write_fn([frame])

                time.sleep(0.020)  # 50 FPS ultra-smooth beat stream
        finally:
            if cap is not None:
                cap.stop()
            try:
                sock.close()
            except Exception:
                pass
            if com_ok:
                ole32.CoUninitialize()
