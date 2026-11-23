"""Banca Transilvania (BT iPay) REST payment gateway client."""
from __future__ import annotations

import hashlib
import hmac
import json
import requests
from django.conf import settings


class BTPaymentError(Exception):
    """Raised when BT iPay registration or verification fails."""


def is_configured() -> bool:
    return bool(getattr(settings, 'BT_IPAY_USER', '') and getattr(settings, 'BT_IPAY_PASSWORD', ''))


def _api_base() -> str:
    return getattr(settings, 'BT_IPAY_API_URL', 'https://ecclients.btrl.ro/payment/rest').rstrip('/')


def register_order(order, return_url: str, fail_url: str, description: str = '') -> tuple[str, str]:
    """Registers an order in BT iPay and returns (gateway_order_id, form_url)."""
    if not is_configured():
        raise BTPaymentError("Credențialele Banca Transilvania (BT iPay) nu sunt configurate încă.")

    endpoint = 'registerPreAuth.do' if getattr(settings, 'BT_IPAY_TWO_PHASE', False) else 'register.do'
    url = f"{_api_base()}/{endpoint}"
    amount_bani = int(round(float(order.amount_paid) * 100))

    payload = {
        'userName': settings.BT_IPAY_USER,
        'password': settings.BT_IPAY_PASSWORD,
        'orderNumber': f"IMG-{order.id}",
        'amount': str(amount_bani),
        'currency': '946',  # ISO 4217 RON
        'returnUrl': return_url,
        'failUrl': fail_url,
        'language': 'ro',
        'email': order.email,
        'description': (description or f"Comanda Imagister #{order.id}")[:512],
        'jsonParams': json.dumps({'orderId': str(order.id)}),
    }

    try:
        resp = requests.post(url, data=payload, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        raise BTPaymentError(f"Eroare comunicare cu Banca Transilvania: {exc}") from exc

    error_code = str(data.get('errorCode', '0'))
    gateway_order_id = data.get('orderId')
    form_url = data.get('formUrl')

    if error_code not in ('0', '') or not gateway_order_id or not form_url:
        raise BTPaymentError(data.get('errorMessage') or 'Înregistrarea plății BT iPay a eșuat.')

    return str(gateway_order_id), str(form_url)


def get_order_status(gateway_order_id: str) -> dict:
    """Queries BT iPay server-to-server for the authoritative payment status."""
    if not is_configured():
        raise BTPaymentError("Credențialele Banca Transilvania (BT iPay) nu sunt configurate încă.")

    url = f"{_api_base()}/getOrderStatusExtended.do"
    payload = {
        'userName': settings.BT_IPAY_USER,
        'password': settings.BT_IPAY_PASSWORD,
        'orderId': gateway_order_id,
        'language': 'ro',
    }

    try:
        resp = requests.post(url, data=payload, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        raise BTPaymentError(f"Eroare verificare status plată BT iPay: {exc}") from exc

    # BT iPay orderStatus codes: 0=registered/not paid, 1=pre-authorized, 2=deposited/paid, 3=reversed, 4=refunded, 6=declined
    order_status = int(data.get('orderStatus', -1))
    two_phase = getattr(settings, 'BT_IPAY_TWO_PHASE', False)
    is_paid = order_status in (1, 2) if two_phase else order_status == 2

    return {
        'paid': is_paid,
        'order_status': order_status,
        'amount': data.get('amount'),
        'order_number': data.get('orderNumber'),
        'raw': data,
    }


def verify_callback_request(request) -> bool:
    """Validates optional IP allowlist and callback checksum/token from BT iPay."""
    allowed_ips = getattr(settings, 'BT_IPAY_ALLOWED_IPS', [])
    if allowed_ips:
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
        client_ip = forwarded.split(',')[0].strip() if forwarded else request.META.get('REMOTE_ADDR', '')
        if client_ip not in allowed_ips:
            return False

    secret = getattr(settings, 'BT_IPAY_CALLBACK_TOKEN', '')
    if not secret:
        return True

    provided = (
        request.headers.get('X-BT-Signature')
        or request.POST.get('checksum')
        or request.GET.get('checksum')
        or request.POST.get('token')
        or request.GET.get('token')
        or ''
    ).strip()
    if not provided:
        return False

    if hmac.compare_digest(provided, secret):
        return True

    order_id = (request.POST.get('orderId') or request.GET.get('orderId') or '').strip()
    if order_id:
        expected_hmac = hmac.new(secret.encode('utf-8'), order_id.encode('utf-8'), hashlib.sha256).hexdigest()
        if hmac.compare_digest(provided.lower(), expected_hmac.lower()):
            return True

    return False
