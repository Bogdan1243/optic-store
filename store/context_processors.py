from decimal import Decimal
from django.conf import settings
from django.core.cache import cache
from .models import NAV_BRANDS_CACHE_KEY, Product


def nav_brands(request):
    """Brands available per category (only products with images), used by the navbar mega-menu."""
    cached_brands = cache.get(NAV_BRANDS_CACHE_KEY)
    if cached_brands is None:
        rows = (
            Product.objects.with_images()
            .values_list('category', 'brand')
            .distinct()
            .order_by('brand')
        )
        brands = {'OPT': [], 'SUN': []}
        for category, brand in rows:
            if category in brands and brand and brand not in brands[category]:
                brands[category].append(brand)
        cached_brands = {
            'OPT': brands['OPT'],
            'SUN': brands['SUN'],
            'ALL': sorted(set(brands['OPT']) | set(brands['SUN'])),
        }
        cache.set(NAV_BRANDS_CACHE_KEY, cached_brands, timeout=300)

    fav_raw = request.session.get('favourites', []) if hasattr(request, 'session') else []
    favourite_ids = []
    for pid in fav_raw:
        try:
            favourite_ids.append(int(pid))
        except (ValueError, TypeError):
            pass

    return {
        'nav_opt_brands': list(cached_brands['OPT']),
        'nav_sun_brands': list(cached_brands['SUN']),
        'nav_all_brands': list(cached_brands['ALL']),
        'favourite_ids': favourite_ids,
        'favourites_count': len(favourite_ids),
    }


def legal_context(request):
    """Provides shared business identification, shipping rules, and case-B flags."""
    shipping_cost = Decimal(str(getattr(settings, 'SHIPPING_COST_RON', '0.00')))
    free_min_items = int(getattr(settings, 'FREE_SHIPPING_MIN_ITEMS', 3))
    if shipping_cost <= 0:
        shipping_summary = (
            f"Livrare gratuită la comenzi de minim {free_min_items} produse "
            "(sub 3 produse: [DE COMPLETAT: tarif curier])."
        )
    else:
        shipping_summary = (
            f"Livrare gratuită la comenzi de minim {free_min_items} produse "
            f"(sub {free_min_items} produse: {shipping_cost:.2f} RON)."
        )
    return {
        'company_info': getattr(settings, 'COMPANY_INFO', {}),
        'prescription_enabled': getattr(settings, 'PRESCRIPTION_ENABLED', False),
        'shipping_cost_default': shipping_cost,
        'free_shipping_min_items': free_min_items,
        'shipping_summary': shipping_summary,
    }
