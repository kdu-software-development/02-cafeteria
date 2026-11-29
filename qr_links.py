"""Build a phone-accessible link even when the PC uses localhost."""
import ipaddress
import re
import socket
from urllib.parse import urlencode, urlsplit

from werkzeug.serving import get_interface_ip

CODE_PATTERN = re.compile(r"[A-Za-z0-9_-]{20,120}\Z")


def valid_ticket_code(code):
    return bool(isinstance(code, str) and CODE_PATTERN.fullmatch(code))


def ticket_scan_url(code, request_origin, public_origin=""):
    if not valid_ticket_code(code):
        raise ValueError("Invalid ticket code")
    origin = urlsplit(public_origin or request_origin)
    if (origin.scheme not in {"http", "https"} or not origin.hostname
            or origin.username or origin.password or origin.query or origin.fragment
            or origin.path not in {"", "/"}):
        raise ValueError("CAFETERIA_PUBLIC_URL must be an HTTP(S) origin")
    hostname = origin.hostname
    authority = origin.netloc
    if hostname in {"localhost", "127.0.0.1", "0.0.0.0", "::1", "::"}:
        # Use the same LAN address that Flask prints when listening on 0.0.0.0.
        hostname = get_interface_ip(socket.AF_INET)
        address = ipaddress.ip_address(hostname)
        if address.is_loopback or address.is_unspecified:
            raise ValueError("휴대폰 접속 주소를 CAFETERIA_PUBLIC_URL로 지정해 주세요.")
        authority = hostname + (f":{origin.port}" if origin.port else "")
    return f"{origin.scheme}://{authority}/admin/scan?{urlencode({'code': code})}"
