import ipaddress

from fastapi import Request


def _parse_valid_ip(raw_candidate: str | None) -> str | None:
    if raw_candidate is None:
        return None
    cleaned = raw_candidate.strip()
    if not cleaned:
        return None
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def extract_client_ip(request: Request, trust_proxy_headers: bool) -> str:
    direct_host = (
        request.client.host.strip() if request.client is not None and request.client.host else ""
    ) or "unknown"

    if not trust_proxy_headers:
        return direct_host

    cf_ip = _parse_valid_ip(request.headers.get("CF-Connecting-IP"))
    if cf_ip is not None:
        return cf_ip

    xff_header = request.headers.get("X-Forwarded-For")
    if xff_header:
        leftmost = xff_header.split(",", 1)[0]
        xff_ip = _parse_valid_ip(leftmost)
        if xff_ip is not None:
            return xff_ip

    return direct_host
