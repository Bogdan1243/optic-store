from django.db import models
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.core.cache import cache
from django.utils import timezone
from django.utils.text import slugify
from django.urls import reverse
from datetime import timedelta
import datetime
from django.contrib.auth.models import User
from .crypto import encrypt_rx_value, decrypt_rx_value

NAV_BRANDS_CACHE_KEY = 'nav_brands_by_category_v1'


class ProductQuerySet(models.QuerySet):
    def with_images(self):
        has_gallery = ProductImage.objects.filter(
            product_id=models.OuterRef('pk')
        ).exclude(image='').exclude(image__isnull=True)
        return self.annotate(_has_gallery=models.Exists(has_gallery)).filter(
            (~models.Q(image='') & models.Q(image__isnull=False)) | models.Q(_has_gallery=True)
        )

    def without_images(self):
        has_gallery = ProductImage.objects.filter(
            product_id=models.OuterRef('pk')
        ).exclude(image='').exclude(image__isnull=True)
        return self.annotate(_has_gallery=models.Exists(has_gallery)).filter(
            (models.Q(image='') | models.Q(image__isnull=True)) & models.Q(_has_gallery=False)
        )


class Product(models.Model):
    objects = ProductQuerySet.as_manager()

    slug = models.SlugField(max_length=200, unique=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    @property
    def is_new(self):
        return self.created_at >= timezone.now()- timedelta(days=1)
    brand = models.CharField(max_length=100)
    model_code = models.CharField(max_length=50, blank=True, null=True, db_index=True, verbose_name="Cod Model (ex: RB2140)")
    color = models.CharField(max_length=50)
    color_hex = models.CharField(max_length=30, blank=True, null=True, verbose_name="Cod Culoare / Hex (ex: #000000 sau #8B4513)")
    size = models.CharField(max_length=20)
    price= models.DecimalField(max_digits=10, decimal_places=2)
    previous_price = models.DecimalField(
        max_digits=10, decimal_places=2, blank=True, null=True,
        verbose_name="Preț anterior (reducere)"
    )
    lowest_price_30d = models.DecimalField(
        max_digits=10, decimal_places=2, blank=True, null=True,
        verbose_name="Cel mai mic preț din ultimele 30 zile (Omnibus)"
    )
    price_updated_at = models.DateTimeField(blank=True, null=True, verbose_name="Ultima actualizare preț")
    stock = models.PositiveIntegerField(default=1, verbose_name="Stoc")
    image = models.ImageField(upload_to='products/%Y/%m/%d')
    ar_image = models.ImageField(upload_to='uploads/ar_images/', blank=True, null=True,
                                 help_text="Upload a transparent PNG of the glasses front-view.")
    description = models.TextField(blank = True, null = True)

    @property
    def in_stock(self):
        return self.stock > 0

    @property
    def has_any_image(self):
        if self.image:
            return True
        return self.images.exclude(image='').exclude(image__isnull=True).exists()

    @property
    def get_image_url(self):
        if self.image:
            try:
                return self.image.url
            except ValueError:
                pass
        first_img = self.images.first() if hasattr(self, 'images') else None
        if first_img and first_img.image:
            try:
                return first_img.image.url
            except ValueError:
                pass
        return ''


    CATEGORY_CHOICES = [
        ('SUN', 'Sunglasses'),
        ('OPT', 'Optical')
    ]
    SEX_CHOICES = (
        ('Men', 'Men'),
        ('Women', 'Women'),
        ('Children', 'Children'),
        ('Unisex', 'Unisex'),
    )
    category = models.CharField(max_length = 50, choices = CATEGORY_CHOICES, default = 'SUN')
    sex = models.CharField(max_length = 50, choices = SEX_CHOICES, default = 'Unisex')

    # --- DETALII PRODUS (SPECIFICAȚII) ---
    # Cadru
    frame_shape = models.CharField(max_length=50, blank=True, null=True, verbose_name="Formă cadru")
    frame_material = models.CharField(max_length=50, blank=True, null=True, verbose_name="Material cadru/față")
    frame_finish = models.CharField(max_length=50, blank=True, null=True, verbose_name="Finisaj")
    rim_type = models.CharField(max_length=50, blank=True, null=True, verbose_name="Tip margine")
    bridge_length = models.CharField(max_length=20, blank=True, null=True, verbose_name="Lungime punte")
    temple_length = models.CharField(max_length=20, blank=True, null=True, verbose_name="Lungime brațe")
    hinge_to_hinge = models.CharField(max_length=50, blank=True, null=True, verbose_name="Balama-la-balama")

    # Lentilă
    lens_color = models.CharField(max_length=50, blank=True, null=True, verbose_name="Culoare lentile")
    lens_width = models.CharField(max_length=20, blank=True, null=True, verbose_name="Lățime lentilă")
    lens_height = models.CharField(max_length=20, blank=True, null=True, verbose_name="Înălțime lentilă")
    lens_base = models.CharField(max_length=50, blank=True, null=True, verbose_name="Bază lentilă")

    # General
    face_shape = models.CharField(max_length=50, blank=True, null=True, verbose_name="Forma feței")
    progressive_friendly = models.BooleanField(default=False, verbose_name="Progressive friendly / Rețetă")
    age_group = models.CharField(max_length=50, blank=True, null=True, verbose_name="Grup de vârstă")

    # Conformitate produs (Reg. UE 2016/425 & MDR 2017/745)
    FILTER_CATEGORY_CHOICES = [
        ('0', 'Categoria 0 (80–100% transmisie lumină)'),
        ('1', 'Categoria 1 (43–80% transmisie lumină)'),
        ('2', 'Categoria 2 (18–43% transmisie lumină)'),
        ('3', 'Categoria 3 (8–18% transmisie lumină)'),
        ('4', 'Categoria 4 (3–8% transmisie lumină — nu se folosesc la condus)'),
    ]
    ce_marked = models.BooleanField(default=True, verbose_name="Marcaj CE")
    filter_category = models.CharField(
        max_length=5, choices=FILTER_CATEGORY_CHOICES, blank=True, null=True,
        verbose_name="Categorie filtru UV (0–4)"
    )
    manufacturer_info = models.CharField(
        max_length=255, blank=True, null=True,
        verbose_name="Producător / Importator UE"
    )

    def __str__(self):
        return f"{self.brand} - {self.color} ({self.get_category_display()})"

    def _generate_slug(self):
        """Generate a URL-friendly slug from model_code + color.
        Examples: '0VO5239' + 'Negru' → 'vo5239-negru'
                  '0RB2132' + 'Negru Mat' → 'rb2132-negru-mat'
        Falls back to brand + color for products without model_code.
        """
        if self.model_code:
            # Strip leading '0' from codes like '0VO5239' → 'VO5239'
            code = self.model_code.lstrip('0')
        else:
            code = self.brand

        base_slug = slugify(f"{code}-{self.color}")
        if not base_slug:
            base_slug = slugify(f"{self.brand}-{self.pk or 'new'}")

        # Ensure uniqueness
        slug = base_slug
        counter = 2
        while Product.objects.filter(slug=slug).exclude(pk=self.pk).exists():
            slug = f"{base_slug}-{counter}"
            counter += 1
        return slug

    def save(self, *args, **kwargs):
        if self.pk:
            old_row = Product.objects.filter(pk=self.pk).values('price', 'lowest_price_30d', 'price_updated_at').first()
            if old_row and old_row['price'] is not None and self.price is not None:
                from decimal import Decimal
                old_price = Decimal(str(old_row['price']))
                new_price = Decimal(str(self.price))
                if new_price != old_price:
                    if new_price < old_price:
                        if not self.previous_price:
                            self.previous_price = old_price
                        recent = (
                            old_row['price_updated_at'] is not None
                            and old_row['price_updated_at'] >= timezone.now() - timedelta(days=30)
                        )
                        if recent and old_row['lowest_price_30d'] is not None:
                            self.lowest_price_30d = min(Decimal(str(old_row['lowest_price_30d'])), old_price)
                        else:
                            self.lowest_price_30d = old_price
                    self.price_updated_at = timezone.now()
        else:
            if self.lowest_price_30d is None and self.price is not None:
                self.lowest_price_30d = self.price
            if self.price_updated_at is None:
                self.price_updated_at = timezone.now()

        if not self.slug:
            # Need pk for uniqueness check on first save
            if not self.pk:
                super().save(*args, **kwargs)
                args = ()
                kwargs.pop('force_insert', None)
            self.slug = self._generate_slug()
        super().save(*args, **kwargs)

    @property
    def has_active_discount(self):
        return bool(self.previous_price and self.price and self.previous_price > self.price)

    @property
    def omnibus_reference_price(self):
        if self.lowest_price_30d and self.lowest_price_30d > self.price:
            return self.lowest_price_30d
        return self.previous_price

    def get_absolute_url(self):
        return reverse('product_detail', kwargs={'slug': self.slug})

    @property
    def has_specs(self):
        return any([
            self.frame_shape, self.frame_material, self.frame_finish, self.rim_type,
            self.bridge_length, self.temple_length, self.hinge_to_hinge, self.lens_color, self.lens_width,
            self.lens_height, self.lens_base, self.face_shape, self.progressive_friendly,
            self.age_group
        ])

    def get_all_variants(self):
        """Returns all visible (with-image) products in the same model_code group, including self."""
        if self.model_code:
            return Product.objects.with_images().filter(model_code=self.model_code).order_by('id')
        return Product.objects.with_images().filter(id=self.id)

    def get_other_variants(self):
        """Returns all other visible (with-image) products in the same model_code group, excluding self."""
        if self.model_code:
            return Product.objects.with_images().filter(model_code=self.model_code).exclude(id=self.id).order_by('id')
        return Product.objects.none()

    @property
    def size_list(self):
        """Returns a list of individual sizes parsed from the size field (e.g. 'S, M' -> ['S', 'M'])."""
        if not self.size:
            return []
        return [s.strip() for s in str(self.size).split(',') if s.strip()]


    @property
    def get_color_hex_default(self):
        """Fallback color hex helper for standard color names if color_hex is not set."""
        if self.color_hex:
            return self.color_hex
        color_map = {
            'black': '#111111',
            'negru': '#111111',
            'gold': '#D4AF37',
            'auriu': '#D4AF37',
            'auresiu': '#D4AF37',
            'silver': '#C0C0C0',
            'argintiu': '#C0C0C0',
            'tortoise': '#543D2B',
            'brown': '#654321',
            'maro': '#654321',
            'beige': '#F5F5DC',
            'bej': '#D2B48C',
            'blue': '#1E3A8A',
            'albastru': '#1E3A8A',
            'red': '#B91C1C',
            'rosu': '#B91C1C',
            'green': '#047857',
            'verde': '#047857',
            'pink': '#EC4899',
            'roz': '#EC4899',
            'transparent': 'rgba(220,220,220,0.5)',
        }
        cleaned = (self.color or '').lower().strip()
        for key, val in color_map.items():
            if key in cleaned:
                return val
        return '#777777'

class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='products/gallery/%Y/%m/%d')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Gallery Image ({self.id}) for {self.product.brand}"

