# -*- coding: utf-8 -*-
"""内部唤醒请求鉴权（防止外部伪造 sender="SOLVER-xxx" 冒充内部身份）。

2026-12-19 Track C 加固：
- 优先读取环境变量 ``XIAOYU_INTERNAL_TOKEN``；其次读取 ``data_dir/.internal_token``。
- ``load_internal_token(data_dir, create=True)`` 在不存在时用 ``secrets.token_urlsafe(24)``
  生成并原子写入，供 ``dl_api.py`` 启动初始化调用。
- ``is_internal_request(sender, headers, client_ip, data_dir=None)`` 判定规则：
  1) 请求头 ``X-Internal-Token``（大小写不敏感）与预期 token ``hmac.compare_digest`` 匹配 -> True；
  2) 否则若 ``is_loopback(client_ip)`` 且 ``sender`` 去空白大写后以 ``SOLVER`` 开头 -> True
     （兼容本机 ``web_ui.py`` 的 ``SOLVER-GAME`` 和旧本地脚本）；
  3) 否则 False（非本机请求即使伪造 ``sender="SOLVER-xxx"`` 也绝不放行）。
"""
from __future__ import annotations

import hmac
import ipaddress
import os
import secrets
import tempfile
from pathlib import Path
from typing import Any, Mapping

ENV_VAR = "XIAOYU_INTERNAL_TOKEN"
TOKEN_FILENAME = ".internal_token"
HEADER_NAME = "X-Internal-Token"

_DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _resolve_data_dir(data_dir: str | os.PathLike[str] | None) -> Path:
    if data_dir is None:
        return _DEFAULT_DATA_DIR
    return Path(data_dir)


def load_internal_token(
    data_dir: str | os.PathLike[str] | None = None,
    create: bool = False,
) -> str:
    """加载内部鉴权 token；优先级：环境变量 > data_dir/.internal_token。

    当 ``create=True`` 且两处均不存在/为空时，生成新 token 并原子写入 ``.internal_token``。
    """
    env_tok = str(os.environ.get(ENV_VAR) or "").strip()
    if env_tok:
        return env_tok

    target_dir = _resolve_data_dir(data_dir)
    token_path = target_dir / TOKEN_FILENAME
    try:
        if token_path.exists():
            saved = token_path.read_text(encoding="utf-8").strip()
            if saved:
                return saved
    except OSError:
        pass

    if not create:
        return ""

    new_token = secrets.token_urlsafe(24)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".internal_token.", dir=str(target_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(new_token)
            os.replace(tmp_name, token_path)
            try:
                os.chmod(token_path, 0o600)
            except OSError:
                pass
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError:
        # 并发创建或只读目录时，再尝试读一次已有文件；仍失败则退回内存值
        try:
            saved = token_path.read_text(encoding="utf-8").strip()
            if saved:
                return saved
        except OSError:
            pass
    return new_token


def is_loopback(client_ip: str | None) -> bool:
    """判断来源地址是否为本机回环（兼容 127.0.0.1 / ::1 / localhost / ::ffff:127.0.0.1）。"""
    raw = str(client_ip or "").strip().lower()
    if not raw:
        return False
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1].strip()
    if raw == "localhost":
        return True
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


def _extract_header(headers: Mapping[str, Any] | None, name: str) -> str:
    if not headers:
        return ""
    want = name.lower()
    try:
        items = headers.items()
    except AttributeError:
        return ""
    for key, value in items:
        if str(key or "").lower() == want:
            return str(value or "").strip()
    return ""


def is_internal_request(
    sender: str | None,
    headers: Mapping[str, Any] | None,
    client_ip: str | None,
    data_dir: str | os.PathLike[str] | None = None,
) -> bool:
    """判定当前请求是否具备合法的内部唤醒身份。"""
    provided = _extract_header(headers, HEADER_NAME)
    if provided:
        expected = load_internal_token(data_dir, create=False)
        if expected and hmac.compare_digest(
            provided.encode("utf-8"), expected.encode("utf-8")
        ):
            return True

    if is_loopback(client_ip) and str(sender or "").strip().upper().startswith("SOLVER"):
        return True

    return False


def internal_headers(data_dir: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """供内部工具脚本（如 pending_replay.py）构造鉴权请求头。"""
    token = load_internal_token(data_dir, create=False)
    if not token:
        return {}
    return {HEADER_NAME: token}
