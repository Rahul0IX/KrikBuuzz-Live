"""Who is on the other end of a request, for per-address limits.

Behind a proxy (Render, nginx) the TCP peer is the proxy, and the real address arrives in
X-Forwarded-For. Each proxy appends the address it saw to the END of that header, so only the entries
the operator's own proxies added can be trusted; everything to their left is whatever the client chose
to send. With TRUSTED_PROXY_HOPS=1 (the default, one proxy in front) that is the last entry. Set it to
0 when nothing sits in front of the app, so a forged header is ignored altogether."""
from fastapi import Request

from .config import settings


def client_ip(request: Request, hops: int | None = None) -> str:
    hops = settings.trusted_proxy_hops if hops is None else hops
    peer = request.client.host if request.client else "unknown"
    if hops <= 0:
        return peer
    values = request.headers.getlist("x-forwarded-for") if hasattr(request.headers, "getlist") \
        else [request.headers.get("x-forwarded-for", "")]
    parts = [p.strip() for v in values for p in v.split(",") if p.strip()]
    if len(parts) < hops:
        return peer          # the header is missing or shorter than the proxies in front: do not guess
    return parts[-hops][:64]