class Order(models.Model):
    CUSTOMER_TYPE_CHOICES = [
        ('PF', 'Persoană Fizică'),
        ('PJ', 'Persoană Juridică (B2B)'),
    ]

    # Link to a user, but allow it to be empty (null=True) for Guest Checkout & fiscal retention after account deletion
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    full_name = models.CharField(max_length=250)
    email = models.EmailField(max_length=250)
    phone = models.CharField(max_length=50, blank=True, default='', verbose_name="Telefon")
    shipping_address = models.TextField(max_length=15000)

    # B2B / Billing fields (optional for PF, required for PJ)
    customer_type = models.CharField(max_length=10, choices=CUSTOMER_TYPE_CHOICES, default='PF', verbose_name="Tip client")
    company_name = models.CharField(max_length=250, blank=True, default='', verbose_name="Denumire firmă")
    company_cui = models.CharField(max_length=50, blank=True, default='', verbose_name="CUI / CIF")
    company_reg_com = models.CharField(max_length=50, blank=True, default='', verbose_name="Nr. Reg. Com.")
    billing_address = models.TextField(max_length=2000, blank=True, default='', verbose_name="Adresă facturare")

    # Financials
    shipping_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    amount_paid = models.DecimalField(max_digits=10, decimal_places=2)
    date_ordered = models.DateTimeField(auto_now_add=True)
    gateway_order_id = models.CharField(
        max_length=255, blank=True, null=True, db_index=True,
        verbose_name="ID Comandă BT iPay"
    )
    payment_status = models.CharField(max_length=50, default='PENDING', verbose_name="Status Plată")

    # Legal & GDPR consent / retention tracking
    terms_accepted = models.BooleanField(default=False, verbose_name="Acceptare Termeni și Condiții")
    terms_accepted_at = models.DateTimeField(blank=True, null=True)
    rx_consent_given = models.BooleanField(default=False, verbose_name="Consimțământ explicit Art. 9 GDPR")
    rx_consent_timestamp = models.DateTimeField(blank=True, null=True)
    rx_anonymized = models.BooleanField(default=False)
    delivery_anonymized = models.BooleanField(default=False)

    # Logistics
    shipped = models.BooleanField(default=False)
    date_shipped = models.DateTimeField(blank=True, null=True)

    paid = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        was_paid = False
        if self.pk:
            old = Order.objects.filter(pk=self.pk).values('paid').first()
            if old:
                was_paid = old['paid']
        super().save(*args, **kwargs)
        if self.paid and not was_paid:
            for item in self.orderitem_set.select_related('product').all():
                product = item.product
                product.stock = max(0, product.stock - item.quantity)
                product.save(update_fields=['stock'])

    def __str__(self):
        return f'Order - {str(self.id)}'


