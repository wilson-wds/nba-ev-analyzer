"""一機一碼（ECDSA P-256 非對稱簽章）客戶端授權驗證與防調錶模組。

安全特性：
1. 本模組僅內嵌公開金鑰（PUBLIC_KEY_B64），不含私鑰；任何人都無法反推或偽造憑證。
2. 硬體裝置碼（WIN-XXXX-XXXX-XXXX）取自 Windows MachineGuid 單向雜湊，重裝軟體或搬移資料夾皆不變動。
3. 雙重防調錶時間保護：優先讀取網路伺服器 UTC 時間（ESPN HTTP Date），並於 SQLite 紀錄歷史高水位時間戳，
   防止買家透過調回電腦系統時間延長授權期限。
"""

from __future__ import annotations

import base64
import email.utils
import hashlib
import json
import logging
import platform
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils

import config
from database import DatabaseManager

logger = logging.getLogger(__name__)

TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))

# ECDSA P-256 公開金鑰（65-byte uncompressed X9.62 point, Base64；僅供驗章，無法簽發憑證）
PUBLIC_KEY_B64 = (
    "BEaT5J60EdRLrls4PtC4KCVEcxIj9seBF1lyJSoRRcZJ05f9XrlWCF//Kw5aVaMIxRiyok03lgjWppDStifFXgs="
)
_MACHINE_SALT = "NBA_EV_ANALYZER_HWID_V1"
_CLOCK_ROLLBACK_TOLERANCE_SEC = 300


@dataclass(frozen=True)
class LicenseStatus:
    """授權驗證結果。"""

    valid: bool
    machine_code: str
    reason: str
    expires_ts: int = 0
    expires_at_tw: str = ""
    remaining_days: int | None = None
    note: str = ""
    time_source: str = ""

    def summary_badge(self) -> str:
        if not self.valid:
            return "未授權"
        if self.expires_ts == 0:
            return "永久授權版"
        days = self.remaining_days if self.remaining_days is not None else 0
        return f"授權至 {self.expires_at_tw[:10]}（剩 {days} 天）"


def _b64url_decode(segment: str) -> bytes:
    padded = segment + "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _load_public_key() -> ec.EllipticCurvePublicKey:
    raw = base64.b64decode(PUBLIC_KEY_B64.encode("ascii"))
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def get_machine_code() -> str:
    """產生此電腦穩定唯一的硬體裝置識別碼（WIN-XXXX-XXXX-XXXX）。"""
    hw_parts: list[str] = []

    if platform.system().lower() == "windows":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                guid, _ = winreg.QueryValueEx(key, "MachineGuid")
                if guid:
                    hw_parts.append(str(guid).strip().lower())
        except Exception as exc:
            logger.warning("讀取 Windows MachineGuid 失敗，使用備援識別：%s", exc)

    if not hw_parts:
        hw_parts.append(f"{platform.node()}:{uuid.getnode()}")

    digest = hashlib.sha256(f"{_MACHINE_SALT}|{'|'.join(hw_parts)}".encode("utf-8")).hexdigest().upper()
    code12 = digest[:12]
    return f"WIN-{code12[0:4]}-{code12[4:8]}-{code12[8:12]}"


def fetch_network_utc_timestamp(timeout: float = 4.0) -> int | None:
    """從公開 HTTPS 伺服器 HTTP Date 標頭取得真實 UTC 時間戳（不依賴本機時鐘）。"""
    try:
        resp = requests.head(
            config.ESPN_SCOREBOARD_URL,
            headers=config.REQUEST_HEADERS,
            timeout=timeout,
        )
        date_hdr = resp.headers.get("Date")
        if date_hdr:
            dt = email.utils.parsedate_to_datetime(date_hdr)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
    except Exception:
        pass
    return None


