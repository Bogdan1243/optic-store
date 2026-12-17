from decimal import Decimal, InvalidOperation
from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import path, reverse
from PIL import Image
from cart import bt_ipay
from .models import (
    ContactMessage,
    CookieConsentLog,
    DataAccessLog,
    Order,
    OrderItem,
    Product,
    ProductImage,
    ReturnRequest,
    Review,
)
from .excel_import import import_products_from_excel, generate_sample_xlsx, export_products_to_xlsx


def _validate_image_file(file_obj):
    if not file_obj:
        return
    try:
        pos = file_obj.tell()
    except Exception:
        pos = None
    try:
        img = Image.open(file_obj)
        img.verify()
    except Exception:
        raise forms.ValidationError("Fișierul încărcat nu este o imagine validă (PNG/JPG/WEBP).")
    finally:
        if pos is not None:
            try:
                file_obj.seek(pos)
            except Exception:
                pass


class MultipleFileInput(forms.FileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={'multiple': True}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if isinstance(data, (list, tuple)):
            files = [single_file_clean(d, initial) for d in data]
            for f in files:
                _validate_image_file(f)
            return files
        f = single_file_clean(data, initial)
        _validate_image_file(f)
        return f


class ProductAdminForm(forms.ModelForm):
    batch_images = MultipleFileField(
        required=False,
        label="Încărcare batch poze",
        help_text="Selectează mai multe imagini simultan din Finder (folosind Cmd + Click sau Shift + Click)."
    )

    class Meta:
        model = Product
        fields = '__all__'

    def clean_image(self):
        img = self.cleaned_data.get('image')
        if img and hasattr(img, 'read'):
            _validate_image_file(img)
        return img

    def clean_ar_image(self):
        img = self.cleaned_data.get('ar_image')
        if img and hasattr(img, 'read'):
            _validate_image_file(img)
        return img


class HasImageFilter(admin.SimpleListFilter):
    title = "Are imagine?"
    parameter_name = "has_image"

    def lookups(self, request, model_admin):
        return (
            ('yes', 'Cu imagine (vizibile pe site)'),
            ('no', 'Fără imagine (ascunse pe site)'),
        )

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.with_images()
        if self.value() == 'no':
            return queryset.without_images()
        return queryset


class ProductImageInline(admin.TabularInline):
    model = ProductImage
    extra = 1


class ProductAdmin(admin.ModelAdmin):
    form = ProductAdminForm
    list_display = ('brand', 'model_code', 'slug', 'category', 'color', 'color_hex', 'size', 'price', 'stock', 'has_image_badge', 'sex', 'created_at')
    list_editable = ('stock',)
    list_filter = (HasImageFilter, 'category', 'sex', 'stock', 'progressive_friendly', 'frame_shape')
    search_fields = ('brand', 'model_code', 'slug', 'color', 'description')
    readonly_fields = ('slug',)
    inlines = [ProductImageInline]
    actions = ['export_selected_to_excel', 'export_missing_images_to_excel']

    @admin.display(description="Imagine")
    def has_image_badge(self, obj):
        return "✅ Da" if obj.has_any_image else "❌ Ascuns (fără poză)"

    fieldsets = (
        ('Informații de Bază', {
            'fields': (
                'brand', 'model_code', 'slug', 'price', 'previous_price', 'lowest_price_30d',
                'stock', 'category', 'sex', 'color', 'color_hex', 'size', 'description',
                'image', 'ar_image', 'batch_images'
            )
        }),
        ('Conformitate Produs (Reg. UE 2016/425 & MDR 2017/745)', {
            'fields': ('ce_marked', 'filter_category', 'manufacturer_info')
        }),
        ('Specificații Cadru', {
            'fields': ('frame_shape', 'frame_material', 'frame_finish', 'rim_type', 'bridge_length', 'temple_length', 'hinge_to_hinge')
        }),
        ('Specificații Lentilă', {
            'fields': ('lens_color', 'lens_width', 'lens_height', 'lens_base')
        }),
        ('Potrivire & Rețetă', {
            'fields': ('face_shape', 'age_group', 'progressive_friendly')
        }),
    )

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('import-excel/', self.admin_site.admin_view(self.import_excel_view), name='product-import-excel'),
            path('export-excel/', self.admin_site.admin_view(self.export_excel_view), name='product-export-excel'),
            path('download-template/', self.admin_site.admin_view(self.download_template_view), name='product-download-template'),
        ]
        return custom_urls + urls

    def import_excel_view(self, request):
        if request.method == 'POST':
            excel_file = request.FILES.get('excel_file')
            zip_file = request.FILES.get('zip_file')

            if not excel_file:
                messages.error(request, "Te rugăm să selectezi un fișier Excel (.xlsx).")
                return HttpResponseRedirect(request.path)

            res = import_products_from_excel(excel_file, zip_file_or_path=zip_file)

            if res['errors']:
                for err in res['errors']:
                    messages.error(request, f"Eroare: {err}")
            else:
                msg = f"Import finalizat cu succes! Produse create: {res['created']}, actualizate: {res['updated']}."
                messages.success(request, msg)

                if res['warnings']:
                    for warn in res['warnings']:
                        messages.warning(request, f"Atenție: {warn}")

                return HttpResponseRedirect('../')

        context = {
            **self.admin_site.each_context(request),
            'title': 'Import Produse din Excel (XLSX)',
            'opts': self.model._meta,
        }
        return render(request, 'admin/store/product/excel_import.html', context)

    def export_excel_view(self, request):
        content = export_products_to_xlsx(Product.objects.all().order_by('id'))
        response = HttpResponse(
            content,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="products_export.xlsx"'
        return response

    @admin.action(description="📤 Export selected products to Excel (.xlsx)")
    def export_selected_to_excel(self, request, queryset):
        content = export_products_to_xlsx(queryset.order_by('id'))
        response = HttpResponse(
            content,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="products_selected_export.xlsx"'
        return response

    @admin.action(description="❌ Exportă toate produsele fără imagine (.xlsx)")
    def export_missing_images_to_excel(self, request, queryset):
        missing_qs = Product.objects.without_images().order_by('brand', 'model_code', 'id')
        content = export_products_to_xlsx(missing_qs)
        response = HttpResponse(
            content,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="products_missing_images.xlsx"'
        return response

    def download_template_view(self, request):
        content = generate_sample_xlsx()
        response = HttpResponse(
            content,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="product_import_template.xlsx"'
        return response

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        images = request.FILES.getlist('batch_images')
        for img in images:
            ProductImage.objects.create(product=form.instance, image=img)


class ReturnRequestAdmin(admin.ModelAdmin):
    list_display = ('id', 'order_number', 'full_name', 'email', 'phone', 'return_reason', 'refund_method', 'status', 'gdpr_anonymized', 'created_at')
    list_filter = ('status', 'return_reason', 'refund_method', 'gdpr_anonymized', 'created_at')
    search_fields = ('order_number', 'full_name', 'email', 'phone', 'products', 'iban')
    readonly_fields = ('created_at', 'gdpr_anonymized')


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    fields = ('product', 'quantity', 'price', 'decrypted_rx_summary')
    readonly_fields = ('product', 'quantity', 'price', 'decrypted_rx_summary')

    @admin.display(description="Date Rețetă (decriptate)")
    def decrypted_rx_summary(self, obj):
        if not obj.has_rx:
            return "—"
        rx = obj.get_rx_dict()
        return (
            f"OD: {rx.get('od_sph') or '0.00'}/{rx.get('od_cyl') or '0.00'}/{rx.get('od_axis') or '0'} | "
            f"OS: {rx.get('os_sph') or '0.00'}/{rx.get('os_cyl') or '0.00'}/{rx.get('os_axis') or '0'} | "
            f"PD: {rx.get('pd') or '-'}mm"
        )


class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'id', 'bt_order_number', 'full_name', 'email', 'phone', 'customer_type',
        'amount_paid', 'paid', 'payment_status', 'shipped', 'terms_accepted', 'rx_consent_given', 'date_ordered'
    )
    list_filter = ('paid', 'payment_status', 'customer_type', 'shipped', 'terms_accepted', 'rx_consent_given', 'rx_anonymized', 'delivery_anonymized', 'date_ordered')
    search_fields = ('id', 'full_name', 'email', 'phone', 'company_name', 'company_cui', 'gateway_order_id')
    readonly_fields = (
        'bt_order_number', 'date_ordered', 'gateway_order_id', 'payment_status',
        'terms_accepted', 'terms_accepted_at', 'rx_consent_timestamp', 'delivery_anonymized'
    )
    inlines = [OrderItemInline]
    actions = ['bt_deposit_selected', 'bt_reverse_selected', 'bt_refund_selected', 'bt_refresh_status_selected']

    @admin.display(description="orderNumber (BT iPay)")
    def bt_order_number(self, obj):
        return f"IMG-{obj.id}" if obj and obj.id else "—"

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('<path:object_id>/bt-status/', self.admin_site.admin_view(self.bt_status_view), name='order-bt-status'),
            path('<path:object_id>/bt-deposit/', self.admin_site.admin_view(self.bt_deposit_view), name='order-bt-deposit'),
            path('<path:object_id>/bt-reverse/', self.admin_site.admin_view(self.bt_reverse_view), name='order-bt-reverse'),
            path('<path:object_id>/bt-refund/', self.admin_site.admin_view(self.bt_refund_view), name='order-bt-refund'),
        ]
        return custom_urls + urls

    def _parse_amount(self, raw_amount, default_amount):
        if raw_amount is None or str(raw_amount).strip() == '':
            return Decimal(str(default_amount))
        try:
            amount = Decimal(str(raw_amount).strip())
        except (InvalidOperation, ValueError):
            raise bt_ipay.BTPaymentError("Suma introdusă nu este un număr valid.")
        if amount <= 0 or amount > Decimal(str(default_amount)):
            raise bt_ipay.BTPaymentError(f"Suma trebuie să fie între 0.01 și {default_amount} RON.")
        return amount

    def _execute_bt_deposit(self, request, order, amount_ron=None):
        amount = self._parse_amount(amount_ron, order.amount_paid)
        bt_ipay.deposit_order(order.gateway_order_id, amount_ron=amount)
        order.paid = True
        order.payment_status = 'DEPOSITED' if amount == order.amount_paid else 'PARTIALLY_DEPOSITED'
        order.save(update_fields=['paid', 'payment_status'])
        DataAccessLog.objects.create(
            actor=request.user if request.user.is_authenticated else None,
            action='BT_IPAY_DEPOSIT',
            target_model='Order',
            target_id=str(order.id),
        )
        return amount

    def _execute_bt_reverse(self, request, order):
        bt_ipay.reverse_order(order.gateway_order_id)
        was_paid = order.paid
        order.payment_status = 'REVERSED'
        if was_paid and not order.shipped:
            order.paid = False
            for item in order.orderitem_set.select_related('product').all():
                item.product.stock += item.quantity
                item.product.save(update_fields=['stock'])
        order.save(update_fields=['paid', 'payment_status'])
        DataAccessLog.objects.create(
            actor=request.user if request.user.is_authenticated else None,
            action='BT_IPAY_REVERSE',
            target_model='Order',
            target_id=str(order.id),
        )

    def _execute_bt_refund(self, request, order, amount_ron=None):
        amount = self._parse_amount(amount_ron, order.amount_paid)
        bt_ipay.refund_order(order.gateway_order_id, amount_ron=amount)
        order.payment_status = 'REFUNDED' if amount == order.amount_paid else 'PARTIALLY_REFUNDED'
        order.save(update_fields=['payment_status'])
        DataAccessLog.objects.create(
            actor=request.user if request.user.is_authenticated else None,
            action='BT_IPAY_REFUND',
            target_model='Order',
            target_id=str(order.id),
        )
        return amount

    def _execute_bt_status(self, order):
        info = bt_ipay.get_order_status(order.gateway_order_id)
        order.payment_status = info['status_label']
        order.save(update_fields=['payment_status'])
        return info

    def _handle_single_bt_action(self, request, object_id, handler):
        order = get_object_or_404(Order, pk=object_id)
        if not self.has_change_permission(request, order):
            raise PermissionDenied
        change_url = reverse('admin:store_order_change', args=[order.pk])
        if request.method != 'POST':
            return HttpResponseRedirect(change_url)
        try:
            msg = handler(order)
            messages.success(request, msg)
        except bt_ipay.BTPaymentError as exc:
            messages.error(request, str(exc))
        return HttpResponseRedirect(change_url)

    def bt_status_view(self, request, object_id):
        def run(order):
            info = self._execute_bt_status(order)
            return (
                f"Status actualizat BT iPay: {info['status_label']} (cod {info['order_status']}) | "
                f"orderNumber=IMG-{order.id} | mdOrder={order.gateway_order_id}"
            )
        return self._handle_single_bt_action(request, object_id, run)

    def bt_deposit_view(self, request, object_id):
        def run(order):
            amount = self._execute_bt_deposit(request, order, request.POST.get('amount'))
            return (
                f"Deposit (încasare) reușit: {amount} RON | "
                f"orderNumber=IMG-{order.id} | mdOrder={order.gateway_order_id}"
            )
        return self._handle_single_bt_action(request, object_id, run)

    def bt_reverse_view(self, request, object_id):
        def run(order):
            self._execute_bt_reverse(request, order)
            return (
                f"Reverse (anulare preautorizare) reușit | "
                f"orderNumber=IMG-{order.id} | mdOrder={order.gateway_order_id}"
            )
        return self._handle_single_bt_action(request, object_id, run)

    def bt_refund_view(self, request, object_id):
        def run(order):
            amount = self._execute_bt_refund(request, order, request.POST.get('amount'))
            return (
                f"Refund (rambursare) reușit: {amount} RON | "
                f"orderNumber=IMG-{order.id} | mdOrder={order.gateway_order_id}"
            )
        return self._handle_single_bt_action(request, object_id, run)

    @admin.action(description="💳 BT iPay: Deposit (Încasare 2-Phase integrală)")
    def bt_deposit_selected(self, request, queryset):
        for order in queryset:
            try:
                amount = self._execute_bt_deposit(request, order)
                messages.success(request, f"Deposit {amount} RON reușit (orderNumber=IMG-{order.id}, mdOrder={order.gateway_order_id}).")
            except bt_ipay.BTPaymentError as exc:
                messages.error(request, f"Comanda #{order.id}: {exc}")

    @admin.action(description="↩️ BT iPay: Reverse (Anulare preautorizare)")
    def bt_reverse_selected(self, request, queryset):
        for order in queryset:
            try:
                self._execute_bt_reverse(request, order)
                messages.success(request, f"Reverse reușit (orderNumber=IMG-{order.id}, mdOrder={order.gateway_order_id}).")
            except bt_ipay.BTPaymentError as exc:
                messages.error(request, f"Comanda #{order.id}: {exc}")

    @admin.action(description="💸 BT iPay: Refund (Rambursare integrală)")
    def bt_refund_selected(self, request, queryset):
        for order in queryset:
            try:
                amount = self._execute_bt_refund(request, order)
                messages.success(request, f"Refund {amount} RON reușit (orderNumber=IMG-{order.id}, mdOrder={order.gateway_order_id}).")
            except bt_ipay.BTPaymentError as exc:
                messages.error(request, f"Comanda #{order.id}: {exc}")

    @admin.action(description="🔄 BT iPay: Verifică status actual")
    def bt_refresh_status_selected(self, request, queryset):
        for order in queryset:
            if not order.gateway_order_id:
                messages.warning(request, f"Comanda #{order.id} nu are mdOrder.")
                continue
            try:
                info = self._execute_bt_status(order)
                messages.info(request, f"IMG-{order.id} (mdOrder={order.gateway_order_id}): {info['status_label']}")
            except bt_ipay.BTPaymentError as exc:
                messages.error(request, f"Comanda #{order.id}: {exc}")

    def change_view(self, request, object_id, form_url='', extra_context=None):
        order = self.get_object(request, object_id)
        if order and any(item.has_rx for item in order.orderitem_set.all()):
            DataAccessLog.objects.create(
                actor=request.user if request.user.is_authenticated else None,
                action='ADMIN_VIEW_RX_ORDER',
                target_model='Order',
                target_id=str(order.id),
            )
        return super().change_view(request, object_id, form_url, extra_context)


class CookieConsentLogAdmin(admin.ModelAdmin):
    list_display = ('consent_id', 'banner_version', 'necessary', 'preferences', 'statistics', 'marketing', 'created_at')
    list_filter = ('banner_version', 'preferences', 'statistics', 'marketing', 'created_at')
    readonly_fields = ('consent_id', 'banner_version', 'necessary', 'preferences', 'statistics', 'marketing', 'created_at')


class DataAccessLogAdmin(admin.ModelAdmin):
    list_display = ('action', 'target_model', 'target_id', 'actor', 'created_at')
    list_filter = ('action', 'target_model', 'created_at')
    readonly_fields = ('actor', 'action', 'target_model', 'target_id', 'created_at')


admin.site.register(Product, ProductAdmin)
admin.site.register(Order, OrderAdmin)
admin.site.register(OrderItem)
admin.site.register(Review)
admin.site.register(ReturnRequest, ReturnRequestAdmin)
admin.site.register(CookieConsentLog, CookieConsentLogAdmin)
admin.site.register(ContactMessage)
admin.site.register(DataAccessLog, DataAccessLogAdmin)