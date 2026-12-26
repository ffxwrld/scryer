import asyncio
import ipaddress
import logging
import posixpath
import re
import socket
import urllib.parse
from typing import Literal

import httpx
import structlog

from scryer.schemas.anomaly import AnomalyEventDTO, DeliveryStatus

logger = structlog.get_logger(__name__)

_DISCORD_ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        "discord.com",
        "discordapp.com",
        "canary.discord.com",
        "ptb.discord.com",
    }
)
_TELEGRAM_ALLOWED_HOSTS: frozenset[str] = frozenset({"api.telegram.org"})
_FORBIDDEN_TOKEN_CHARS: frozenset[str] = frozenset({"/", "\\", "@", "?", "#", "%", ";", "&"})
_DISCORD_PATH_SECRET_RE = re.compile(r"/api/webhooks/[^\s\"'<>]+")
_TELEGRAM_PATH_SECRET_RE = re.compile(r"/bot[^\s\"'/<>?#]+")


class _HttpxSecretRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        redacted = _DISCORD_PATH_SECRET_RE.sub("/api/webhooks/[REDACTED]", message)
        redacted = _TELEGRAM_PATH_SECRET_RE.sub("/bot[REDACTED]", redacted)
        record.msg = redacted
        record.args = None
        return True


def _install_httpx_log_guard() -> None:
    httpx_logger = logging.getLogger("httpx")
    if httpx_logger.level == logging.NOTSET:
        httpx_logger.setLevel(logging.WARNING)
    if not any(isinstance(f, _HttpxSecretRedactingFilter) for f in httpx_logger.filters):
        httpx_logger.addFilter(_HttpxSecretRedactingFilter())


_install_httpx_log_guard()


