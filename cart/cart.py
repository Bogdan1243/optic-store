from decimal import Decimal
from django.conf import settings
from store.models import Product


class Cart:
    def __init__(self, request):
        self.session = request.session
        # Lazy read: do NOT create a session cookie until the cart is mutated.
        existing = self.session.get('session_key')
        self.cart = existing if isinstance(existing, dict) else {}

    def _save(self):
        self.session['session_key'] = self.cart
        self.session.modified = True

    def add(self, product, quantity=1, prescription=None, selected_size=None, rx_consent=False):
        product_id = str(product.id)
        qty = max(1, min(20, int(quantity or 1)))
        size_val = (selected_size or '').strip()
        if not size_val:
            size_val = product.size_list[0] if getattr(product, 'size_list', None) else (product.size or '')

        if product_id in self.cart:
            self.cart[product_id]['qty'] = str(qty)
            if size_val:
                self.cart[product_id]['size'] = size_val
            if prescription:
                self.cart[product_id]['prescription'] = prescription
                self.cart[product_id]['rx_consent'] = bool(rx_consent)
        else:
            self.cart[product_id] = {
                'price': str(product.price),
                'qty': str(qty),
                'size': size_val,
            }
            if prescription:
                self.cart[product_id]['prescription'] = prescription
                self.cart[product_id]['rx_consent'] = bool(rx_consent)

        self._save()

    def get_prods(self):
        product_ids = self.cart.keys()
        if not product_ids:
            return Product.objects.none()
        return Product.objects.filter(id__in=product_ids)

    def get_total(self):
        products = self.get_prods()
        total = Decimal('0.00')
        for product in products:
            entry = self.cart.get(str(product.id), {})
            qty = max(1, int(entry.get('qty', 1)))
            total += product.price * qty
        return total

    def get_total_qty(self):
        return sum(max(1, int(v.get('qty', 1))) for v in self.cart.values()) if self.cart else 0

    def get_shipping_cost(self):
        if not self.cart:
            return Decimal('0.00')
        base_shipping = Decimal(str(getattr(settings, 'SHIPPING_COST_RON', '0.00')))
        free_min_items = int(getattr(settings, 'FREE_SHIPPING_MIN_ITEMS', 3))
        if base_shipping <= 0 or self.get_total_qty() >= free_min_items:
            return Decimal('0.00')
        return base_shipping

    def get_grand_total(self):
        return self.get_total() + self.get_shipping_cost()

    def has_prescription_items(self):
        return any(bool(item.get('prescription')) for item in self.cart.values())

    def delete(self, product):
        product_id = str(product)
        if product_id in self.cart:
            del self.cart[product_id]
            self._save()

    def __len__(self):
        return len(self.cart)

    def clear(self):
        if 'session_key' in self.session:
            del self.session['session_key']
            self.session.modified = True
        self.cart = {}

    def get_quants(self):
        return self.cart

    def update(self, product, quantity):
        product_id = str(product)
        qty = max(1, min(20, int(quantity)))
        if product_id in self.cart:
            self.cart[product_id]['qty'] = str(qty)
            self._save()
        return self.cart
