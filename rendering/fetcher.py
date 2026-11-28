"""Locked-down URL fetcher for WeasyPrint.

Only two kinds of URL may be loaded while rendering:
  - data:     (validated variable images, QR code SVGs)
  - asset://  (images uploaded through the asset API)
Everything else (http, https, file, ftp, ...) is refused, which prevents
SSRF and local file disclosure via a template or payload.
"""

import re
from collections.abc import Callable

from weasyprint.urls import URLFetcher, URLFetcherResponse

ASSET_RE = re.compile(r"^asset://(?P<id>[0-9a-fA-F-]{36})/?$")

# (asset_id) -> (bytes, mime_type) or None when it doesn't exist
AssetLoader = Callable[[str], tuple[bytes, str] | None]


class SafeURLFetcher(URLFetcher):
    def __init__(self, load_asset: AssetLoader, **kwargs):
        super().__init__(allowed_protocols={"data"}, allow_redirects=False, **kwargs)
        self._load_asset = load_asset

    def fetch(self, url, headers=None):
        if url.startswith("data:"):
            return super().fetch(url, headers)
        m = ASSET_RE.match(url)
        if m:
            found = self._load_asset(m["id"].lower())
            if found is None:
                raise ValueError(f"Unknown asset {m['id']}")
            body, mime = found
            return URLFetcherResponse(url, body=body, headers={"Content-Type": mime})
        raise ValueError(f"Blocked URL: {url[:100]}")
