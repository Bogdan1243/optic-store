"""Security and privacy HTTP response headers middleware + Admin 2FA gate."""

from django.conf import settings
from django.shortcuts import redirect
from store.models import Admin2FAProfile


class SecurityHeadersMiddleware:
    """Adds Content-Security-Policy and Permissions-Policy headers to responses."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        if "Content-Security-Policy" not in response:
            csp_directives = [
                "default-src 'self'",
                "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://code.jquery.com https://unpkg.com",
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com",
                "font-src 'self' data:",
                "img-src 'self' data: blob: https:",
                "connect-src 'self' https://justadudewhohacks.github.io https://cdn.jsdelivr.net",
                "frame-src 'self'",
                "object-src 'none'",
                "base-uri 'self'",
                "form-action 'self' https://ecclients.btrl.ro https://ecclients-sandbox.btrl.ro",
                "frame-ancestors 'none'",
            ]
            response["Content-Security-Policy"] = "; ".join(csp_directives)

        if "Permissions-Policy" not in response:
            response["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"

        return response


class Admin2FAMiddleware:
    """Enforces TOTP 2FA for authenticated staff users accessing /admin/."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path or ''
        if path.startswith('/admin/') and not path.startswith('/admin/login/') and not path.startswith('/admin/logout/'):
            user = getattr(request, 'user', None)
            if user and user.is_authenticated and user.is_staff:
                profile = Admin2FAProfile.objects.filter(user=user).first()
                if profile and profile.enabled:
                    if not request.session.get('admin_2fa_verified'):
                        return redirect('admin_2fa_verify')
                elif getattr(settings, 'ADMIN_2FA_REQUIRED', False):
                    return redirect('admin_2fa_setup')

        return self.get_response(request)
