"""Use CloudFront's headers for the client address and scheme.

CloudFront appends the viewer's IP to X-Forwarded-For but keeps whatever the client sent in front
of it, so the leftmost entry can be forged. CloudFront-Viewer-Address is set by CloudFront alone.
CloudFront talks to the origin over plain HTTP, and CloudFront-Forwarded-Proto says whether the
viewer used https, so generated links get the right scheme.
"""
from starlette.types import ASGIApp, Receive, Scope, Send


class CloudFrontHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = dict(scope["headers"])
            proto = headers.get(b"cloudfront-forwarded-proto")
            if proto in (b"http", b"https"):
                scope["scheme"] = proto.decode()
            viewer = headers.get(b"cloudfront-viewer-address")
            if viewer:
                # "ip:port", where an IPv6 ip itself contains colons
                host, _, port = viewer.decode().rpartition(":")
                if host:
                    scope["client"] = (host, int(port) if port.isdigit() else 0)
        await self.app(scope, receive, send)
