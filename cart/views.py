import re
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from store.models import Order, OrderItem, Product
from . import bt_ipay
from .cart import Cart


def _validate_rx_data(prescription_data):
    """Validates optical prescription parameters (SPH/CYL, AXIS 0-180, PD)."""
    rx_pattern = re.compile(r'^[+-]?\d{1,2}(\.\d{1,2})?$')
    axis_pattern = re.compile(r'^\d{1,3}$')
    pd_pattern = re.compile(r'^\d{2,3}(\.\d)?$')

    for field in ('od_sph', 'od_cyl', 'os_sph', 'os_cyl'):
        val = (prescription_data.get(field) or '').strip()
        if val and not rx_pattern.match(val):
            return f'Valoare invalidă pentru {field}'

    for field in ('od_axis', 'os_axis'):
        val = (prescription_data.get(field) or '').strip()
        if val and (not axis_pattern.match(val) or int(val) > 180):
            return f'Valoare invalidă pentru {field} (trebuie să fie între 0 și 180)'

    pd_value = (prescription_data.get('pd') or '').strip()
    if not pd_value or not pd_pattern.match(pd_value):
        return 'Distanță pupilară (PD) invalidă'

    return None


def _fulfill_paid_order(order, base_url='', gateway_status=None):
    """Idempotently marks an order as paid/authorized and sends customer + admin emails."""
    with transaction.atomic():
        locked_order = Order.objects.select_for_update().get(pk=order.pk)
        if locked_order.paid:
            return False
        locked_order.paid = True
        locked_order.payment_status = 'AUTHORIZED' if gateway_status == 1 else 'PAID'
        locked_order.save()

    order_items = list(OrderItem.objects.filter(order=locked_order).select_related('product'))
    has_rx = any(item.has_rx for item in order_items)

    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', None) or getattr(settings, 'ADMIN_NOTIFICATION_EMAIL', 'noreply@imagistershop.ro')
    company_info = getattr(settings, 'COMPANY_INFO', {})

    # 1. Customer durable medium confirmation (OUG 34/2014 Art. 8 alin. 7)
    try:
        html_message = render_to_string('email_receipt.html', {
            'order': locked_order,
            'order_items': order_items,
            'domain': base_url.rstrip('/'),
            'company_info': company_info,
            'has_rx': has_rx,
        })
        plain_message = strip_tags(html_message)
        send_mail(
            subject=f"Confirmare comandă #{locked_order.id} — Imagister",
            message=plain_message,
            from_email=from_email,
            recipient_list=[locked_order.email],
            html_message=html_message,
            fail_silently=True,
        )
    except Exception:
        pass

    # 2. Admin notification (Art. 9 GDPR minimization: never send raw Rx values in plaintext email)
    try:
        admin_email = getattr(settings, 'ADMIN_NOTIFICATION_EMAIL', None)
        if admin_email:
            admin_subject = f"Comandă nouă plătită #{locked_order.id}"
            admin_lines = [
                f"Client: {locked_order.full_name}",
                f"Email: {locked_order.email}",
                f"Total plătit: {locked_order.amount_paid} RON (Livrare: {locked_order.shipping_cost} RON)",
                "",
                "--- PRODUSE ---",
            ]
            for item in order_items:
                line = f"- {item.quantity}x {item.product.brand} ({item.price} RON)"
                if item.has_rx:
                    line += " [Include date prescripție Art. 9 — vizualizare securizată în panoul Admin]"
                admin_lines.append(line)

            send_mail(
                admin_subject,
                "\n".join(admin_lines),
                from_email,
                [admin_email],
                fail_silently=True,
            )
    except Exception:
        pass

    return True


def cart_summary(request):
    cart = Cart(request)
    cart_products = cart.get_prods()
    quantities = cart.get_quants()
    totals = cart.get_total()
    shipping_cost = cart.get_shipping_cost()
    grand_total = cart.get_grand_total()

    return render(request, "cart_summary.html", {
        "cart_products": cart_products,
        "quantities": quantities,
        "totals": totals,
        "shipping_cost": shipping_cost,
        "grand_total": grand_total,
    })


