"""A client-credentials token for intakes the worker finalizes; no user is impersonated.

Without a token the platform finalizes an ingested intake but never starts its
approval workflow, so it would wait unseen. Partner API and Celery processes use
their own REGISTRY_*_AWE_{ENABLED,TOKEN_URL,CLIENT_ID,CLIENT_SECRET} prefix.
"""
import os
import time

import httpx

PREFIX = "REGISTRY_CELERY_WORKERS_AWE_"
PARTNER_PREFIX = "REGISTRY_PARTNER_API_AWE_"
_cache = {}


def _awe_prefix():
    """Use the service token settings for the running API or worker process."""
    if PARTNER_PREFIX + "ENABLED" in os.environ:
        return PARTNER_PREFIX
    return PREFIX


async def service_token():
    prefix = _awe_prefix()
    if os.environ.get(prefix + "ENABLED", "false").lower() not in ("true", "1", "yes"):
        return None
    url, client_id, secret = (os.environ.get(prefix + name, "").strip()
                              for name in ("TOKEN_URL", "CLIENT_ID", "CLIENT_SECRET"))
    if not all((url, client_id, secret)):
        raise RuntimeError("AWE service client credentials are incomplete: set " + prefix
                           + "TOKEN_URL, CLIENT_ID and CLIENT_SECRET, or " + prefix + "ENABLED=false")
    key = (url, client_id, secret)
    cached = _cache.get(key)
    if cached and cached[1] > time.monotonic() + 30:
        return cached[0]
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(url, data={"grant_type": "client_credentials",
                                                   "client_id": client_id, "client_secret": secret})
            response.raise_for_status()
            body = response.json()
        token = body["access_token"]
        lifetime = float(body.get("expires_in", 60))
        if not isinstance(token, str) or not token or lifetime <= 0:
            raise ValueError("Invalid token response")
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        # Responses and exceptions can carry credentials; give only a fixed reason.
        raise RuntimeError("AWE worker token acquisition failed: check the worker client and "
                           + prefix + "TOKEN_URL") from None
    _cache.clear()
    _cache[key] = (token, time.monotonic() + lifetime)
    return token
