"""Bounded public downloads; DNS is checked once and the socket uses that IP."""

from dataclasses import dataclass
import http.client
import ipaddress
import socket
import ssl
import time
import certifi
from urllib.parse import quote, urljoin, urlsplit, urlunsplit


class FetchError(ValueError):
    pass


@dataclass(frozen=True)
class Fetched:
    url: str
    mime: str
    data: bytes
    encoding: str = "utf-8"

    def text(self) -> str:
        try:
            return self.data.decode(self.encoding, errors="replace")
        except LookupError as exc:
            raise FetchError("页面使用不支持的文字编码；请补充文字稿。") from exc


class PublicConnection(http.client.HTTPConnection):
    def __init__(self, hostname, address, port, secure):
        super().__init__(hostname, port, timeout=15)
        self.address, self.secure = address, secure

    def connect(self):
        self.sock = socket.create_connection((self.address, self.port), self.timeout)
        if self.secure:
            try:
                self.sock = ssl.create_default_context(cafile=certifi.where()).wrap_socket(self.sock, server_hostname=self.host)
            except Exception:
                self.sock.close()
                raise


def public_target(url: str):
    try:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise FetchError("仅支持公开的 HTTP / HTTPS 链接。")
        if parts.username is not None or parts.password is not None:
            raise FetchError("链接不能包含账号或密码。")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if port != (443 if parts.scheme == "https" else 80):
            raise FetchError("公开链接仅支持标准 HTTP / HTTPS 端口。")
        hostname = parts.hostname.encode("idna").decode("ascii")
        if any(ord(char) < 33 for char in url) or "\\" in url:
            raise FetchError("链接包含无效字符。")
        try:
            literal = ipaddress.ip_address(hostname)
        except ValueError:
            literal = None
        addresses = [str(literal)] if literal else [row[4][0] for row in socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)]
        ips = [ipaddress.ip_address(address) for address in addresses]
        if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
            raise FetchError("仅支持公网地址，不能读取本机或内网链接。")
        return parts, hostname, port, addresses[0]
    except (ValueError, UnicodeError, OSError) as exc:
        if isinstance(exc, FetchError):
            raise
        raise FetchError("链接无效或域名无法解析。") from exc


def _request(parts, hostname, port, address, max_bytes):
    conn = PublicConnection(hostname, address, port, parts.scheme == "https")
    deadline = time.monotonic() + 30
    try:
        path = urlunsplit(("", "", quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~"), quote(parts.query, safe="%=&/?+:;,@!$'()*-._~"), ""))
        conn.request("GET", path, headers={"User-Agent": "Shiguang/1.0 public-material-reader", "Accept-Encoding": "identity"})
        response = conn.getresponse()
        headers = {key.lower(): value for key, value in response.getheaders()}
        if response.status != 200:
            return response.status, headers, b""
        if headers.get("content-encoding", "identity").lower() not in {"", "identity"}:
            raise FetchError("页面返回了不支持的压缩格式。")
        data = bytearray()
        while True:
            if time.monotonic() > deadline:
                raise FetchError("读取超时，请稍后重试或补充文字稿。")
            chunk = response.read(min(65536, max_bytes + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > max_bytes:
                raise FetchError(f"材料超过本次读取上限（{max_bytes // 1024 // 1024} MB）。")
        return response.status, headers, bytes(data)
    finally:
        conn.close()


def fetch_public(url: str, *, max_bytes: int = 2 * 1024 * 1024) -> Fetched:
    try:
        for _ in range(5):
            parts, hostname, port, address = public_target(url)
            status, headers, data = _request(parts, hostname, port, address, max_bytes)
            if status in {301, 302, 303, 307, 308} and headers.get("location"):
                url = urljoin(url, headers["location"])
                continue
            if status != 200:
                raise FetchError(f"页面读取失败（HTTP {status}）；可能需要登录、受访问限制或已失效。")
            content_type = headers.get("content-type", "application/octet-stream")
            encoding = "utf-8"
            for parameter in content_type.split(";")[1:]:
                key, _, value = parameter.strip().partition("=")
                if key.lower() == "charset":
                    encoding = value.strip('"\' ')
            return Fetched(url, content_type.split(";")[0].strip().lower(), data, encoding)
        raise FetchError("页面跳转次数过多。")
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        raise FetchError("网络连接或证书校验失败，请稍后重试。") from exc
