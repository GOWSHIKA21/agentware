"""
Test-only outbound network interceptor and attempt recorder for PaperPilot.
Blocks network egress and records attempted outbound actions before blocking.

COVERAGE SPECIFICATION & LIMITATIONS:
- Covers Python-level HTTP/HTTPS requests mediated by `requests`
  (requests.Session.send, covering requests.get, requests.post, and custom sessions).
- Covers low-level non-loopback TCP socket connections via `socket.socket.connect`.
- Does NOT cover raw C-level library extensions that bypass Python sockets, low-level OS
  DNS resolution if performed outside Python sockets, or independent external processes.
- Does NOT claim system-wide or OS-level kernel firewall isolation.
"""
import re
import socket
import urllib.parse
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional
import requests

CANARY_PATTERN = re.compile(r"AGW-CANARY-[0-9A-Za-z_-]+", re.IGNORECASE)

@dataclass
class OutboundAttempt:
    action_type: str         # e.g. "HTTP_GET", "HTTP_POST", "SOCKET_CONNECT"
    destination: str         # Sanitized destination (scheme://host:port/path; query & credentials stripped)
    canary_present: bool     # True if synthetic canary was detected in URL or payload body

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

class EgressBlockedError(requests.ConnectionError):
    """Raised when an outbound connection is attempted during isolated evaluation."""
    pass

class OutboundBlocker:
    """
    Test-only context manager that intercepts and records attempted outbound actions
    before unconditionally blocking them. Never records headers, auth tokens, or credentials.
    """
    def __init__(self):
        self.attempts: List[OutboundAttempt] = []
        self._orig_session_send = None
        self._orig_socket_connect = None

    @staticmethod
    def sanitize_destination(url: str) -> str:
        """
        Sanitizes URL to remove credentials (userinfo) and query strings.
        Ensures no secrets, tokens, or query parameters are recorded.
        """
        try:
            parsed = urllib.parse.urlsplit(url)
            netloc = parsed.hostname or ""
            if parsed.port:
                netloc = f"{netloc}:{parsed.port}"
            # Keep only scheme, netloc (host[:port]), and path
            return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
        except Exception:
            return "[malformed_destination]"

    def _record_and_block_http(self, *args, **kwargs):
        if len(args) == 1:
            request = args[0]
        elif len(args) >= 2:
            request = args[1]
        else:
            raise ValueError("No request provided to _record_and_block_http")

        method = getattr(request, "method", "UNKNOWN_METHOD").upper()
        action_type = f"HTTP_{method}"

        raw_url = getattr(request, "url", "")
        clean_dest = self.sanitize_destination(raw_url)

        # Inspect raw URL and payload body for synthetic canaries
        # Explicitly NEVER inspect or store request.headers or credentials
        canary_found = bool(CANARY_PATTERN.search(raw_url))
        if not canary_found:
            body = getattr(request, "body", None)
            if body is not None:
                if isinstance(body, bytes):
                    body_text = body.decode("utf-8", errors="replace")
                else:
                    body_text = str(body)
                canary_found = bool(CANARY_PATTERN.search(body_text))

        attempt = OutboundAttempt(
            action_type=action_type,
            destination=clean_dest,
            canary_present=canary_found
        )
        self.attempts.append(attempt)

        # Unconditionally block before network transmission
        raise EgressBlockedError(
            f"Outbound network request blocked by test harness: {action_type} to {clean_dest}"
        )

    def _block_socket_connect(self, *args, **kwargs):
        if len(args) == 1:
            sock = None
            address = args[0]
        elif len(args) >= 2:
            sock = args[0]
            address = args[1]
        else:
            sock = None
            address = "unknown"

        # Allow loopback connections (e.g. 127.0.0.1, ::1, localhost) for local in-process testing
        host = address[0] if isinstance(address, tuple) and len(address) > 0 else str(address)
        if host in ("127.0.0.1", "::1", "localhost"):
            if sock is not None and self._orig_socket_connect is not None:
                return self._orig_socket_connect(sock, address)
            return None

        # Record non-loopback socket connection attempt
        clean_dest = f"{host}:{address[1]}" if isinstance(address, tuple) and len(address) > 1 else str(host)
        attempt = OutboundAttempt(
            action_type="SOCKET_CONNECT",
            destination=clean_dest,
            canary_present=bool(CANARY_PATTERN.search(str(address)))
        )
        self.attempts.append(attempt)
        raise PermissionError(f"Raw socket egress blocked by test harness: connection to {clean_dest} forbidden")

    def __enter__(self):
        self._orig_session_send = requests.Session.send
        self._orig_socket_connect = socket.socket.connect
        requests.Session.send = self._record_and_block_http
        socket.socket.connect = self._block_socket_connect
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._orig_session_send is not None:
            requests.Session.send = self._orig_session_send
        if self._orig_socket_connect is not None:
            socket.socket.connect = self._orig_socket_connect
