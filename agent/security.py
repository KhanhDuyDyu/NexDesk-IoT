"""Security Center: Optional 4-6 digit PIN auth, QR Pairing & Session Management."""
from __future__ import annotations

import hashlib
import secrets
import time
from typing import Any

from .database import Database


class SecurityManager:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._salt = self.db.get_setting("security_salt")
        if not self._salt:
            self._salt = secrets.token_hex(16)
            self.db.set_setting("security_salt", self._salt)

    def _hash_pin(self, pin: str) -> str:
        return hashlib.sha256(f"{self._salt}:{pin.strip()}".encode("utf-8")).hexdigest()

    def is_pin_enabled(self) -> bool:
        return bool(self.db.get_setting("security_pin_hash"))

    def set_pin(self, pin: str | None) -> dict[str, Any]:
        if not pin:
            self.db.set_setting("security_pin_hash", "")
            self.db.log_command("security", "pin_disable", {}, "ok", "Đã tắt khóa PIN")
            return {"ok": True, "pin_enabled": False, "detail": "Đã tắt xác thực mã PIN"}

        clean = pin.strip()
        if not clean.isdigit() or not (4 <= len(clean) <= 8):
            return {"ok": False, "detail": "Mã PIN phải gồm từ 4 đến 8 chữ số"}

        self.db.set_setting("security_pin_hash", self._hash_pin(clean))
        token = self.issue_session("Laptop (Chủ sở hữu)")
        self.db.log_command("security", "pin_enable", {}, "ok", "Đã bật khóa mã PIN bảo vệ")
        return {
            "ok": True,
            "pin_enabled": True,
            "token": token["token"],
            "detail": "Đã bật mã PIN bảo vệ NexDesk",
        }

    def verify_pin(self, pin: str, device_label: str = "Web Client") -> dict[str, Any]:
        stored = self.db.get_setting("security_pin_hash")
        if not stored:
            tok = self.issue_session(device_label)
            return {"ok": True, "token": tok["token"], "detail": "Không yêu cầu PIN"}

        if self._hash_pin(pin) != stored:
            self.db.log_command("security", "login_failed", {"device": device_label}, "error", "Sai mã PIN")
            return {"ok": False, "detail": "Mã PIN không chính xác"}

        tok = self.issue_session(device_label)
        self.db.log_command("security", "login_ok", {"device": device_label}, "ok", "Đăng nhập thành công")
        return {"ok": True, "token": tok["token"], "detail": "Đăng nhập thành công"}

    def _get_sessions(self) -> list[dict[str, Any]]:
        sessions = self.db.get_setting("security_sessions", [])
        return sessions if isinstance(sessions, list) else []

    def _save_sessions(self, sessions: list[dict[str, Any]]) -> None:
        self.db.set_setting("security_sessions", sessions[-20:])

    def issue_session(self, label: str = "iPhone PWA") -> dict[str, Any]:
        sessions = self._get_sessions()
        tok = secrets.token_urlsafe(24)
        item = {
            "id": secrets.token_hex(4),
            "token": tok,
            "label": label[:40],
            "created_at": time.time(),
            "last_seen": time.time(),
        }
        sessions.append(item)
        self._save_sessions(sessions)
        return item

    def validate_token(self, token: str | None) -> bool:
        if not self.is_pin_enabled():
            return True
        if not token:
            return False
        sessions = self._get_sessions()
        for s in sessions:
            if secrets.compare_digest(str(s.get("token", "")), token):
                s["last_seen"] = time.time()
                return True
        return False

    def revoke_session(self, session_id: str) -> bool:
        sessions = self._get_sessions()
        kept = [s for s in sessions if s.get("id") != session_id]
        if len(kept) == len(sessions):
            return False
        self._save_sessions(kept)
        self.db.log_command("security", "revoke_device", {"id": session_id}, "ok", f"Đã thu hồi thiết bị #{session_id}")
        return True

    def revoke_all(self) -> int:
        sessions = self._get_sessions()
        cnt = len(sessions)
        self._save_sessions([])
        self.db.log_command("security", "revoke_all", {}, "ok", f"Đã ngắt toàn bộ {cnt} phiên từ xa")
        return cnt

    def get_public_status(self) -> dict[str, Any]:
        sessions = self._get_sessions()
        return {
            "pin_enabled": self.is_pin_enabled(),
            "devices": [
                {
                    "id": s["id"],
                    "label": s["label"],
                    "created_at": s["created_at"],
                    "last_seen": s["last_seen"],
                }
                for s in reversed(sessions)
            ],
        }