class SsrfValidationError(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _validate_telegram_bot_token(bot_token: str) -> str:
    cleaned = bot_token.strip()
    if not cleaned:
        raise SsrfValidationError("invalid_bot_token")
    if ".." in cleaned:
        raise SsrfValidationError("invalid_bot_token")
    if any(
        ch in _FORBIDDEN_TOKEN_CHARS or ch.isspace() or ord(ch) < 32 or ord(ch) == 127
        for ch in cleaned
    ):
        raise SsrfValidationError("invalid_bot_token")
    return cleaned


async def validate_webhook_url(
    url: str,
    *,
    provider: Literal["discord", "telegram"],
) -> str:
    cleaned = url.strip()
    if not cleaned:
        raise SsrfValidationError("empty_url")
    if "\\" in cleaned:
        raise SsrfValidationError("invalid_path_traversal")

    parsed = urllib.parse.urlsplit(cleaned)
    try:
        port = parsed.port
    except ValueError as exc:
        raise SsrfValidationError("invalid_port") from exc

    if parsed.scheme != "https":
        raise SsrfValidationError("https_required")
    if parsed.username is not None or parsed.password is not None:
        raise SsrfValidationError("userinfo_not_allowed")
    if not parsed.hostname:
        raise SsrfValidationError("missing_hostname")
    if port not in (None, 443):
        raise SsrfValidationError("invalid_port")

    host = parsed.hostname.rstrip(".").lower()
    if not host:
        raise SsrfValidationError("missing_hostname")

    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise SsrfValidationError("ip_literal_not_allowed")

    unquoted_path = urllib.parse.unquote(parsed.path)
    if "\\" in parsed.path or "\\" in unquoted_path:
        raise SsrfValidationError("invalid_path_traversal")
    if any(seg in {".", ".."} for seg in parsed.path.split("/")):
        raise SsrfValidationError("invalid_path_traversal")
    if any(seg in {".", ".."} for seg in unquoted_path.split("/")):
        raise SsrfValidationError("invalid_path_traversal")
    normalized_path = posixpath.normpath(unquoted_path)

    if provider == "discord":
        if host not in _DISCORD_ALLOWED_HOSTS:
            raise SsrfValidationError("host_not_allowlisted")
        if (
            not parsed.path.startswith("/api/webhooks/")
            or not unquoted_path.startswith("/api/webhooks/")
            or not normalized_path.startswith("/api/webhooks/")
        ):
            raise SsrfValidationError("invalid_discord_webhook_path")
    elif provider == "telegram":
        if host not in _TELEGRAM_ALLOWED_HOSTS:
            raise SsrfValidationError("host_not_allowlisted")
        if (
            not parsed.path.startswith("/bot")
            or not unquoted_path.startswith("/bot")
            or not normalized_path.startswith("/bot")
        ):
            raise SsrfValidationError("invalid_telegram_path")
    else:
        raise SsrfValidationError("unsupported_provider")

    loop = asyncio.get_running_loop()
    try:
        addr_infos = await loop.getaddrinfo(
            host,
            port or 443,
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise SsrfValidationError("dns_resolution_failed") from exc

    if not addr_infos:
        raise SsrfValidationError("dns_empty_result")

    resolved_ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            raise SsrfValidationError("invalid_sockaddr")
        raw_ip = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise SsrfValidationError("invalid_resolved_ip") from exc
        target_ip: ipaddress.IPv4Address | ipaddress.IPv6Address = (
            ip.ipv4_mapped
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None
            else ip
        )
        resolved_ips.append(target_ip)

    if not all(
        target_ip.is_global
        and not target_ip.is_multicast
        and not target_ip.is_private
        and not target_ip.is_loopback
        and not target_ip.is_link_local
        and not target_ip.is_reserved
        and not target_ip.is_unspecified
        for target_ip in resolved_ips
    ):
        raise SsrfValidationError("non_global_resolved_ip")

    return cleaned


def _format_alert_text(event: AnomalyEventDTO) -> str:
    z_part = format(event.z_score, "f") if event.z_score is not None else "N/A"
    metric_part = format(event.metric_value, "f")
    return (
        f"[{event.severity}] {event.anomaly_type} {event.symbol}\n"
        f"metric={metric_part} z_score={z_part} detected_at={event.detected_at}"
    )


async def send_discord_alert(
    client: httpx.AsyncClient,
    webhook_url: str,
    event: AnomalyEventDTO,
    *,
    timeout_seconds: float = 5.0,
) -> DeliveryStatus:
    _install_httpx_log_guard()
    try:
        validated_url = await validate_webhook_url(webhook_url, provider="discord")
    except SsrfValidationError as exc:
        logger.warning(
            "webhook_ssrf_rejected",
            provider="discord",
            anomaly_id=event.id,
            reason=exc.reason,
        )
        return "FAILED"

    payload = {"content": _format_alert_text(event)}
    try:
        response = await client.post(
            validated_url,
            json=payload,
            follow_redirects=False,
            timeout=timeout_seconds,
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "webhook_delivery_http_error",
            provider="discord",
            anomaly_id=event.id,
            error_type=type(exc).__name__,
        )
        return "FAILED"

    if 200 <= response.status_code < 300:
        return "SENT"

    logger.warning(
        "webhook_delivery_bad_status",
        provider="discord",
        anomaly_id=event.id,
        status_code=response.status_code,
    )
    return "FAILED"


async def send_telegram_alert(
    client: httpx.AsyncClient,
    bot_token: str,
    chat_id: str,
    event: AnomalyEventDTO,
    *,
    timeout_seconds: float = 5.0,
) -> DeliveryStatus:
    _install_httpx_log_guard()
    clean_chat_id = chat_id.strip()
    if not clean_chat_id:
        logger.warning(
            "webhook_ssrf_rejected",
            provider="telegram",
            anomaly_id=event.id,
            reason="invalid_chat_id",
        )
        return "FAILED"

    try:
        clean_token = _validate_telegram_bot_token(bot_token)
        url = f"https://api.telegram.org/bot{clean_token}/sendMessage"
        validated_url = await validate_webhook_url(url, provider="telegram")
    except SsrfValidationError as exc:
        logger.warning(
            "webhook_ssrf_rejected",
            provider="telegram",
            anomaly_id=event.id,
            reason=exc.reason,
        )
        return "FAILED"

    payload = {
        "chat_id": clean_chat_id,
        "text": _format_alert_text(event),
    }
    try:
        response = await client.post(
            validated_url,
            json=payload,
            follow_redirects=False,
            timeout=timeout_seconds,
        )
    except httpx.HTTPError as exc:
        logger.warning(
            "webhook_delivery_http_error",
            provider="telegram",
            anomaly_id=event.id,
            error_type=type(exc).__name__,
        )
        return "FAILED"

    if 200 <= response.status_code < 300:
        return "SENT"

    logger.warning(
        "webhook_delivery_bad_status",
        provider="telegram",
        anomaly_id=event.id,
        status_code=response.status_code,
    )
    return "FAILED"
