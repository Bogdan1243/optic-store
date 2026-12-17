import datetime
import json

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core.cache import cache
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from cart.cart import Cart
from .forms import ContactForm, CustomRegisterForm, ProfileUpdateForm, ReturnRequestForm, ReviewForm
from .models import Admin2FAProfile, CookieConsentLog, DataAccessLog, Order, OrderItem, Product, ReturnRequest, Review
from .totp import generate_totp_secret, get_provisioning_uri, verify_totp

# --- 1. PAGES ---

def home(request):
    return render(request, 'landing.html', {})


def about(request):
    return render(request, "about.html", {})


def contact(request):
    if request.method == 'POST':
        client_ip = request.META.get('REMOTE_ADDR', 'unknown')
        rate_key = f"contact_rl:{client_ip}"
        attempts = cache.get(rate_key, 0)
        if attempts >= 5:
            messages.error(request, "Prea multe mesaje trimise. Te rugăm să încerci mai târziu.")
            return redirect('contact')

        form = ContactForm(request.POST)
        if form.is_valid():
            msg_obj = form.save()
            cache.set(rate_key, attempts + 1, timeout=900)
            try:
                admin_email = getattr(settings, 'ADMIN_NOTIFICATION_EMAIL', None) or 'contact@myimagister.ro'
                from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', None) or admin_email
                send_mail(
                    subject=f"Mesaj Contact Nou — {msg_obj.name}",
                    message=f"Nume: {msg_obj.name}\nEmail: {msg_obj.email}\n\nMesaj:\n{msg_obj.message}",
                    from_email=from_email,
                    recipient_list=[admin_email],
                    fail_silently=True,
                )
            except Exception:
                pass
            messages.success(request, "Mesajul tău a fost trimis! Îți vom răspunde în cel mai scurt timp.")
            return redirect('contact')
        messages.error(request, "Te rugăm să verifici câmpurile formularului de contact.")
    else:
        form = ContactForm()
    return render(request, "contact.html", {"form": form})


def terms_conditions(request):
    return render(request, "legal/termeni_si_conditii.html", {})


def privacy_policy(request):
    return render(request, "legal/politica_confidentialitate.html", {})


def cookie_policy(request):
    return render(request, "legal/politica_cookies.html", {})


def accessibility_statement(request):
    return render(request, "legal/accesibilitate.html", {})


def faq(request):
    return render(request, "legal/faq.html", {})