@require_POST
def cart_add(request):
    cart = Cart(request)
    if request.POST.get('action') != 'post':
        return JsonResponse({'error': 'Acțiune invalidă.'}, status=400)

    try:
        product_id = int(request.POST.get('product_id'))
        product_qty = int(request.POST.get('product_qty', 1))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Parametri invalizi.'}, status=400)

    if product_qty < 1 or product_qty > 20:
        return JsonResponse({'error': 'Cantitatea trebuie să fie între 1 și 20.'}, status=400)

    product = get_object_or_404(Product, id=product_id)

    if not product.has_any_image:
        return JsonResponse({'error': 'Acest produs nu este disponibil momentan.'}, status=400)

    if not product.in_stock or product.stock < product_qty:
        return JsonResponse({'error': 'Acest produs nu mai este în stoc.'}, status=400)

    pd_val = (request.POST.get('pd') or '').strip()
    rx_consent = False
    if pd_val:
        if not getattr(settings, 'PRESCRIPTION_ENABLED', False):
            return JsonResponse({'error': 'Configurarea lentilelor cu prescripție nu este activată momentan.'}, status=400)

        rx_consent = request.POST.get('rx_consent') in ('true', 'on', '1', 'True')
        if not rx_consent:
            return JsonResponse({
                'error': 'Trebuie să vă exprimați consimțământul explicit pentru prelucrarea datelor de prescripție (Art. 9 GDPR).'
            }, status=400)

        prescription_data = {
            'od_sph': request.POST.get('od_sph'),
            'od_cyl': request.POST.get('od_cyl'),
            'od_axis': request.POST.get('od_axis'),
            'os_sph': request.POST.get('os_sph'),
            'os_cyl': request.POST.get('os_cyl'),
            'os_axis': request.POST.get('os_axis'),
            'pd': pd_val,
        }
        err = _validate_rx_data(prescription_data)
        if err:
            return JsonResponse({'error': err}, status=400)
    else:
        prescription_data = None

    selected_size = request.POST.get('selected_size', '').strip()
    cart.add(
        product=product,
        quantity=product_qty,
        prescription=prescription_data,
        selected_size=selected_size,
        rx_consent=rx_consent,
    )

    return JsonResponse({'qty': len(cart)})


@require_POST
def cart_delete(request, product_id):
    cart = Cart(request)
    cart.delete(product=product_id)
    return redirect('cart_summary')


def checkout(request):
    cart = Cart(request)
    cart_products = cart.get_prods()
    if not cart_products:
        return redirect('cart_summary')

    out_of_stock = [p for p in cart_products if not p.in_stock]
    if out_of_stock:
        for p in out_of_stock:
            cart.delete(product=p.id)
            messages.error(request, f"Ne pare rău, produsul {p.brand} ({p.color}) nu mai este în stoc și a fost eliminat din coș.")
        return redirect('cart_summary')

    totals = cart.get_total()
    shipping_cost = cart.get_shipping_cost()
    grand_total = cart.get_grand_total()

    return render(request, "checkout.html", {
        "cart_products": cart_products,
        "quantities": cart.get_quants(),
        "totals": totals,
        "shipping_cost": shipping_cost,
        "grand_total": grand_total,
        "has_rx": cart.has_prescription_items(),
        "bt_configured": bt_ipay.is_configured(),
    })


