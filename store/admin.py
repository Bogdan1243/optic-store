from django import forms
from django.contrib import admin, messages
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import path
from PIL import Image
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
    list_display = ('id', 'order_number', 'full_name', 'email', 'phone', 'return_reason', 'refund_method', 'status', 'created_at')
    list_filter = ('status', 'return_reason', 'refund_method', 'created_at')
    search_fields = ('order_number', 'full_name', 'email', 'phone', 'products', 'iban')
    readonly_fields = ('created_at',)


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
    list_display = ('id', 'full_name', 'email', 'amount_paid', 'paid', 'payment_status', 'shipped', 'rx_consent_given', 'date_ordered')
    list_filter = ('paid', 'payment_status', 'shipped', 'rx_consent_given', 'rx_anonymized', 'date_ordered')
    search_fields = ('id', 'full_name', 'email', 'gateway_order_id')
    readonly_fields = ('date_ordered', 'gateway_order_id', 'payment_status', 'rx_consent_timestamp')
    inlines = [OrderItemInline]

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