"""httpx transport boundary with one cookie owner and decoded-body adaptation."""

import re
import urllib.request
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit
from urllib.request import getproxies_environment

import httpx

from korail_py_sdk.protocol.schema import load

if TYPE_CHECKING:
    from korail_py_sdk.models.records import KorailConfig

_fingerprint = load("fingerprint")
OKHTTP4_JA3 = _fingerprint["OKHTTP4_JA3"]
OKHTTP4_AKAMAI = _fingerprint["OKHTTP4_AKAMAI"]
OKHTTP4_EXTRA_FP = _fingerprint["OKHTTP4_EXTRA_FP"]


def validate_proxy(proxy: str | None) -> None:
    if proxy is None:
        return
    try:
        if not isinstance(proxy, str) or not proxy or re.search(r"\s", proxy):
            raise ValueError
        parsed = urlsplit(proxy)
        if parsed.scheme not in {"http", "https", "socks5", "socks5h"} or not parsed.hostname:
            raise ValueError
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError("Invalid proxy URL") from None


def env_proxy_url(url: httpx.URL | str | None = None) -> str | None:
    proxies = getproxies_environment()
    if url is not None:
        parsed = urlsplit(str(url))
        if parsed.hostname and getattr(urllib.request, "proxy_bypass_environment")(parsed.netloc, proxies):
            return None
        return proxies.get(parsed.scheme.lower()) or proxies.get("all")
    return proxies.get("https") or proxies.get("all")


class OkHttpTransport(httpx.BaseTransport):
    def __init__(self, proxy: str | None = None, *, use_env_proxy: bool = False) -> None:
        from curl_cffi import CurlOpt
        from curl_cffi.requests import Session

        self.proxy = proxy
        self._use_env_proxy = use_env_proxy
        options: dict[str, Any] = dict(
            ja3=OKHTTP4_JA3,
            akamai=OKHTTP4_AKAMAI,
            extra_fp=OKHTTP4_EXTRA_FP,
            discard_cookies=True,
            trust_env=False,
            curl_options={CurlOpt.TLS_STATUS_REQUEST: 1},
        )
        if proxy:
            options["proxies"] = {"http": proxy, "https": proxy}
        self._session = Session(**options)
        self._closed = False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        from curl_cffi import CurlError
        from curl_cffi.requests import exceptions as ce

        timeout = request.extensions.get("timeout", {}).get("read", 60.0)
        proxy = env_proxy_url(request.url) if self._use_env_proxy else None
        try:
            proxy_options: dict[str, Any] = {"proxy": proxy} if proxy else {}
            result = self._session.request(
                method=cast(Any, request.method),
                url=str(request.url),
                headers=[(k.decode("latin1"), v.decode("latin1")) for k, v in request.headers.raw],
                content=request.read(),
                timeout=timeout,
                allow_redirects=False,
                **proxy_options,
            )
        except ce.InvalidURL as error:
            raise httpx.InvalidURL("Invalid transport URL") from error
        except CurlError as error:
            kind = httpx.TransportError
            for curl_type, http_type in (
                (ce.ConnectTimeout, httpx.ConnectTimeout),
                (ce.ReadTimeout, httpx.ReadTimeout),
                (ce.ConnectionError, httpx.ConnectError),
            ):
                if isinstance(error, curl_type):
                    kind = http_type
                    break
            raise kind("Transport request failed", request=request) from error
        # curl has already decompressed content; forwarding its encoding headers
        # would make httpx try to decompress the bytes again.
        raw_headers = getattr(result.headers, "raw", None)
        pairs = raw_headers if raw_headers is not None else list(result.headers.items())
        pairs = [
            (k, v)
            for k, v in pairs
            if (k.decode("latin1") if isinstance(k, bytes) else k).lower()
            not in {"content-encoding", "content-length", "transfer-encoding"}
        ]
        return httpx.Response(result.status_code, headers=pairs, content=result.content, request=request)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._session.close()

    def __repr__(self) -> str:
        return f"{type(self).__name__}(closed={self._closed})"


def build_transport(
    config: "KorailConfig", transport: httpx.BaseTransport | None
) -> httpx.BaseTransport | None:
    if transport is not None and config.proxy is not None:
        raise ValueError("An explicit proxy cannot be combined with a custom transport")
    if transport is not None:
        return transport
    if config.transport_profile == "okhttp":
        return OkHttpTransport(config.proxy, use_env_proxy=config.proxy is None)
    if config.proxy is not None:
        try:
            return httpx.HTTPTransport(proxy=httpx.Proxy(config.proxy))
        except ImportError:
            raise ImportError("Install korail-py-SDK[socks] for SOCKS proxy support") from None
        except (ValueError, httpx.InvalidURL):
            raise ValueError("httpx rejected the proxy URL") from None
    return None
