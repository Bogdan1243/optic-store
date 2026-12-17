"""Banca Transilvania (BT iPay) REST payment gateway client (1-phase & 2-phase lifecycle)."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import hmac
import json
import requests
from django.conf import settings


class BTPaymentError(Exception):
    """Raised when BT iPay registration, status check, deposit, reverse, or refund fails."""


STATUS_LABELS = {
    0: 'PENDING',
    1: 'AUTHORIZED',
    2: 'DEPOSITED',
    3: 'REVERSED',
    4: 'REFUNDED',
    5: 'ACS_INIT',
    6: 'DECLINED',
}


def is_configured() -> bool:
    return bool(getattr(settings, 'BT_IPAY_USER', '') and getattr(settings, 'BT_IPAY_PASSWORD', ''))


def _api_base() -> str:
    return getattr(settings, 'BT_IPAY_API_URL', 'https://ecclients.btrl.ro/payment/rest').rstrip('/')


def _to_bani(amount_ron) -> int:
    try:
        dec = Decimal(str(amount_ron))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise BTPaymentError("Sumă invalidă pentru operațiunea BT iPay.") from exc
    bani = int((dec * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    if bani <= 0:
        raise BTPaymentError("Suma trebuie să fie mai mare decât 0 RON.")
    return bani


def _post_rest(endpoint: str, payload: dict, action_label: str) -> dict:
    """Sends an authenticated POST form request to BT iPay REST API and validates errorCode."""
    if not is_configured():
        raise BTPaymentError("Credențialele Banca Transilvania (BT iPay) nu sunt configurate încă.")

    url = f"{_api_base()}/{endpoint.lstrip('/')}"
    full_payload = {
        'userName': settings.BT_IPAY_USER,
        'password': settings.BT_IPAY_PASSWORD,
        'language': 'ro',
        **payload,
    }

    try:
        resp = requests.post(url, data=full_payload, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        raise BTPaymentError(f"Eroare comunicare cu Banca Transilvania ({action_label}): {exc}") from exc

    error_code = str(data.get('errorCode', '0')).strip()
    if error_code not in ('0', ''):
        err_msg = data.get('errorMessage') or f"{action_label} BT iPay a eșuat (cod {error_code})."
        raise BTPaymentError(err_msg)

    return data


def register_order(order, return_url: str, fail_url: str, description: str = '') -> tuple[str, str]:
    """Registers an order in BT iPay (2-phase registerPreAuth.do by default) and returns (mdOrder, formUrl)."""
    endpoint = 'registerPreAuth.do' if getattr(settings, 'BT_IPAY_TWO_PHASE', True) else 'register.do'
    amount_bani = _to_bani(order.amount_paid)

    data = _post_rest(
        endpoint,
        {
            'orderNumber': f"IMG-{order.id}",
            'amount': str(amount_bani),
            'currency': '946',  # ISO 4217 RON
            'returnUrl': return_url,
            'failUrl': fail_url,
            'email': order.email,
            'description': (description or f"Comanda Imagister #{order.id}")[:512],
            'jsonParams': json.dumps({'orderId': str(order.id)}),
        },
        action_label='Înregistrare plată',
    )

    gateway_order_id = data.get('orderId')
    form_url = data.get('formUrl')
    if not gateway_order_id or not form_url:
        raise BTPaymentError(data.get('errorMessage') or 'Înregistrarea plății BT iPay nu a returnat orderId/formUrl.')

    return str(gateway_order_id), str(form_url)


def get_order_status(gateway_order_id: str) -> dict:
    """Queries BT iPay server-to-server (getOrderStatusExtended.do) for authoritative status."""
    data = _post_rest(
        'getOrderStatusExtended.do',
        {'orderId': gateway_order_id},
        action_label='Verificare status',
    )

    # BT iPay orderStatus: 0=registered, 1=approved/pre-auth, 2=deposited, 3=reversed, 4=refunded, 6=declined
    order_status = int(data.get('orderStatus', -1))
    two_phase = getattr(settings, 'BT_IPAY_TWO_PHASE', True)
    is_paid = order_status in (1, 2) if two_phase else order_status == 2

    return {
        'paid': is_paid,
        'order_status': order_status,
        'status_label': STATUS_LABELS.get(order_status, f'GATEWAY_STATUS_{order_status}'),
        'amount': data.get('amount'),
        'order_number': data.get('orderNumber'),
        'raw': data,
    }


def deposit_order(gateway_order_id: str, amount_ron=None) -> dict:
    """Captures (deposits) a 2-phase pre-authorized BT iPay transaction (deposit.do)."""
    if not gateway_order_id:
        raise BTPaymentError("Comanda nu are ID de tranzacție BT iPay (mdOrder).")
    amount_bani = 0 if amount_ron is None else _to_bani(amount_ron)
    return _post_rest(
        'deposit.do',
        {
            'orderId': gateway_order_id,
            'amount': str(amount_bani),
        },
        action_label='Încasare (deposit)',
    )


def reverse_order(gateway_order_id: str) -> dict:
    """Cancels/reverses a 2-phase pre-authorized BT iPay transaction before deposit (reverse.do)."""
    if not gateway_order_id:
        raise BTPaymentError("Comanda nu are ID de tranzacție BT iPay (mdOrder).")
    return _post_rest(
        'reverse.do',
        {'orderId': gateway_order_id},
        action_label='Anulare preautorizare (reverse)',
    )


def refund_order(gateway_order_id: str, amount_ron) -> dict:
    """Refunds a deposited BT iPay transaction fully or partially (refund.do)."""
    if not gateway_order_id:
        raise BTPaymentError("Comanda nu are ID de tranzacție BT iPay (mdOrder).")
    amount_bani = _to_bani(amount_ron)
    return _post_rest(
        'refund.do',
        {
            'orderId': gateway_order_id,
            'amount': str(amount_bani),
        },
        action_label='Rambursare (refund)',
    )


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
