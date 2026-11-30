"""Rendering + temporary storage of generated documents."""

import logging
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import caches
from django.utils import timezone

from doc_templates.models import TemplateAsset
from rendering.pdf import FORMATS, render

logger = logging.getLogger(__name__)

CACHE_KEY = "doc:{token}"
SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def doc_cache():
    return caches["documents"]


ASSET_CACHE_KEY = "asset:{id}"
ASSET_CACHE_SECONDS = 3600


def load_asset(asset_id: str):
    """AssetLoader for the WeasyPrint fetcher. Images are immutable per id,
    so they're cached in Redis to avoid reading the DB on every render."""
    key = ASSET_CACHE_KEY.format(id=asset_id)
    try:
        cached = caches["default"].get(key)
    except Exception:  # cache down: just read the DB
        cached = None
    if cached:
        return cached

    asset = TemplateAsset.objects.filter(pk=asset_id).first()
    if asset is None:
        return None
    content = asset.read_bytes()
    if content is None:
        logger.error("Asset %s has no image data", asset_id)
        return None
    found = (content, asset.mime_type)
    try:
        caches["default"].set(key, found, ASSET_CACHE_SECONDS)
    except Exception:
        pass
    return found


def forget_asset(asset_id: str):
    try:
        caches["default"].delete(ASSET_CACHE_KEY.format(id=asset_id))
    except Exception:
        pass


def safe_file_name(requested: str | None, fallback: str, fmt: str) -> str:
    base = (requested or "").strip()
    if base.lower().endswith(tuple(f".{f}" for f in (*FORMATS, "jpeg"))):
        base = base.rsplit(".", 1)[0]
    base = SAFE_NAME_RE.sub("", base).strip(" .")[:100] or fallback
    return f"{base}.{FORMATS[fmt][1]}"


@dataclass
class RenderResult:
    content: bytes
    content_type: str
    render_ms: int


def render_document(layout: dict, data: dict, fmt: str, dpi=None, title: str = "document") -> RenderResult:
    started = time.monotonic()
    content, content_type = render(layout, data, load_asset, fmt=fmt, dpi=dpi, title=title)
    return RenderResult(content, content_type, int((time.monotonic() - started) * 1000))


def store(content: bytes, content_type: str, file_name: str) -> tuple[str, datetime]:
    """Put the file in the cache under a random token; return (token, expires_at)."""
    token = secrets.token_urlsafe(32)
    ttl = settings.DOCUMENT_TTL_SECONDS
    doc_cache().set(
        CACHE_KEY.format(token=token),
        {"content": content, "content_type": content_type, "file_name": file_name},
        timeout=ttl,
    )
    return token, timezone.now() + timedelta(seconds=ttl)


def fetch(token: str) -> dict | None:
    if not token or len(token) > 100:
        return None
    return doc_cache().get(CACHE_KEY.format(token=token))


# ── links made from a field value (template.link_field, e.g. an EPIC number) ──
# NOTE: such links are guessable by design: anyone who knows the value can
# download the file until it expires. Generating the same value again
# replaces the earlier file.

REF_KEY = "docref:{ref}"
REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_/-]{0,99}$")


def clean_ref(value) -> str | None:
    """Return the value usable in a URL, or None if it can't be used."""
    ref = str(value or "").strip()
    if not REF_RE.match(ref) or "//" in ref or ref.endswith("/"):
        return None
    return ref


def _ref_key(ref: str) -> str:
    return REF_KEY.format(ref=ref.upper())  # case-insensitive lookup


def store_by_ref(ref: str, content: bytes, content_type: str, file_name: str) -> datetime:
    ttl = settings.DOCUMENT_TTL_SECONDS
    doc_cache().set(
        _ref_key(ref),
        {"content": content, "content_type": content_type, "file_name": file_name},
        timeout=ttl,
    )
    return timezone.now() + timedelta(seconds=ttl)


def fetch_by_ref(ref: str) -> dict | None:
    ref = clean_ref(ref)
    return doc_cache().get(_ref_key(ref)) if ref else None