def download_withdrawal_form(request):
    company = getattr(settings, 'COMPANY_INFO', {})
    content = (
        "MODEL DE FORMULAR DE RETRAGERE (Anexa la O.U.G. nr. 34/2014)\n"
        "=============================================================\n\n"
        "(Prezentul formular se trimite înapoi completat doar dacă doriți să vă retrageți din contract)\n\n"
        f"Către: {company.get('legal_name', 'SC Ochi Căprui SRL')}, "
        f"CUI {company.get('cui', 'RO39622173')}, Reg. Com. {company.get('reg_com', 'J2018000665305')}\n"
        f"Punct de lucru / retur: {company.get('showroom_address', '')}\n"
        f"E-mail: {company.get('email', 'contact@myimagister.ro')}\n\n"
        "Vă informez prin prezenta cu privire la retragerea mea din contractul referitor la vânzarea următoarelor produse:\n"
        "- Denumire produs / cod model: ....................................................\n"
        "- Număr comandă: ..................................................................\n"
        "- Comandate la data de .......................... / primite la data de ..........................\n\n"
        "Numele consumatorului: ............................................................\n"
        "Adresa consumatorului: ............................................................\n"
        "IBAN pentru rambursare (dacă este cazul): .........................................\n\n"
        "Semnătura consumatorului (doar în cazul în care acest formular este notificat pe hârtie):\n\n"
        "Data: ..........................\n"
    )
    response = HttpResponse(content, content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="formular_retragere_oug34_2014.txt"'
    return response


@csrf_exempt
@require_POST
def cookie_consent_log(request):
    client_ip = request.META.get('REMOTE_ADDR', 'unknown')
    rate_key = f"cookie_consent_rl:{client_ip}"
    hits = cache.get(rate_key, 0)
    if hits >= 30:
        return JsonResponse({'error': 'Prea multe cereri.'}, status=429)

    try:
        data = json.loads(request.body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Payload JSON invalid.'}, status=400)

    consent_id = str(data.get('consent_id', '')).strip()[:64]
    banner_version = str(data.get('banner_version', 'v1.0')).strip()[:32]
    if not consent_id:
        return JsonResponse({'error': 'consent_id lipsă.'}, status=400)

    cache.set(rate_key, hits + 1, timeout=300)
    CookieConsentLog.objects.create(
        consent_id=consent_id,
        banner_version=banner_version or 'v1.0',
        necessary=True,
        preferences=bool(data.get('preferences', False)),
        statistics=bool(data.get('statistics', False)),
        marketing=bool(data.get('marketing', False)),
    )
    return JsonResponse({'status': 'logged'})


def _get_initial_return_data(request):
    initial = {}
    if request.user.is_authenticated:
        full_name = f"{request.user.first_name} {request.user.last_name}".strip()
        initial['full_name'] = full_name or request.user.username
        initial['email'] = request.user.email
    order_param = request.GET.get('order', '').strip()
    if order_param:
        initial['order_number'] = order_param
    return initial


def _process_return_submission(request, form):
    return_req = form.save(commit=False)
    if request.user.is_authenticated:
        return_req.user = request.user
    try:
        return_req.save()
    except Exception:
        pass

    # Attempt to send email notification to store admin
    try:
        admin_email = getattr(settings, 'ADMIN_NOTIFICATION_EMAIL', None) or 'contact@myimagister.ro'
        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', None) or admin_email
        subject = f"Solicitare Retur Nouă - Comanda {return_req.order_number}"
        body = (
            f"A fost înregistrată o nouă solicitare de retur:\n\n"
            f"Număr Comandă: {return_req.order_number}\n"
            f"Nume Client: {return_req.full_name}\n"
            f"Email: {return_req.email}\n"
            f"Telefon: {return_req.phone}\n"
            f"Produse de returnat: {return_req.products}\n"
            f"Motiv retur: {return_req.get_return_reason_display()}\n"
            f"Metodă rambursare: {return_req.get_refund_method_display()}\n"
            f"IBAN: {return_req.iban or '-'}\n"
            f"Titular Cont: {return_req.account_holder or '-'}\n"
            f"Observații: {return_req.observations or '-'}\n"
        )
        send_mail(subject, body, from_email, [admin_email], fail_silently=True)
    except Exception:
        pass


def _handle_return_page(request, template_name, redirect_name):
    if request.method == 'POST':
        client_ip = request.META.get('REMOTE_ADDR', 'unknown')
        rate_key = f"return_rl:{client_ip}"
        attempts = cache.get(rate_key, 0)
        if attempts >= 5:
            messages.error(request, "Prea multe solicitări trimise. Vă rugăm să încercați din nou mai târziu.")
            return redirect(redirect_name)

        form = ReturnRequestForm(request.POST)
        if form.is_valid():
            cache.set(rate_key, attempts + 1, timeout=900)
            _process_return_submission(request, form)
            messages.success(
                request,
                "Solicitarea dvs. de retur a fost înregistrată cu succes! "
                "Vă vom trimite un e-mail de confirmare după recepționarea și verificarea coletului."
            )
            return redirect(redirect_name)
        messages.error(request, "Vă rugăm să verificați câmpurile formularului de retur.")
    else:
        form = ReturnRequestForm(initial=_get_initial_return_data(request))

    return render(request, template_name, {"form": form})


def livrare_si_retur(request):
    return _handle_return_page(request, "livrare_si_retur.html", "livrare_si_retur")


def formular_retur(request):
    return _handle_return_page(request, "formular_retur.html", "formular_retur")


# --- 2. SHOP & FILTERS ---

# Brand logos shown as the banner on brand pages (files live in static/images/brands/)
BRAND_LOGOS = {
    'armani exchange': 'images/brands/AX_Logo_Digital.svg',
    'dolce&gabbana': 'images/brands/DG_Logo_Digital.svg',
    'emporio armani': 'images/brands/EA_Logo_Digital.svg',
    'michael kors': 'images/brands/MK_Logo_Digital.svg',
    'ray-ban': 'images/brands/RB_Logo_Digital.svg',
    'swarovski': 'images/brands/SK_Logo_Digital.svg',
    'vogue': 'images/brands/VO_Logo_Digital.jpeg',
}


def get_brand_logo(brand_name):
    """Returns the static path of the brand's logo, or None if there is none."""
    if not brand_name or brand_name == 'All':
        return None
    return BRAND_LOGOS.get(brand_name.strip().lower())


def filter_products_by_search(queryset, search_query):
    """Filters products based on brand name or product code (model_code / slug)."""
    if not search_query:
        return queryset
    tokens = search_query.strip().split()
    for token in tokens:
        token_no_zero = token.lstrip('0') or token
        token_q = (
            Q(brand__icontains=token) |
            Q(model_code__icontains=token) |
            Q(slug__icontains=token)
        )
        if token_no_zero != token:
            token_q |= Q(model_code__icontains=token_no_zero) | Q(slug__icontains=token_no_zero)
        if '-' in token:
            parts = [p for p in token.split('-') if p]
            if len(parts) > 1:
                parts_q = Q()
                for part in parts:
                    parts_q &= (
                        Q(brand__icontains=part) |
                        Q(model_code__icontains=part) |
                        Q(slug__icontains=part)
                    )
                token_q |= parts_q
        queryset = queryset.filter(token_q)
    return queryset


def deduplicate_products_by_model(queryset):
    """
    Deduplicates a queryset/list of products by model_code.
    Only the first product for each model_code is kept in the catalog listing
    (preferring an in-stock variant if the first variant is out of stock).
    Products without model_code remain individual products.
    """
    seen_model_idx = {}
    deduped = []
    for product in queryset:
        if product.model_code:
            if product.model_code not in seen_model_idx:
                seen_model_idx[product.model_code] = len(deduped)
                deduped.append(product)
            else:
                idx = seen_model_idx[product.model_code]
                if not deduped[idx].in_stock and product.in_stock:
                    deduped[idx] = product
        else:
            deduped.append(product)
    return deduped


def paginate_products(products, request, per_page=20):
    paginator = Paginator(products, per_page)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    current = page_obj.number
    total = paginator.num_pages

    if total <= 4:
        page_obj.elided_pages = list(range(1, total + 1))
    elif current == 1:
        page_obj.elided_pages = [1, 2, 3, paginator.ELLIPSIS, total]
    elif current >= total - 1:
        page_obj.elided_pages = [total - 2, total - 1, total]
    else:
        pages = [current - 1, current, current + 1]
        if pages[-1] < total:
            if pages[-1] == total - 1:
                pages.append(total)
            else:
                pages.extend([paginator.ELLIPSIS, total])
        page_obj.elided_pages = pages

    return page_obj


def shop(request):
    products = Product.objects.with_images()
    sex_query = request.GET.get('sex')
    brand_query = request.GET.get('brand')
    search_query = request.GET.get('q', '').strip()

    is_filtered = False  # We will use this to tell HTML to hide "Our Full Collection"

    if sex_query and sex_query != 'All':
        products = products.filter(sex__iexact=sex_query)
        is_filtered = True

    if brand_query and brand_query != 'All':
        products = products.filter(brand__icontains=brand_query)
        is_filtered = True

    if search_query:
        products = filter_products_by_search(products, search_query)
        is_filtered = True

    products = deduplicate_products_by_model(products)
    products = paginate_products(products, request, 20)

    return render(request, 'home.html', {
        'products': products,
        'sex_query': sex_query,
        'brand_query': brand_query,
        'search_query': search_query,
        'brand_logo': get_brand_logo(brand_query) or get_brand_logo(search_query),
        'is_filtered': is_filtered,
    })


def filter_by_category(request, cat_code):
    # 1. Grab only the visible products in this category ('SUN' or 'OPT')
    products = Product.objects.with_images().filter(category=cat_code)

    # 2. Check if they are ALSO using the sidebar filters
    sex_query = request.GET.get('sex')
    brand_query = request.GET.get('brand')
    search_query = request.GET.get('q', '').strip()

    if sex_query and sex_query != 'All':
        products = products.filter(sex__iexact=sex_query)

    if brand_query and brand_query != 'All':
        products = products.filter(brand__icontains=brand_query)

    if search_query:
        products = filter_products_by_search(products, search_query)

    # 3. Set a nice title for the page
    if cat_code == 'SUN':
        page_title = "Ochelari de soare"
    else:
        page_title = "Ochelari de vedere"

    products = deduplicate_products_by_model(products)
    products = paginate_products(products, request, 20)

    # 4. Render the shop page
    return render(request, 'home.html', {
        'products': products,
        'title': page_title,
        'cat_code': cat_code,
        'sidebar_brands': Product.objects.with_images()
                                         .filter(category=cat_code)
                                         .values_list('brand', flat=True)
                                         .distinct().order_by('brand'),
        'sex_query': sex_query,
        'brand_query': brand_query,
        'search_query': search_query,
        'brand_logo': get_brand_logo(brand_query) or get_brand_logo(search_query),
        'is_filtered': True,
    })

def filter_by_brand(request, brand_name):
    products = Product.objects.with_images().filter(brand__icontains=brand_name)
    products = deduplicate_products_by_model(products)
    products = paginate_products(products, request, 20)
    return render(request, 'home.html', {
        'products': products,
        'title': brand_name,
        'brand_query': brand_name,
        'brand_logo': get_brand_logo(brand_name),
    })


def filter_by_sex(request, sex_name):
    products = Product.objects.with_images().filter(sex__iexact=sex_name)
    products = deduplicate_products_by_model(products)
    products = paginate_products(products, request, 20)
    return render(request, 'home.html', {
        'products': products,
        'title': sex_name
    })

# --- 3. PRODUCTS & AR ---

def product_detail(request, slug):
    qs = Product.objects.all() if (request.user.is_authenticated and request.user.is_staff) else Product.objects.with_images()
    product = get_object_or_404(qs, slug=slug)
    reviews = Review.objects.filter(product=product).order_by('-date_added')

    if request.method == 'POST':
        if request.user.is_authenticated:
            form = ReviewForm(request.POST)
            if form.is_valid():
                review = form.save(commit=False)
                review.product = product
                review.user = request.user
                review.verified_purchase = OrderItem.objects.filter(
                    order__user=request.user,
                    order__paid=True,
                    product=product,
                ).exists()
                review.save()
                messages.success(request, "Recenzia ta a fost publicată!")
                return redirect('product_detail', slug=slug)
        else:
            messages.error(request, "Trebuie să fii autentificat pentru a lăsa o recenzie.")
            return redirect('login')
    else:
        form = ReviewForm()

    return render(request, 'product_detail.html', {
        'product': product,
        'reviews': reviews,
        'form': form,
        'prescription_enabled': getattr(settings, 'PRESCRIPTION_ENABLED', False),
    })


@login_required(login_url='login')
@require_POST
def delete_review(request, pk):
    review = get_object_or_404(Review, pk=pk, user=request.user)
    product_slug = review.product.slug
    review.delete()
    messages.success(request, "Recenzia ta a fost ștearsă.")
    return redirect('product_detail', slug=product_slug)

def try_on(request, pk):
    qs = Product.objects.all() if (request.user.is_authenticated and request.user.is_staff) else Product.objects.with_images()
    product = get_object_or_404(qs, pk=pk)
    return render(request, 'try_on.html', {'product': product})

# --- 4. USERS & AUTH ---

def _login_rate_limit_key(request, username):
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    return f"login_fail:{ip}:{(username or '').lower()}"


def login_user(request):
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''
        rl_key = _login_rate_limit_key(request, username)
        failures = cache.get(rl_key, 0)
        if failures >= 5:
            messages.error(request, "Prea multe încercări eșuate. Contul este temporar blocat timp de 15 minute.")
            return redirect('login')

        user = authenticate(request, username=username, password=password)
        if user is not None:
            cache.delete(rl_key)
            login(request, user)
            messages.success(request, "Te-ai autentificat cu succes!")
            return redirect('home')
        else:
            cache.set(rl_key, failures + 1, timeout=900)
            messages.error(request, "Date de autentificare incorecte. Te rugăm să încerci din nou.")
            return redirect('login')
    else:
        return render(request, 'login.html', {})


@require_POST
def logout_user(request):
    logout(request)
    messages.success(request, "Ai fost deconectat.")
    return redirect('home')


def register_user(request):
    if request.method == "POST":
        form = CustomRegisterForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Cont creat cu succes! Te poți autentifica acum.")
            return redirect('login')
        else:
            messages.error(request, "Înregistrarea a eșuat. Verifică erorile de mai jos.")
            return render(request, 'register.html', {'form': form})
    else:
        form = CustomRegisterForm()
        return render(request, 'register.html', {'form': form})


@login_required(login_url='login')
def user_profile(request):
    orders = Order.objects.filter(user=request.user).order_by('-date_ordered').prefetch_related('orderitem_set__product')
    for order in orders:
        for item in order.orderitem_set.all():
            item.decrypted_rx = item.get_rx_dict() if item.has_rx else None
    edit_form = ProfileUpdateForm(instance=request.user)
    return render(request, 'profile.html', {"orders": orders, "edit_form": edit_form})


@login_required(login_url='login')
@require_POST
def profile_edit(request):
    form = ProfileUpdateForm(request.POST, instance=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, "Datele profilului au fost actualizate.")
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect('profile')


@login_required(login_url='login')
def profile_export(request):
    user = request.user
    orders_data = []
    for order in Order.objects.filter(user=user).order_by('-date_ordered'):
        items_data = []
        for item in order.orderitem_set.select_related('product').all():
            entry = {
                'product': f"{item.product.brand} ({item.product.color})",
                'quantity': item.quantity,
                'price': str(item.price),
            }
            if item.has_rx:
                entry['prescription'] = item.get_rx_dict()
            items_data.append(entry)
        orders_data.append({
            'order_id': order.id,
            'date_ordered': order.date_ordered.isoformat(),
            'amount_paid': str(order.amount_paid),
            'shipping_cost': str(order.shipping_cost),
            'phone': order.phone,
            'shipping_address': order.shipping_address,
            'customer_type': order.customer_type,
            'company_name': order.company_name,
            'company_cui': order.company_cui,
            'company_reg_com': order.company_reg_com,
            'billing_address': order.billing_address,
            'terms_accepted': order.terms_accepted,
            'terms_accepted_at': order.terms_accepted_at.isoformat() if order.terms_accepted_at else None,
            'paid': order.paid,
            'items': items_data,
        })

    reviews_data = [
        {
            'product': f"{rev.product.brand} ({rev.product.color})",
            'rating': rev.rating,
            'comment': rev.comment,
            'verified_purchase': rev.verified_purchase,
            'date_added': rev.date_added.isoformat(),
        }
        for rev in Review.objects.filter(user=user).select_related('product')
    ]

    returns_data = [
        {
            'order_number': r.order_number,
            'products': r.products,
            'status': r.status,
            'created_at': r.created_at.isoformat(),
        }
        for r in ReturnRequest.objects.filter(user=user)
    ]

    payload = {
        'exported_at': timezone.now().isoformat(),
        'user': {
            'username': user.username,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'email': user.email,
            'date_joined': user.date_joined.isoformat(),
        },
        'orders': orders_data,
        'reviews': reviews_data,
        'return_requests': returns_data,
    }
    DataAccessLog.objects.create(
        actor=user,
        action='GDPR_EXPORT',
        target_model='User',
        target_id=str(user.id),
    )
    response = HttpResponse(
        json.dumps(payload, indent=2, ensure_ascii=False),
        content_type='application/json; charset=utf-8',
    )
    response['Content-Disposition'] = f'attachment; filename="date_personale_imagister_{user.id}.json"'
    return response


@login_required(login_url='login')
@require_POST
def profile_delete(request):
    password = request.POST.get('confirm_password') or ''
    if not request.user.check_password(password):
        messages.error(request, "Parola introdusă pentru confirmarea ștergerii contului este incorectă.")
        return redirect('profile')

    user = request.user
    user_id = user.id
    # Preserve fiscal Order records (Legea contabilității 82/1991), disassociating user FK
    Order.objects.filter(user=user).update(user=None)
    OrderItem.objects.filter(user=user).update(user=None)
    # Anonymize non-refunded return requests; keep approved/refunded fiscal trail unlinked
    ReturnRequest.objects.filter(user=user, status__in=('pending', 'rejected')).update(
        user=None,
        full_name='[CONT ȘTERS]',
        email='anonimizat@gdpr.invalid',
        phone='',
        iban='',
        account_holder='',
        observations='',
        gdpr_anonymized=True,
    )
    ReturnRequest.objects.filter(user=user).update(user=None)
    DataAccessLog.objects.create(
        actor=None,
        action='GDPR_ACCOUNT_DELETED',
        target_model='User',
        target_id=str(user_id),
    )
    logout(request)
    user.delete()
    messages.success(request, "Contul și datele de profil au fost șterse. Documentele fiscale obligatorii rămân arhivate conform legii.")
    return redirect('home')


# --- 5. ADMIN 2FA (TOTP) ---

@login_required(login_url='admin:login')
def admin_2fa_setup(request):
    if not request.user.is_staff:
        return redirect('home')

    profile, created = Admin2FAProfile.objects.get_or_create(
        user=request.user,
        defaults={'encrypted_secret': ''},
    )
    if created or not profile.encrypted_secret:
        profile.set_secret(generate_totp_secret())
        profile.enabled = False
        profile.save()

    secret = profile.get_secret()
    uri = get_provisioning_uri(secret, request.user.username)

    if request.method == 'POST':
        code = (request.POST.get('code') or '').strip()
        if verify_totp(secret, code):
            profile.enabled = True
            profile.save(update_fields=['enabled'])
            request.session['admin_2fa_verified'] = True
            messages.success(request, "Autentificarea 2FA pentru Admin a fost activată.")
            return redirect('/admin/')
        messages.error(request, "Cod TOTP invalid. Verifică ora dispozitivului și încearcă din nou.")

    return render(request, 'admin_2fa/setup.html', {'secret': secret, 'otpauth_uri': uri})


@login_required(login_url='admin:login')
def admin_2fa_verify(request):
    if not request.user.is_staff:
        return redirect('home')

    profile = Admin2FAProfile.objects.filter(user=request.user, enabled=True).first()
    if not profile:
        return redirect('admin_2fa_setup')

    if request.method == 'POST':
        rl_key = f"admin_2fa_fail:{request.user.id}"
        failures = cache.get(rl_key, 0)
        if failures >= 5:
            messages.error(request, "Prea multe coduri greșite. Încearcă din nou peste 15 minute.")
            return render(request, 'admin_2fa/verify.html', {})

        code = (request.POST.get('code') or '').strip()
        if verify_totp(profile.get_secret(), code):
            cache.delete(rl_key)
            request.session['admin_2fa_verified'] = True
            return redirect('/admin/')
        cache.set(rl_key, failures + 1, timeout=900)
        messages.error(request, "Cod 2FA invalid.")

    return render(request, 'admin_2fa/verify.html', {})


# --- 6. FAVOURITES / WISHLIST ---

def favourites_view(request):
    from django.http import JsonResponse  # noqa: F401
    fav_raw = request.session.get('favourites', [])
    fav_ids = []
    for pid in fav_raw:
        try:
            fav_ids.append(int(pid))
        except (ValueError, TypeError):
            pass

    products_by_id = {p.id: p for p in Product.objects.with_images().filter(id__in=fav_ids)}
    favourite_products = [products_by_id[pid] for pid in fav_ids if pid in products_by_id]

    return render(request, 'favourites.html', {
        'products': favourite_products,
    })


@require_POST
def toggle_favourite(request, pk):
    product = get_object_or_404(Product, pk=pk)
    fav_raw = request.session.get('favourites', [])
    fav_ids = []
    for pid in fav_raw:
        try:
            val = int(pid)
            if val not in fav_ids:
                fav_ids.append(val)
        except (ValueError, TypeError):
            pass

    if product.id in fav_ids:
        fav_ids.remove(product.id)
        is_favourite = False
    else:
        fav_ids.append(product.id)
        is_favourite = True

    request.session['favourites'] = fav_ids
    request.session.modified = True

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.method == 'POST':
        return JsonResponse({
            'is_favourite': is_favourite,
            'count': len(fav_ids),
            'product_id': product.id,
        })

    return redirect(request.META.get('HTTP_REFERER', 'favourites'))