# 2. The Items (What they bought)
class OrderItem(models.Model):
    RX_FIELDS = ('od_sph', 'od_cyl', 'od_axis', 'os_sph', 'os_cyl', 'os_axis', 'pd')

    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    order = models.ForeignKey(Order, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    quantity = models.PositiveIntegerField(default=1)
    price = models.DecimalField(max_digits=10, decimal_places=2)

    # Encrypted at rest via store.crypto when set through set_rx_data()
    od_sph = models.CharField(max_length=255, blank=True, null=True)
    od_cyl = models.CharField(max_length=255, blank=True, null=True)
    od_axis = models.CharField(max_length=255, blank=True, null=True)
    os_sph = models.CharField(max_length=255, blank=True, null=True)
    os_cyl = models.CharField(max_length=255, blank=True, null=True)
    os_axis = models.CharField(max_length=255, blank=True, null=True)
    pd = models.CharField(max_length=255, blank=True, null=True)

    def set_rx_data(self, rx_dict):
        if not rx_dict:
            return
        for field in self.RX_FIELDS:
            val = rx_dict.get(field)
            setattr(self, field, encrypt_rx_value(val) if val else None)

    def get_rx_dict(self):
        return {field: decrypt_rx_value(getattr(self, field)) for field in self.RX_FIELDS}

    @property
    def has_rx(self):
        return bool(self.pd)

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        super().save(*args, **kwargs)
        if is_new and self.order_id and self.order.paid:
            product = self.product
            product.stock = max(0, product.stock - self.quantity)
            product.save(update_fields=['stock'])

    def __str__(self):
        return f"{self.quantity} x {self.product.brand}"
class Review(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    rating = models.IntegerField(default=5) # 1 to 5 stars
    comment = models.TextField(max_length=500, blank=True)
    verified_purchase = models.BooleanField(default=False, verbose_name="Achiziție verificată")
    date_added = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} on {self.product.brand}"


class ReturnRequest(models.Model):
    REASON_CHOICES = [
        ('nepotrivire', 'Nu mi se potrivesc / Decizie personală (fără motiv)'),
        ('defect', 'Produs cu defect de fabricație'),
        ('gresit', 'Produs greșit / Nu corespunde specificațiilor din comandă'),
        ('altul', 'Alt motiv'),
    ]

    REFUND_METHOD_CHOICES = [
        ('card', 'Restituire automată pe cardul utilizat la plata comenzii inițiale'),
        ('iban', 'Transfer bancar în contul IBAN'),
    ]

    STATUS_CHOICES = [
        ('pending', 'În așteptare'),
        ('approved', 'Aprobat'),
        ('rejected', 'Respins'),
        ('refunded', 'Rambursat'),
    ]

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    order_number = models.CharField(max_length=100, verbose_name="Număr Comandă")
    full_name = models.CharField(max_length=250, verbose_name="Nume și Prenume")
    email = models.EmailField(max_length=250, verbose_name="Adresă de E-mail")
    phone = models.CharField(max_length=50, verbose_name="Număr de Telefon")
    products = models.TextField(verbose_name="Produse de returnat")
    return_reason = models.CharField(
        max_length=50,
        choices=REASON_CHOICES,
        default='nepotrivire',
        verbose_name="Motivul returului"
    )
    refund_method = models.CharField(
        max_length=30,
        choices=REFUND_METHOD_CHOICES,
        default='card',
        verbose_name="Metoda de rambursare"
    )
    iban = models.CharField(max_length=60, blank=True, null=True, verbose_name="Cont IBAN")
    account_holder = models.CharField(max_length=250, blank=True, null=True, verbose_name="Titular Cont")
    observations = models.TextField(blank=True, null=True, verbose_name="Observații suplimentare")
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='pending', verbose_name="Status")
    gdpr_anonymized = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Data solicitării")

    class Meta:
        verbose_name = "Solicitare Retur"
        verbose_name_plural = "Solicitări Retur"
        ordering = ['-created_at']

    def __str__(self):
        return f"Retur #{self.id} - Comanda {self.order_number} ({self.full_name})"