@require_POST
def process_order(request):
    cart = Cart(request)
    cart_products = list(cart.get_prods())
    quantities = cart.get_quants()

    if not cart_products:
        messages.error(request, "Coșul tău este gol.")
        return redirect('cart_summary')

    out_of_stock = []
    for product in cart_products:
        product_id = str(product.id)
        qty = max(1, min(20, int(quantities.get(product_id, {}).get('qty', 1))))
        if product.stock < qty:
            out_of_stock.append(product)

    if out_of_stock:
        for p in out_of_stock:
            cart.delete(product=p.id)
            messages.error(request, f"Ne pare rău, produsul {p.brand} ({p.color}) nu mai este în stoc.")
        return redirect('cart_summary')

    full_name = (request.POST.get('full_name') or '').strip()
    email = (request.POST.get('email') or '').strip()
    phone = (request.POST.get('phone') or '').strip()
    shipping_address = (request.POST.get('shipping_address') or '').strip()
    customer_type = (request.POST.get('customer_type') or 'PF').strip().upper()
    if customer_type not in ('PF', 'PJ'):
        customer_type = 'PF'
    company_name = (request.POST.get('company_name') or '').strip()
    company_cui = (request.POST.get('company_cui') or '').strip()
    company_reg_com = (request.POST.get('company_reg_com') or '').strip()
    billing_address = (request.POST.get('billing_address') or '').strip()
    terms_accepted = request.POST.get('terms_accepted') in ('on', 'true', '1', 'True')

    if not full_name or not email or not phone or not shipping_address:
        messages.error(request, "Te rugăm să completezi toate câmpurile obligatorii pentru livrare (nume, email, telefon, adresă).")
        return redirect('checkout')

    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, "Adresa de email introdusă nu este validă.")
        return redirect('checkout')

    phone_digits = re.sub(r'\D', '', phone)
    if len(phone_digits) < 7 or len(phone) > 50:
        messages.error(request, "Numărul de telefon introdus nu este valid.")
        return redirect('checkout')

    if customer_type == 'PJ' and (not company_name or not company_cui):
        messages.error(request, "Pentru facturare pe persoană juridică, denumirea firmei și CUI-ul sunt obligatorii.")
        return redirect('checkout')

    if not terms_accepted:
        messages.error(request, "Pentru a plasa comanda este necesar să accepți Termenii și Condițiile.")
        return redirect('checkout')

    if not bt_ipay.is_configured():
        messages.error(request, "Plata online cu cardul prin Banca Transilvania (BT iPay) este în curs de activare.")
        return redirect('checkout')

    user = request.user if request.user.is_authenticated else None
    shipping_cost = cart.get_shipping_cost()
    grand_total = cart.get_grand_total()
    has_rx = cart.has_prescription_items()

    create_order = Order.objects.create(
        user=user,
        full_name=full_name,
        email=email,
        phone=phone,
        shipping_address=shipping_address,
        customer_type=customer_type,
        company_name=company_name if customer_type == 'PJ' else '',
        company_cui=company_cui if customer_type == 'PJ' else '',
        company_reg_com=company_reg_com if customer_type == 'PJ' else '',
        billing_address=billing_address if customer_type == 'PJ' else '',
        shipping_cost=shipping_cost,
        amount_paid=grand_total,
        terms_accepted=True,
        terms_accepted_at=timezone.now(),
        rx_consent_given=has_rx,
        rx_consent_timestamp=timezone.now() if has_rx else None,
        paid=False,
        payment_status='PENDING',
    )

    for product in cart_products:
        product_id = str(product.id)
        entry = quantities.get(product_id, {})
        qty = max(1, min(20, int(entry.get('qty', 1))))
        prescription = entry.get('prescription')

        order_item = OrderItem(
            order=create_order,
            product=product,
            user=user,
            quantity=qty,
            price=product.price,
        )
        if prescription:
            order_item.set_rx_data(prescription)
        order_item.save()

    return_url = request.build_absolute_uri(reverse('payment_success'))
    fail_url = request.build_absolute_uri(reverse('payment_failed'))

    try:
        gateway_order_id, form_url = bt_ipay.register_order(
            create_order,
            return_url=return_url,
            fail_url=fail_url,
            description=f"Comanda Imagister #{create_order.id}",
        )
    except bt_ipay.BTPaymentError as exc:
        create_order.payment_status = 'REGISTRATION_FAILED'
        create_order.save(update_fields=['payment_status'])
        messages.error(request, str(exc))
        return redirect('checkout')

    create_order.gateway_order_id = gateway_order_id
    create_order.save(update_fields=['gateway_order_id'])

    return redirect(form_url, code=303)


