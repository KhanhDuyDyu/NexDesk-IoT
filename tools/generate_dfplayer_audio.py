"""Generate Vietnamese voice MP3 pack for DFPlayer Mini (MicroSD 2GB).

Generates:
  - 0001.mp3 .. 0014.mp3 : Event & automation notifications
  - 0100.mp3 .. 0199.mp3 : Numbers 0..99 (with --dynamic or --all)
  - 0200.mp3 .. 0205.mp3 : Dynamic status phrases (GPU/CPU temp, Battery, RAM, units)

Usage:
    python tools/generate_dfplayer_audio.py          # Tạo 14 câu cơ bản
    python tools/generate_dfplayer_audio.py --all    # Tạo đủ cả 14 câu + bộ đọc số động (120 file)
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import urllib.parse

import aiohttp

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.config import DFPLAYER_TRACKS

OUT_DIR = ROOT / "sd_card" / "mp3"

DYNAMIC_PHRASES: dict[int, str] = {
    200: "Nhiệt độ GPU hiện tại là",
    201: "Nhiệt độ CPU hiện tại là",
    202: "độ C",
    203: "Dung lượng pin hiện tại là",
    204: "phần trăm",
    205: "Mức sử dụng RAM là",
}


async def fetch_google_tts_mp3(session: aiohttp.ClientSession, text: str) -> bytes:
    params = urllib.parse.urlencode(
        {"ie": "UTF-8", "client": "tw-ob", "tl": "vi", "q": text}
    )
    url = f"https://translate.google.com/translate_tts?{params}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://translate.google.com/",
    }
    async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        data = await resp.read()
        if len(data) < 800:
            raise RuntimeError(f"Audio quá nhỏ ({len(data)} bytes)")
        return data


async def generate_pack(include_dynamic: bool = False) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for f in OUT_DIR.glob("*.mp3"):
        if f.stat().st_size < 800:
            f.unlink(missing_ok=True)

    tracks: dict[int, str] = dict(DFPLAYER_TRACKS)
    if include_dynamic:
        for n in range(100):
            tracks[100 + n] = str(n)
        tracks.update(DYNAMIC_PHRASES)

    todo = [
        (tid, txt)
        for tid, txt in sorted(tracks.items())
        if not (OUT_DIR / f"{tid:04d}.mp3").exists()
    ]
    print(f"Tổng danh mục: {len(tracks)} file | Cần tạo thêm: {len(todo)} file -> {OUT_DIR}")
    if not todo:
        print("Tất cả file đã tồn tại đầy đủ!")
        return

    sem = asyncio.Semaphore(4)
    ok_count = 0

    async def _worker(session: aiohttp.ClientSession, tid: int, txt: str) -> None:
        nonlocal ok_count
        fn = OUT_DIR / f"{tid:04d}.mp3"
        async with sem:
            try:
                data = await fetch_google_tts_mp3(session, txt)
                fn.write_bytes(data)
                ok_count += 1
                if tid < 20 or tid >= 200 or tid % 20 == 0:
                    print(f"  [OK] {fn.name} ({len(data)/1024:.1f} KB) -> {txt}")
            except Exception as exc:
                print(f"  [LỖI] {fn.name}: {exc}")
            await asyncio.sleep(0.15)

    async with aiohttp.ClientSession() as session:
        await asyncio.gather(*[_worker(session, tid, txt) for tid, txt in todo])

    print(f"\nHoàn tất tạo thêm {ok_count}/{len(todo)} file! Copy thư mục `sd_card\\mp3` vào thẻ nhớ MicroSD (FAT32).")


if __name__ == "__main__":
    want_all = any(arg in ("--all", "--dynamic") for arg in sys.argv[1:])
    asyncio.run(generate_pack(include_dynamic=want_all))
