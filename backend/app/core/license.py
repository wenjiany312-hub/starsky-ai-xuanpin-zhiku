"""离线授权码 + 试用状态：到期日、设备绑定、防重置校验，自己发码不需要联网。

授权码形如 ``XZ1.<base64url 载荷>.<base64url 签名>``：
- 载荷是一小段 JSON（版本 / 套餐 / 客户名 / 到期日 / 绑定设备码）；
- 签名用 RSA-2048 + SHA-256，私钥只在卖家的电脑上（见 tools/license_key.py），
  公钥（模数）编在这里，所以买家手上只有公钥，**伪造不出**新授权码；
- 签名覆盖的是 ``XZ1.<载荷>`` 这段字面量本身，不做 JSON 规范化，改一个字符就失效。

链动小铺售卖的激活卡密（``SSXP-499-XXXX-XXXX-XXXX``）不走离线验签：
- 软件把卡密 + 本机设备码发给官网 ``/api/v1/license/redeem`` 在线核销；
- 核销成功后服务器用同一把 RSA 私钥签出绑定本机设备码的 XZ1 授权码，
  软件再按离线码验签保存；之后日常使用仍可完全离线。

试用：第一次打开软件自动起算，天数与次数先到先得，默认 14 天 / 100 次。
试用状态会带设备绑定的 HMAC 签名，同时保存在用户目录 / 应用数据目录 / 系统偏好
（Windows 注册表、macOS defaults）三处，取最早开始日期与最高已用次数；删除或篡改
其中一处会被其余副本修复，全部被改坏则停止试用。

权限分层：
- 试用期内可配置模型与数据源、在次数/天数内运行并查看已有记录与报告；
- 下载报告/数据、导出、编辑/删除记录属于「正式授权」权限，需激活有效授权码；
- 到期后只读：保留查看，拦截运行、下载、导出、编辑等入口。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import platform
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException

from app.core.logger import logger

# ---------------- 发行方密钥（公钥） ----------------
# 模数来自发行方私有密钥（~/.aixp-license-signing/private.pem），私钥不入库、不随软件分发。
PUBLIC_MODULUS_HEX = (
    "BCD3133403B2243A6F361598D3AB6893AA3E2420869F37DE91864DD0B21F646181"
    "B6BCAA178DE5C648B9E1F726A13AA35C944DCE0B880E0DDD2719C7A295BB4CB7"
    "E75D481CB19BDF838F687C26E051FE07BA6C6CEC5017DF1E0603F8E6E33DD7D"
    "7C21B722F1E38FF849D110044BF3CC38DB3DEB24F66F52CD9FF4E09DDF582D6"
    "9CA0D6C40F489C237CCFBB89FC3EF2DEB2FB1067AA0E6575A8FBB2FF51CFC29D"
    "46F8B2FFE9411EFDE2BFC7B016D41032457EEAC07E94F8AB3679EBF74C39F6D"
    "F756EABBBD6A7CB1D6B9536443B7BD9A85E42751A6A1CA9A9ED3E34914C6A8F5"
    "1229941F92B0DAB374BE537190651B0F9169DB9A1E6DB2FC9558729189908A7CD"
)
PUBLIC_EXPONENT = 65537

KEY_PREFIX = "XZ1"
CARD_PREFIX = "SSXP-"
# 一次性买断不设到期日：沿用 XZ1 载荷的日期字段，用 9999-12-31 表示永久有效。
LIFETIME_EXPIRY = "9999-12-31"
_LIFETIME_PLANS = {"lifetime", "buyout", "perpetual"}
CARD_REDEEM_URL = "https://starskyai.cc/api/v1/license/redeem"
CARD_REDEEM_TIMEOUT = 20

# 固定值，不再允许用环境变量改试用天数/次数或授权目录，避免成为绕过入口。
TRIAL_DAYS = 14
TRIAL_RUNS = 100

_DIGEST_INFO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")
_N = int(PUBLIC_MODULUS_HEX, 16)
_K = (len(PUBLIC_MODULUS_HEX) + 1) // 2  # 签名长度 256 字节

_TRIAL_STATE_VERSION = 1
_TRIAL_HMAC_SALT = b"starsky-aixp-trial-state-v1|selection-lab|do-not-edit"
_STATE_LOCK = threading.RLock()

# 仅供自检测试把三处状态重定向到临时目录；正式运行永远是 None，不读任何环境变量。
_STATE_ROOT_OVERRIDE: Optional[Path] = None

_device_cache: Optional[str] = None


# ---------------- 目录与状态落点 ----------------

def _state_root() -> Optional[Path]:
    override = _STATE_ROOT_OVERRIDE
    return Path(override) if override is not None else None


def license_dir() -> Path:
    """授权与试用主目录：放用户主目录，换软件文件夹、重装到别处都不会重置。"""
    root = _state_root()
    if root is not None:
        return root / "legacy"
    return Path.home() / ".aixp-license"


def _license_file() -> Path:
    return license_dir() / "license.json"


def _app_data_dir() -> Path:
    root = _state_root()
    if root is not None:
        return root / "appdata"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "StarskyAI"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / "StarskyAI"
    return Path.home() / ".local" / "share" / "starskyai"


def _trial_pref_file() -> Path:
    """测试重定向时第三处副本也用文件，避免污染真实系统偏好。"""
    return _app_data_dir() / "prefs_trial_state.json"


def _trial_points() -> List[Tuple[str, Path]]:
    return [
        ("legacy", license_dir() / "trial.json"),
        ("appdata", _app_data_dir() / "trial_state.json"),
        ("prefs", _trial_pref_file()),
    ]


# ---------------- 设备码 ----------------

def _raw_machine_id() -> str:
    try:
        if sys.platform == "darwin":
            out = subprocess.run(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                capture_output=True, text=True, timeout=5,
            ).stdout
            m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
            if m:
                return "mac:" + m.group(1)
        elif os.name == "nt":
            import winreg  # noqa: PLC0415  只在 Windows 上用

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Cryptography") as key:
                return "win:" + str(winreg.QueryValueEx(key, "MachineGuid")[0])
        else:
            p = Path("/etc/machine-id")
            if p.is_file():
                text = p.read_text(encoding="utf-8").strip()
                if text:
                    return "nix:" + text
    except Exception:  # noqa: BLE001  取系统标识失败就退回下面的通用方案，不能让软件打不开
        pass
    # 兜底：主机名 + 网卡地址。换了网卡或改了主机名会变，届时重新发一次码即可。
    return "fallback:" + platform.node() + ":" + str(uuid.getnode())


def device_code() -> str:
    """稳定、可读的本机设备码（哈希后只取 12 位，看不出原始机器信息）。"""
    global _device_cache
    if _device_cache:
        return _device_cache
    digest = hashlib.sha256(("aixp-license-2026|" + _raw_machine_id()).encode("utf-8")).hexdigest().upper()
    h = digest[:12]
    _device_cache = f"{h[0:4]}-{h[4:8]}-{h[8:12]}"
    return _device_cache


def normalize_device(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", text or "").upper()


# ---------------- 码的解析与验签 ----------------

def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def rsa_verify(message: bytes, signature: bytes) -> bool:
    """PKCS#1 v1.5 + SHA-256 验签（纯 Python，买家不用另装密码学库）。"""
    if len(signature) != _K:
        return False
    s = int.from_bytes(signature, "big")
    if s >= _N:
        return False
    em = pow(s, PUBLIC_EXPONENT, _N).to_bytes(_K, "big")
    digest = hashlib.sha256(message).digest()
    tail = _DIGEST_INFO_SHA256 + digest
    expected = b"\x00\x01" + b"\xff" * (_K - 3 - len(tail)) + b"\x00" + tail
    return hmac.compare_digest(em, expected)


