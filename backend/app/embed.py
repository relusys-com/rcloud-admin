# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Which other sites may post the public form from a browser (task G2).

Two rules, both on the PUBLIC routes only (the form submit, the confirm page's calls and the small config the form reads):
  * CORS: a page on a listed origin may call them (the browser's preflight is answered, the answer carries that one origin, never `*`).
  * Origin check: a request that carries an Origin which is neither the portal's own host, nor the dev origins, nor a listed embed origin is refused 403 on
    those routes. A browser always sends Origin on a cross-site POST, so an unlisted site cannot post through a visitor's browser. (A script that is not a
    browser can send anything; the rate limits and CAPTCHA are what stop those.)
Admin routes are never opened to an embed origin: they keep the ordinary CORS list."""
from urllib.parse import urlsplit

from starlette.responses import PlainTextResponse, Response

PUBLIC_PREFIXES = ("/api/tenants/onboard", "/api/tenants/confirm", "/api/public/")


def is_public_path(path: str) -> bool:
    return any(path == p.rstrip("/") or path.startswith(p) for p in PUBLIC_PREFIXES)


class EmbedGuard:
    """ASGI middleware. `embed` and `own` are origins like https://www.example.com."""

    def __init__(self, app, embed: list[str], dev_origins: list[str]):
        self.app, self.embed, self.dev = app, set(embed), set(dev_origins)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not is_public_path(scope["path"]):
            return await self.app(scope, receive, send)
        h = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        origin = h.get("origin")
        if origin is None:                                           # not a browser cross-site call (same-origin GET, a script): the other limits apply
            return await self.app(scope, receive, send)
        host = h.get("host", "")
        own = urlsplit(origin).netloc.lower() == host.lower() and bool(host)
        allowed = origin in self.embed or origin in self.dev
        if not (own or allowed):
            return await Response("origin not allowed", status_code=403)(scope, receive, send)
        if scope["method"] == "OPTIONS":
            if not allowed:                                          # same-origin never needs a preflight; nothing to grant
                return await PlainTextResponse("", status_code=204)(scope, receive, send)
            return await Response(status_code=204, headers={
                "Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "GET, POST", "Access-Control-Allow-Headers": "content-type",
                "Access-Control-Max-Age": "600", "Vary": "Origin"})(scope, receive, send)

        async def send_with_cors(msg):
            if msg["type"] == "http.response.start" and allowed:
                headers = list(msg.get("headers", []))
                headers += [(b"access-control-allow-origin", origin.encode()), (b"vary", b"Origin")]
                msg = {**msg, "headers": headers}
            await send(msg)
        await self.app(scope, receive, send_with_cors)