def verify_license_token(
    token: str,
    *,
    db: DatabaseManager | None = None,
    machine_code: str | None = None,
    check_network_time: bool = True,
) -> LicenseStatus:
    """驗證授權憑證（格式、ECDSA P-256 數位簽章、裝置碼綁定與防調錶到期檢查）。"""
    current_mc = (machine_code or get_machine_code()).strip().upper()
    clean_token = (token or "").strip().replace("\r", "").replace("\n", "").replace(" ", "")

    if not clean_token:
        return LicenseStatus(valid=False, machine_code=current_mc, reason="尚未輸入授權憑證。")

    parts = clean_token.split(".")
    if len(parts) != 3 or parts[0] != "NBA1":
        return LicenseStatus(valid=False, machine_code=current_mc, reason="授權憑證格式不正確（必須以 NBA1. 開頭）。")

    try:
        payload_bytes = _b64url_decode(parts[1])
        sig_raw = _b64url_decode(parts[2])
        if len(sig_raw) != 64:
            raise ValueError("簽章長度異常")
    except Exception:
        return LicenseStatus(valid=False, machine_code=current_mc, reason="授權憑證編碼損毀，請確認複製是否完整。")

    # 1. ECDSA P-256 數位簽章驗證（防偽造、防竄改到期日或裝置碼）
    try:
        pub = _load_public_key()
        r = int.from_bytes(sig_raw[:32], "big")
        s = int.from_bytes(sig_raw[32:], "big")
        der_sig = utils.encode_dss_signature(r, s)
        pub.verify(der_sig, payload_bytes, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return LicenseStatus(valid=False, machine_code=current_mc, reason="授權憑證無效或已被竄改（簽章驗證失敗）。")
    except Exception as exc:
        logger.warning("簽章驗證發生異常：%s", exc)
        return LicenseStatus(valid=False, machine_code=current_mc, reason="授權憑證驗證失敗。")

    # 2. 解析 Payload 與嚴格比對裝置識別碼
    try:
        payload: dict[str, Any] = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return LicenseStatus(valid=False, machine_code=current_mc, reason="憑證內容解析失敗。")

    bound_mc = str(payload.get("m", "")).strip().upper()
    if bound_mc != current_mc:
        return LicenseStatus(
            valid=False,
            machine_code=current_mc,
            reason=f"此憑證已綁定其他裝置（{bound_mc}），無法於本機（{current_mc}）使用。",
        )

    exp_ts = int(payload.get("exp", 0))
    iat_ts = int(payload.get("iat", 0))
    note = str(payload.get("note", "")).strip()

    # 3. 雙重防調錶時間驗證（網路伺服器時間 + SQLite 高水位時間戳）
    local_ts = int(datetime.now(timezone.utc).timestamp())
    net_ts = fetch_network_utc_timestamp() if check_network_time else None

    hwm_ts = 0
    if db is not None:
        try:
            hwm_ts = int(db.get_setting("license_hwm_ts", "0") or "0")
        except ValueError:
            hwm_ts = 0

    if net_ts is not None:
        effective_now = max(net_ts, hwm_ts)
        time_source = "網路對時"
    else:
        # 離線狀態下，若系統時間被往回調超過 5 分鐘則阻擋
        if hwm_ts > 0 and local_ts < (hwm_ts - _CLOCK_ROLLBACK_TOLERANCE_SEC):
            return LicenseStatus(
                valid=False,
                machine_code=current_mc,
                reason="偵測到本機系統時間異常倒退，請先校正電腦時間並保持連線再重新驗證。",
            )
        effective_now = max(local_ts, hwm_ts)
        time_source = "本機校驗"

    # 更新高水位時間戳（只升不降）
    if db is not None and effective_now > hwm_ts:
        db.set_setting("license_hwm_ts", str(effective_now))

    # 防止發證時間遠在未來（極端調錶）
    if iat_ts > 0 and effective_now < (iat_ts - 86400) and net_ts is None:
        return LicenseStatus(
            valid=False,
            machine_code=current_mc,
            reason="本機時間早於憑證簽發日期，請校正電腦時間或連線網路後重試。",
        )

    # 4. 檢查是否到期
    if exp_ts == 0:
        return LicenseStatus(
            valid=True,
            machine_code=current_mc,
            reason="授權驗證成功（永久有效版）",
            expires_ts=0,
            expires_at_tw="永久有效",
            remaining_days=None,
            note=note,
            time_source=time_source,
        )

    exp_tw_str = datetime.fromtimestamp(exp_ts, TW_TZ).strftime("%Y-%m-%d %H:%M")
    if effective_now > exp_ts:
        return LicenseStatus(
            valid=False,
            machine_code=current_mc,
            reason=f"授權已於 {exp_tw_str}（台灣時間）到期，請聯繫賣家續約取得新憑證。",
            expires_ts=exp_ts,
            expires_at_tw=exp_tw_str,
            remaining_days=0,
            note=note,
            time_source=time_source,
        )

    remaining_sec = exp_ts - effective_now
    remaining_days = max(0, int((remaining_sec + 86399) // 86400))
    return LicenseStatus(
        valid=True,
        machine_code=current_mc,
        reason=f"授權有效（到期時間：{exp_tw_str}，剩餘 {remaining_days} 天）",
        expires_ts=exp_ts,
        expires_at_tw=exp_tw_str,
        remaining_days=remaining_days,
        note=note,
        time_source=time_source,
    )


def load_saved_license_status(
    db: DatabaseManager,
    *,
    check_network_time: bool = True,
) -> LicenseStatus:
    """讀取本機已存憑證並驗證狀態。"""
    saved_token = db.get_setting("license_key", "")
    return verify_license_token(saved_token, db=db, check_network_time=check_network_time)


def activate_and_save_license(
    db: DatabaseManager,
    token: str,
) -> LicenseStatus:
    """驗證新輸入的授權憑證；通過後寫入本機 SQLite。"""
    status = verify_license_token(token, db=db, check_network_time=True)
    if status.valid:
        clean_token = token.strip().replace("\r", "").replace("\n", "").replace(" ", "")
        db.set_setting("license_key", clean_token)
    return status