def decode_key(text: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """验签并解析 XZ1 授权码。返回 (载荷, 错误说明)，成功时错误说明为空串。"""
    raw = re.sub(r"\s+", "", text or "")
    if not raw:
        return None, "请先粘贴授权码"
    parts = raw.split(".")
    if len(parts) != 3 or parts[0] != KEY_PREFIX:
        return None, "授权码格式不对（应以 XZ1. 开头，共三段，用点隔开）"
    try:
        payload_bytes = _b64d(parts[1])
        signature = _b64d(parts[2])
    except Exception:  # noqa: BLE001
        return None, "授权码里有无法识别的字符，请整段复制，别手工改"
    if not rsa_verify(f"{KEY_PREFIX}.{parts[1]}".encode("ascii"), signature):
        return None, "授权码校验不通过：可能抄漏了字符，或这不是本软件的授权码"
    try:
        data = json.loads(payload_bytes.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None, "授权码内容读不出来，请让发码人重新生成"
    if not isinstance(data, dict) or int(data.get("v") or 0) != 1:
        return None, "授权码版本不认识，请升级软件或让发码人重新生成"
    try:
        date.fromisoformat(str(data.get("e") or ""))
    except ValueError:
        return None, "授权码里的到期日不合法，请让发码人重新生成"
    return data, ""


# ---------------- 状态：时间 ----------------

def _today() -> date:
    return date.today()


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------- 授权文件 ----------------

def _read_license() -> Optional[str]:
    path = _license_file()
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    key = str(data.get("key") or "").strip()
    return key or None


def _licensed_status(key: str) -> Dict[str, Any]:
    payload, error = decode_key(key)
    if payload is None:
        return {"state": "invalid", "reason": error}
    bound = normalize_device(str(payload.get("d") or ""))
    if bound and bound != normalize_device(device_code()):
        return {"state": "invalid",
                "reason": f"这个授权码绑定的是另一台电脑（{payload.get('d')}），"
                          f"本机设备码是 {device_code()}。换机请找发码人重新发码"}
    exp = date.fromisoformat(str(payload["e"]))
    plan = str(payload.get("p") or "pro")
    if exp == date(9999, 12, 31) or plan.lower() in _LIFETIME_PLANS:
        return {"state": "licensed", "plan": plan, "licensee": str(payload.get("n") or ""),
                "expires_on": None, "days_left": None, "lifetime": True, "reason": ""}
    days_left = (exp - _today()).days
    if days_left < 0:
        return {"state": "expired", "plan": payload.get("p"), "licensee": payload.get("n"),
                "expires_on": exp.isoformat(), "days_left": 0, "lifetime": False,
                "reason": f"授权已于 {exp.isoformat()} 到期"}
    return {"state": "licensed", "plan": plan,
            "licensee": str(payload.get("n") or ""), "expires_on": exp.isoformat(),
            "days_left": days_left, "lifetime": False, "reason": ""}


# ---------------- 试用状态：签名 + 多点存储 ----------------

def _trial_hmac_key() -> bytes:
    material = _TRIAL_HMAC_SALT + b"|" + normalize_device(device_code()).encode("ascii")
    return hashlib.sha256(material).digest()


def _canonical_json(data: Dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sign_trial(data: Dict[str, Any]) -> str:
    sig = hmac.new(_trial_hmac_key(), _canonical_json(data), hashlib.sha256).hexdigest()
    return json.dumps({"sig": sig, "data": data}, ensure_ascii=False, separators=(",", ":"))


def _new_trial_state(started_at: Optional[str] = None, runs_used: int = 0) -> Dict[str, Any]:
    now = _now_iso()
    today = _today().isoformat()
    return {
        "v": _TRIAL_STATE_VERSION,
        "install_id": uuid.uuid4().hex,
        "started_at": started_at or now,
        "runs_used": max(0, int(runs_used)),
        "last_seen": today,
        "last_run_at": "",
    }


def _validate_trial_data(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not raw.get("started_at"):
        return None
    try:
        datetime.fromisoformat(str(raw["started_at"]))
    except ValueError:
        return None
    runs = raw.get("runs_used")
    if not isinstance(runs, int) or isinstance(runs, bool) or runs < 0:
        return None
    out = {
        "v": _TRIAL_STATE_VERSION,
        "install_id": str(raw.get("install_id") or uuid.uuid4().hex),
        "started_at": str(raw["started_at"]),
        "runs_used": runs,
        "last_seen": str(raw.get("last_seen") or str(raw["started_at"])[:10]),
        "last_run_at": str(raw.get("last_run_at") or ""),
    }
    try:
        date.fromisoformat(out["last_seen"])
    except ValueError:
        out["last_seen"] = str(raw["started_at"])[:10]
    if raw.get("tampered"):
        out["tampered"] = True
    return out


def _parse_state_blob(raw: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """返回 (状态, 数据)：状态为 valid / unsigned / invalid。"""
    text = (raw or "").strip()
    if not text:
        return "empty", None
    try:
        obj = json.loads(text)
    except ValueError:
        return "invalid", None
    if isinstance(obj, dict) and "sig" in obj and "data" in obj:
        data = _validate_trial_data(obj.get("data"))
        if data is None:
            return "invalid", None
        expected = hmac.new(_trial_hmac_key(), _canonical_json(data), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(str(obj.get("sig") or ""), expected):
            return "invalid", None
        return "valid", data
    # 兼容 v4.2.x 及更早版本的无签名 trial.json：只在没有任何已签名副本时迁移一次。
    data = _validate_trial_data(obj)
    if data is not None:
        return "unsigned", data
    return "invalid", None


def _read_plain_file(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _read_os_pref() -> Optional[str]:
    override = _state_root()
    if override is not None:
        return _read_plain_file(_trial_pref_file())
    if os.name == "nt":
        try:
            import winreg  # noqa: PLC0415

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\StarskyAI\AIXuanPin") as key:
                value, _typ = winreg.QueryValueEx(key, "TrialState")
                return str(value)
        except Exception:  # noqa: BLE001
            return None
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["defaults", "read", "com.starsky.aixp.trial", "TrialState"],
                capture_output=True, text=True, timeout=5,
            )
            if out.returncode == 0:
                return out.stdout.strip() or None
            return None
        except Exception:  # noqa: BLE001
            return None
    return _read_plain_file(Path.home() / ".config" / "starskyai" / "trial_state.json")


def _write_os_pref(blob: str) -> None:
    override = _state_root()
    if override is not None:
        path = _trial_pref_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(blob, encoding="utf-8")
        return
    if os.name == "nt":
        import winreg  # noqa: PLC0415

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\StarskyAI\AIXuanPin") as key:
            winreg.SetValueEx(key, "TrialState", 0, winreg.REG_SZ, blob)
        return
    if sys.platform == "darwin":
        subprocess.run(
            ["defaults", "write", "com.starsky.aixp.trial", "TrialState", "-string", blob],
            capture_output=True, text=True, timeout=5, check=True,
        )
        return
    path = Path.home() / ".config" / "starskyai" / "trial_state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(blob, encoding="utf-8")


def _write_point(kind: str, path: Path, blob: str) -> None:
    if kind == "prefs":
        _write_os_pref(blob)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(blob, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _read_point(kind: str, path: Path) -> Optional[str]:
    if kind == "prefs":
        return _read_os_pref()
    return _read_plain_file(path)


def _merge_trial_states(states: List[Dict[str, Any]]) -> Dict[str, Any]:
    """多份副本取最严格的一份：最早开始、最高已用次数、最晚最后出现日期。"""
    def _started(s: Dict[str, Any]) -> datetime:
        return datetime.fromisoformat(str(s["started_at"]))

    ordered = sorted(states, key=_started)
    base = dict(ordered[0])
    started = min(_started(s) for s in states)
    base["started_at"] = started.isoformat(timespec="seconds")
    base["install_id"] = str(ordered[0].get("install_id") or uuid.uuid4().hex)
    base["runs_used"] = max(int(s.get("runs_used") or 0) for s in states)
    base["last_seen"] = max(str(s.get("last_seen") or "") for s in states) or _today().isoformat()
    base["last_run_at"] = max(str(s.get("last_run_at") or "") for s in states)
    base["v"] = _TRIAL_STATE_VERSION
    if any(s.get("tampered") for s in states):
        base["tampered"] = True
    return base


def _sync_trial_points(data: Dict[str, Any], raw_by_kind: Optional[Dict[str, str]] = None) -> None:
    blob = _sign_trial(data)
    for kind, path in _trial_points():
        if raw_by_kind is not None and raw_by_kind.get(kind) == blob:
            continue
        try:
            _write_point(kind, path, blob)
        except Exception as exc:  # noqa: BLE001  某一处写不进去（权限/注册表）不能拖垮其余副本
            logger.warning("试用状态写入失败（%s）：%s", kind, exc)


def _load_trial_state(create: bool = False) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """读取并合并三处试用状态；返回 (状态, 元信息)。元信息含 tampered / created。"""
    raw_by_kind: Dict[str, str] = {}
    valid: List[Dict[str, Any]] = []
    unsigned: List[Dict[str, Any]] = []
    invalid_present = False
    for kind, path in _trial_points():
        raw = _read_point(kind, path)
        if raw:
            raw_by_kind[kind] = raw
        state, data = _parse_state_blob(raw or "")
        if state == "valid" and data is not None:
            valid.append(data)
        elif state == "unsigned" and data is not None:
            unsigned.append(data)
        elif state == "invalid":
            invalid_present = True

    if valid:
        # 旧版无签名副本只在升级迁移场景存在；一并纳入合并（取最早/最多，不会放宽）。
        merged = _merge_trial_states(valid + unsigned if unsigned else valid)
        if invalid_present:
            merged["tampered"] = True  # 任一副本被改坏：保留锁定标记并同步到三处
        _sync_trial_points(merged, raw_by_kind)
        return merged, {"tampered": invalid_present, "created": False}

    if unsigned:
        # 兼容旧版 trial.json：迁移成带签名并补齐三处副本。
        merged = _merge_trial_states(unsigned)
        if invalid_present:
            merged["tampered"] = True
        _sync_trial_points(merged)
        return merged, {"tampered": invalid_present, "created": False}

    if invalid_present:
        # 存在被改坏的状态且没有任何可恢复副本：锁定试用，不重新起算。
        locked = _new_trial_state(started_at="2000-01-01T00:00:00", runs_used=TRIAL_RUNS)
        locked["tampered"] = True
        locked["last_seen"] = _today().isoformat()
        _sync_trial_points(locked)
        return locked, {"tampered": True, "created": False}

    if not create:
        return None, {"tampered": False, "created": False}
    fresh = _new_trial_state()
    _sync_trial_points(fresh)
    return fresh, {"tampered": False, "created": True}


def _attempt_trial_write(fn) -> None:
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        logger.warning("试用状态保存失败：%s", exc)


def _trial_status() -> Dict[str, Any]:
    with _STATE_LOCK:
        data, meta = _load_trial_state(create=True)
        if data is None:
            data = _new_trial_state()
        started = datetime.fromisoformat(str(data["started_at"])).date()
        today = _today()
        last_seen_raw = str(data.get("last_seen") or started.isoformat())
        try:
            last_seen = date.fromisoformat(last_seen_raw)
        except ValueError:
            last_seen = started

        days_left = (started + timedelta(days=TRIAL_DAYS) - today).days
        runs_left = max(0, TRIAL_RUNS - int(data.get("runs_used") or 0))
        reason = ""
        if data.get("tampered") or meta.get("tampered"):
            days_left, runs_left = 0, 0
            reason = "检测到试用状态被修改或损坏，试用已停止"
        elif today < started:
            days_left, runs_left = 0, 0
            reason = "检测到系统日期被调回，试用已停止"
        elif today < last_seen - timedelta(days=1):
            days_left, runs_left = 0, 0
            reason = "检测到系统日期被调回，试用已停止"
        elif days_left <= 0:
            days_left = 0
            reason = f"{TRIAL_DAYS} 天试用期已结束"
        elif runs_left <= 0:
            reason = f"{TRIAL_RUNS} 次试用运行已用完"

        if today > last_seen and not data.get("tampered") and not meta.get("tampered"):
            updated = dict(data)
            updated["last_seen"] = today.isoformat()
            _attempt_trial_write(lambda: _sync_trial_points(updated))
            data = updated

        return {
            "days_left": max(0, days_left),
            "runs_left": max(0, runs_left),
            "days": TRIAL_DAYS,
            "runs": TRIAL_RUNS,
            "started_at": str(data.get("started_at") or ""),
            "reason": reason,
            "tampered": bool(data.get("tampered") or meta.get("tampered")),
        }


def _persist_trial(data: Dict[str, Any]) -> None:
    cleaned = _validate_trial_data(data)
    if cleaned is None:
        raise ValueError("试用状态数据不合法")
    _sync_trial_points(cleaned)


# ---------------- 对外状态与权限 ----------------

def status() -> Dict[str, Any]:
    """给接口和前端看的完整状态；这个函数本身永远不抛错。"""
    out: Dict[str, Any] = {
        "state": "trial", "can_run": True, "can_export": False, "can_edit": False,
        "plan": None, "licensee": None, "expires_on": None, "days_left": None, "lifetime": False, "reason": "",
        "device": device_code(), "checked_at": _now_iso(),
        "trial": None, "licensed_key_tail": None,
    }
    try:
        with _STATE_LOCK:
            key = _read_license()
            licensed = _licensed_status(key) if key else None
            out["trial"] = _trial_status()
            if licensed:
                out.update({k: v for k, v in licensed.items() if k != "reason"})
                out["reason"] = licensed.get("reason", "")
                out["can_run"] = licensed["state"] == "licensed"
                out["can_export"] = out["can_run"]
                out["can_edit"] = out["can_run"]
                out["licensed_key_tail"] = "…" + key[-4:] if key else None
                return out
            out["state"] = "trial" if not out["trial"]["reason"] else "expired"
            out["can_run"] = not out["trial"]["reason"]
            out["can_export"] = False
            out["can_edit"] = False
            out["reason"] = out["trial"]["reason"]
            out["days_left"] = out["trial"]["days_left"]
            return out
    except Exception as exc:  # noqa: BLE001  授权状态坏了也不能让软件白嫖：失败关闭并提示
        logger.error("读取授权状态失败：%s", exc)
        out.update({"state": "expired", "can_run": False, "can_export": False, "can_edit": False,
                    "reason": "授权状态读取失败，请重启软件或联系作者"})
        return out


def _blocked_message(st: Dict[str, Any], action: str) -> str:
    if st.get("state") == "trial":
        return (f"{action}需要先激活正式授权：当前是试用版（还可试用 "
                f"{st.get('trial', {}).get('days_left', 0)} 天 / {st.get('trial', {}).get('runs_left', 0)} 次），"
                f"试用期内可以在软件里查看记录与报告，但不支持下载、导出或编辑；"
                f"激活授权码后立即解锁。请在左侧「授权」页输入授权码或点击购买。")
    return (f"{action}需要有效授权：{st.get('reason') or '授权无效'}。"
            f"已有记录和报告仍可在软件内查看；请在左侧「授权」页输入授权码或点击购买解锁下载、导出与编辑。")


def require_active(action: str = "这项操作") -> Dict[str, Any]:
    """消耗数据额度 / 调用模型的入口统一走这里；到期后抛 402，历史数据仍可查看。"""
    st = status()
    if st["can_run"]:
        return st
    raise HTTPException(status_code=402, detail=_blocked_message(st, action))


def require_licensed(action: str = "这项操作") -> Dict[str, Any]:
    """下载报告/数据、导出、编辑/删除记录等正式授权能力；试用期内抛 402 引导购买。"""
    st = status()
    if st["state"] == "licensed":
        return st
    raise HTTPException(status_code=402, detail=_blocked_message(st, action))


def consume_run(action: str = "发起选品运行") -> bool:
    """在锁内检查并可试用地扣一次运行次数；返回是否扣了试用次数。

    放到真正发起运行之前调用，避免两个并发请求同时通过「还剩 1 次」检查。
    """
    with _STATE_LOCK:
        st = status()
        if not st["can_run"]:
            raise HTTPException(status_code=402, detail=_blocked_message(st, action))
        if st["state"] != "trial":
            return False
        data, meta = _load_trial_state(create=True)
        if data is None or data.get("tampered") or meta.get("tampered"):
            raise HTTPException(status_code=402, detail=f"{action}需要有效授权：检测到试用状态异常，试用已停止。请在「授权」页激活正式授权码。")
        trial = st.get("trial") or {}
        if not trial.get("days_left") or not trial.get("runs_left"):
            raise HTTPException(status_code=402, detail=_blocked_message(st, action))
        data = dict(data)
        data["runs_used"] = int(data.get("runs_used") or 0) + 1
        data["last_run_at"] = _now_iso()
        data["last_seen"] = _today().isoformat()
        _persist_trial(data)
        return True


def refund_run() -> None:
    """启动任务在真正落库前就失败时，把刚扣的那一次退回去。"""
    with _STATE_LOCK:
        data, meta = _load_trial_state(create=True)
        if data is None or data.get("tampered") or meta.get("tampered"):
            return
        used = int(data.get("runs_used") or 0)
        if used <= 0:
            return
        data = dict(data)
        data["runs_used"] = used - 1
        _persist_trial(data)


def note_run() -> None:
    """成功发起一次选品运行后扣一次试用次数；已授权不计数（兼容旧调用）。"""
    with _STATE_LOCK:
        if status()["state"] != "trial":
            return
        data, meta = _load_trial_state(create=True)
        if data is None or data.get("tampered") or meta.get("tampered"):
            return
        data = dict(data)
        data["runs_used"] = int(data.get("runs_used") or 0) + 1
        data["last_run_at"] = _now_iso()
        data["last_seen"] = _today().isoformat()
        _attempt_trial_write(lambda: _persist_trial(data))


# ---------------- 卡密在线核销 ----------------

def is_card_key(text: str) -> bool:
    return re.sub(r"\s+", "", text or "").upper().startswith(CARD_PREFIX)


def redeem_card_key(card_key: str) -> str:
    """把链动小铺卡密 + 本机设备码发给官网核销，换回设备绑定的 XZ1 授权码。"""
    card = re.sub(r"\s+", "", card_key or "").upper()
    payload = json.dumps({
        "card_key": card,
        "machine_id": device_code(),
        "os_platform": platform.system() or "Unknown",
    }).encode("utf-8")
    req = urllib.request.Request(
        CARD_REDEEM_URL, data=payload, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8",
                 "Accept": "application/json",
                 "User-Agent": "AIXuanPinZhiKu/selection-lab"},
    )
    try:
        with urllib.request.urlopen(req, timeout=CARD_REDEEM_TIMEOUT) as res:
            body = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            raw = ""
        detail = ""
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                detail = str(parsed.get("detail") or "")
        except Exception:  # noqa: BLE001
            detail = ""
        head = raw[:2000].lower()
        is_challenge_page = head.lstrip().startswith("<!doctype") or "<html" in head or "just a moment" in head
        if exc.code == 503:
            # 官网核销未启用/维护中：给出人工发码兜底，不把卡密丢掉。
            raise HTTPException(
                status_code=503,
                detail=(detail or "授权服务器暂时不可用") +
                       f" 也可以把卡密和本机设备码 {device_code()} 发给作者微信/QQ 229003618 人工发码。",
            ) from exc
        if 400 <= exc.code < 500 and detail and not is_challenge_page:
            raise HTTPException(status_code=exc.code, detail=detail) from exc
        # 403/429 可能是 Cloudflare 人机验证网页而不是卡密错误，不能误报成「卡密无效」。
        raise HTTPException(
            status_code=503,
            detail=(f"授权服务器暂时不可用或触发了网页安全验证（HTTP {exc.code}），请稍后重试；"
                    f"也可以把卡密和本机设备码 {device_code()} 发给作者微信/QQ 229003618 人工发码。"),
        ) from exc
    except Exception as exc:  # noqa: BLE001  网络/超时/JSON 错误
        raise HTTPException(
            status_code=503,
            detail=(f"连接授权服务器失败（{type(exc).__name__}）。请检查网络后重试；"
                    f"也可以把卡密和本机设备码 {device_code()} 发给作者微信/QQ 229003618 人工发码。"),
        ) from exc
    key = str(body.get("license_key") or "").strip() if isinstance(body, dict) else ""
    if not key:
        raise HTTPException(status_code=502,
                            detail="授权服务器没有返回有效授权码，请把卡密和本机设备码发给作者处理。")
    return key


def _save_license_key(key: str, payload: Dict[str, Any], exp: date) -> Dict[str, Any]:
    from app.core.jsonio import write_json
    lifetime = exp == date(9999, 12, 31) or str(payload.get("p") or "").lower() in _LIFETIME_PLANS
    write_json(_license_file(), {
        "key": key,
        "activated_at": _now_iso(),
        "licensee": str(payload.get("n") or ""),
        "expires_on": None if lifetime else exp.isoformat(),
        "lifetime": lifetime,
    }, private=True)
    return status()


def activate(text: str) -> Dict[str, Any]:
    """校验并保存授权码 / 在线核销卡密。失败时抛 400/4xx/5xx（把原因原样给用户）。"""
    raw = re.sub(r"\s+", "", text or "")
    if is_card_key(raw):
        card = raw.upper()
        if len(card) < 12:
            raise HTTPException(status_code=400, detail="卡密不完整，请整段复制链动小铺订单里的激活卡密")
        key = redeem_card_key(card)
    else:
        key = raw

    payload, error = decode_key(key)
    if payload is None:
        raise HTTPException(status_code=400, detail=error)
    bound = normalize_device(str(payload.get("d") or ""))
    if bound and bound != normalize_device(device_code()):
        raise HTTPException(
            status_code=400,
            detail=(f"这个授权码绑定的是另一台电脑（{payload.get('d')}），本机设备码是 "
                    f"{device_code()}。请把本机设备码发给发码人换一个码。"),
        )
    exp = date.fromisoformat(str(payload["e"]))
    is_lifetime = exp == date(9999, 12, 31) or str(payload.get("p") or "").lower() in _LIFETIME_PLANS
    if not is_lifetime and (exp - _today()).days < 0:
        raise HTTPException(status_code=400,
                            detail=f"这个授权码已于 {exp.isoformat()} 到期，请找发码人续期")
    key = re.sub(r"\s+", "", key or "")
    with _STATE_LOCK:
        logger.info("授权已激活：%s（%s）", payload.get("n") or "未署名",
                    "一次性买断 · 永久有效" if is_lifetime else f"到期 {exp.isoformat()}")
        return _save_license_key(key, payload, exp)


def deactivate() -> Dict[str, Any]:
    """清掉本机授权码（换码 / 退机时用）。"""
    with _STATE_LOCK:
        path = _license_file()
        for target in (path, path.with_name(path.name + ".bak")):
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                raise HTTPException(status_code=500, detail=f"删除授权文件失败：{exc}") from exc
    return status()


def trial_meta() -> Dict[str, Any]:
    return {"days": TRIAL_DAYS, "runs": TRIAL_RUNS}