@require_POST
def cart_update(request):
    cart = Cart(request)
    if request.POST.get('action') != 'post':
        return JsonResponse({'error': 'Acțiune invalidă.'}, status=400)
    try:
        product_id = int(request.POST.get('product_id'))
        product_qty = int(request.POST.get('product_qty'))
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Parametri invalizi.'}, status=400)

    if product_qty < 1 or product_qty > 20:
        return JsonResponse({'error': 'Cantitatea trebuie să fie între 1 și 20.'}, status=400)

    product = get_object_or_404(Product, id=product_id)
    if product.stock < product_qty:
        return JsonResponse({'error': 'Stoc insuficient.'}, status=400)

    cart.update(product=product_id, quantity=product_qty)
    return JsonResponse({'qty': product_qty})


def payment_success(request):
    # BT iPay redirects back with ?orderId=<gateway_order_id> (never trust bare ?order_id=)
    gateway_order_id = (request.GET.get('orderId') or '').strip()
    if not gateway_order_id:
        messages.error(request, "Sesiunea de plată nu a putut fi verificată.")
        return redirect('checkout')

    try:
        status_info = bt_ipay.get_order_status(gateway_order_id)
    except bt_ipay.BTPaymentError:
        messages.error(request, "Nu s-a putut verifica plata cu Banca Transilvania (BT iPay).")
        return redirect('checkout')

    if not status_info.get('paid'):
        messages.error(request, "Plata nu a fost confirmată ca finalizată.")
        return redirect('checkout')

    order = Order.objects.filter(gateway_order_id=gateway_order_id).first()
    if not order:
        messages.error(request, "Comanda asociată plății nu a fost găsită.")
        return redirect('home')

    base_url = request.build_absolute_uri('/').rstrip('/')
    _fulfill_paid_order(order, base_url=base_url, gateway_status=status_info.get('order_status'))

    cart = Cart(request)
    cart.clear()

    request.session['last_confirmed_order_id'] = order.id
    messages.success(request, f"Plata a fost confirmată! Comanda #{order.id} a fost înregistrată și veți primi confirmarea pe email.")
    return redirect('order_confirmation')


def order_confirmation(request):
    order_id = request.session.get('last_confirmed_order_id')
    if not order_id:
        return redirect('home')
    order = Order.objects.filter(id=order_id, paid=True).first()
    if not order:
        return redirect('home')
    order_items = list(OrderItem.objects.filter(order=order).select_related('product'))
    has_rx = any(item.has_rx for item in order_items)
    return render(request, 'order_confirmation.html', {
        'order': order,
        'order_items': order_items,
        'has_rx': has_rx,
    })


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def bt_ipay_callback(request):
    if not bt_ipay.verify_callback_request(request):
        return HttpResponse(status=403)

    gateway_order_id = (
        request.POST.get('orderId')
        or request.GET.get('orderId')
        or request.POST.get('mdOrder')
        or request.GET.get('mdOrder')
        or ''
    ).strip()
    if not gateway_order_id:
        return HttpResponse(status=400)

    order = Order.objects.filter(gateway_order_id=gateway_order_id).first()
    if not order:
        return HttpResponse(status=404)

    if order.paid:
        return HttpResponse(status=200)

    try:
        status_info = bt_ipay.get_order_status(gateway_order_id)
    except bt_ipay.BTPaymentError:
        return HttpResponse(status=502)

    if status_info.get('paid'):
        base_url = request.build_absolute_uri('/').rstrip('/')
        _fulfill_paid_order(order, base_url=base_url, gateway_status=status_info.get('order_status'))
    else:
        order.payment_status = f"GATEWAY_STATUS_{status_info.get('order_status')}"
        order.save(update_fields=['payment_status'])

    return HttpResponse(status=200)


def payment_failed(request):
    messages.error(request, "Plata a fost anulată sau a eșuat. Te rugăm să încerci din nou.")
    return redirect('checkout')
