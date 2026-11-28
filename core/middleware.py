"""Local-access protection and security headers.

The server binds to 127.0.0.1, but other local programs (and web pages via DNS rebinding) could still
send requests. `atlas_serve` prints a launch URL with a random token; visiting it once stores an
authorised flag in the session. Every other request without that flag gets 403.
"""
import hmac

from django.conf import settings
from django.http import HttpResponseForbidden

from .tokens import current_token

EXEMPT_PREFIXES = ("/static/", "/favicon.ico", "/access/")


class LocalAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.ATLAS_REQUIRE_TOKEN or request.path.startswith(EXEMPT_PREFIXES):
            return self.get_response(request)
        tok = request.GET.get("token")
        if tok and hmac.compare_digest(tok, current_token()):
            request.session["atlas_ok"] = True
        if not request.session.get("atlas_ok"):
            return HttpResponseForbidden(
                "<!doctype html><title>MANU Code Atlas</title><body style='font:15px/1.6 system-ui;margin:0;min-height:100vh;"
                "display:flex;align-items:center;justify-content:center;color:#1B1B22;background:radial-gradient(40% 50% at 10% 10%,"
                "#F6D6C0,transparent 70%),radial-gradient(45% 50% at 90% 90%,#D3CCF2,transparent 70%),#E9E7F0'>"
                "<div style='max-width:520px;padding:34px 38px;border-radius:28px;background:rgba(255,255,255,.55);"
                "border:1.5px solid rgba(255,255,255,.9);box-shadow:0 18px 50px rgba(70,70,120,.14)'><h1 style='margin-top:0'>Access token required</h1><p>Open the link printed by "
                "<code>python manage.py atlas_serve</code> (it contains <code>?token=…</code>). "
                "This protects your local projects from other programs and web pages.</p></div></body>")
        return self.get_response(request)


class ReadOnlyMiddleware:
    """In the public demo every change is refused: uploads, scans, settings, layouts, exports."""
    SAFE = ("GET", "HEAD", "OPTIONS")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if settings.ATLAS_READ_ONLY and request.method not in self.SAFE:
            if request.headers.get("Accept", "").startswith("application/json") or "/api/" in request.path:
                from django.http import JsonResponse
                return JsonResponse({"error": "This online demo is read-only. Run Atlas on your computer to change things."}, status=403)
            from django.contrib import messages
            from django.shortcuts import redirect
            messages.info(request, "This online demo is read-only. Run Atlas on your computer to import and scan your own projects.")
            return redirect(request.META.get("HTTP_REFERER") or "/")
        return self.get_response(request)


class SecurityHeadersMiddleware:
    CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
           "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        resp = self.get_response(request)
        resp.setdefault("Content-Security-Policy", self.CSP)
        resp.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        resp.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return resp
