import ipaddress
import socket
from urllib.parse import urlparse, urljoin
import requests


def public_url(url):
    p = urlparse(str(url))
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise ValueError("올바르지 않은 웹 주소")
    addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("문서 수집은 공개 웹 주소만 지원합니다")


def fetch_public(url, limit=2_000_000):
    for _ in range(6):
        public_url(url)
        with requests.get(str(url), timeout=(6, 18), allow_redirects=False, stream=True,
                          headers={"User-Agent": "CustomerAIReport/1.0 (public research)"}) as r:
            if r.is_redirect:
                url = urljoin(str(url), r.headers["Location"])
                continue
            r.raise_for_status()
            content_type = r.headers.get("Content-Type", "").lower()
            if content_type and not any(x in content_type for x in ("html", "xml", "text/")):
                raise ValueError("HTML/XML 문서만 지원합니다")
            chunks, size = [], 0
            for chunk in r.iter_content(65536):
                size += len(chunk)
                if size > limit:
                    raise ValueError("수집 문서 크기 제한 초과")
                chunks.append(chunk)
            return b"".join(chunks), str(r.url)
    raise ValueError("문서 리디렉션 횟수 초과")