class CookieConsentLog(models.Model):
    """Logs anonymized visitor cookie preferences (Legea 506/2004 & GDPR)."""

    consent_id = models.CharField(max_length=64, db_index=True)
    banner_version = models.CharField(max_length=32, default='v1.0')
    necessary = models.BooleanField(default=True)
    preferences = models.BooleanField(default=False)
    statistics = models.BooleanField(default=False)
    marketing = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Jurnal Consimțământ Cookies"
        verbose_name_plural = "Jurnal Consimțământ Cookies"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.consent_id[:8]} ({self.banner_version}) @ {self.created_at:%Y-%m-%d %H:%M}"


class ContactMessage(models.Model):
    """Minimal contact inquiries with retention support."""

    name = models.CharField(max_length=150)
    email = models.EmailField(max_length=250)
    message = models.TextField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Mesaj Contact"
        verbose_name_plural = "Mesaje Contact"
        ordering = ['-created_at']

    def __str__(self):
        return f"Mesaj de la {self.name} ({self.created_at:%Y-%m-%d})"


class DataAccessLog(models.Model):
    """Audit log for accessing sensitive prescription data or GDPR DSAR actions."""

    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=100)
    target_model = models.CharField(max_length=100)
    target_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Jurnal Acces Date Sensibile"
        verbose_name_plural = "Jurnal Acces Date Sensibile"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.action} {self.target_model}#{self.target_id} @ {self.created_at:%Y-%m-%d %H:%M}"


class Admin2FAProfile(models.Model):
    """Stores encrypted TOTP secret for staff/superuser 2FA on Django Admin."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='admin_2fa')
    encrypted_secret = models.CharField(max_length=255)
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def set_secret(self, raw_secret):
        self.encrypted_secret = encrypt_rx_value(raw_secret)

    def get_secret(self):
        return decrypt_rx_value(self.encrypted_secret)

    def __str__(self):
        state = "activ" if self.enabled else "în așteptare"
        return f"2FA {self.user.username} ({state})"


@receiver(post_save, sender=Product)
@receiver(post_delete, sender=Product)
@receiver(post_save, sender=ProductImage)
@receiver(post_delete, sender=ProductImage)
def invalidate_nav_brands_cache(sender, **kwargs):
    """Invalidate cached navbar brand lists whenever catalog products or images change."""
    cache.delete(NAV_BRANDS_CACHE_KEY)