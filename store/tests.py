import io
import zipfile
import openpyxl
from django.test import TestCase, override_settings
from store.models import Product, ProductImage
from store.excel_import import import_products_from_excel, generate_sample_xlsx


@override_settings(DEFAULT_FILE_STORAGE='django.core.files.storage.FileSystemStorage')
class ExcelImportTestCase(TestCase):

    def test_generate_sample_xlsx(self):
        content = generate_sample_xlsx()
        self.assertTrue(len(content) > 0)
        wb = openpyxl.load_workbook(io.BytesIO(content))
        ws = wb.active
        headers = [cell.value for cell in ws[1]]
        self.assertIn('brand', headers)
        self.assertIn('price', headers)
        self.assertIn('color', headers)
        self.assertIn('size', headers)

    def test_import_products_without_images(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['brand', 'model_code', 'color', 'size', 'price', 'category', 'sex', 'description'])
        ws.append(['Gucci', 'GG0001', 'Gold', '54-18', 299.99, 'SUN', 'Women', 'Luxury sunglasses'])

        excel_io = io.BytesIO()
        wb.save(excel_io)
        excel_io.seek(0)

        res = import_products_from_excel(excel_io)
        self.assertEqual(res['created'], 1)
        self.assertEqual(res['updated'], 0)
        self.assertEqual(len(res['errors']), 0)

        product = Product.objects.get(brand='Gucci', color='Gold')
        self.assertEqual(float(product.price), 299.99)
        self.assertEqual(product.model_code, 'GG0001')
        self.assertEqual(product.sex, 'Women')

    def test_import_products_with_zip_images(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['brand', 'color', 'size', 'price', 'image', 'ar_image', 'gallery_images'])
        ws.append(['Prada', 'Black', '52-20', 350.00, 'prada_front.jpg', 'prada_ar.png', 'prada_side.jpg'])

        excel_io = io.BytesIO()
        wb.save(excel_io)
        excel_io.seek(0)

        zip_io = io.BytesIO()
        with zipfile.ZipFile(zip_io, 'w') as zf:
            zf.writestr('prada_front.jpg', b'fake_jpg_data')
            zf.writestr('prada_ar.png', b'fake_png_data')
            zf.writestr('prada_side.jpg', b'fake_side_data')
        zip_io.seek(0)

        res = import_products_from_excel(excel_io, zip_file_or_path=zip_io)
        self.assertEqual(res['created'], 1)

        product = Product.objects.get(brand='Prada', color='Black')
        self.assertTrue(bool(product.image))
        self.assertTrue(bool(product.ar_image))

        gallery_count = ProductImage.objects.filter(product=product).count()
        self.assertEqual(gallery_count, 1)

    def test_import_updates_existing_product(self):
        Product.objects.create(
            brand='Tom Ford',
            color='Havana',
            size='51-19',
            price=200.00,
            category='SUN'
        )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['brand', 'color', 'size', 'price', 'category'])
        ws.append(['Tom Ford', 'Havana', '51-19', 249.99, 'SUN'])

        excel_io = io.BytesIO()
        wb.save(excel_io)
        excel_io.seek(0)

        res = import_products_from_excel(excel_io)
        self.assertEqual(res['created'], 0)
        self.assertEqual(res['updated'], 1)

        product = Product.objects.get(brand='Tom Ford', color='Havana')
        self.assertEqual(float(product.price), 249.99)

    def test_export_and_reimport_products(self):
        from store.excel_import import export_products_to_xlsx

        p = Product.objects.create(
            brand='Armani Exchange',
            model_code='0AX1019',
            color='Negru',
            size='M',
            price=400.00,
            category='OPT',
            bridge_length='145',
            temple_length=None,
        )

        xlsx_bytes = export_products_to_xlsx()
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        ws = wb.active
        headers = [cell.value for cell in ws[1]]
        self.assertIn('id', headers)
        self.assertIn('bridge_length', headers)
        self.assertIn('temple_length', headers)

        bridge_col = headers.index('bridge_length') + 1
        temple_col = headers.index('temple_length') + 1

        # Fix bridge_length and temple_length in the exported sheet
        ws.cell(row=2, column=bridge_col, value='18')
        ws.cell(row=2, column=temple_col, value='145')

        updated_io = io.BytesIO()
        wb.save(updated_io)
        updated_io.seek(0)

        res = import_products_from_excel(updated_io)
        self.assertEqual(res['created'], 0)
        self.assertEqual(res['updated'], 1)

        p.refresh_from_db()
        self.assertEqual(p.bridge_length, '18')
        self.assertEqual(p.temple_length, '145')


class SearchTestCase(TestCase):

    def setUp(self):
        self.p1 = Product.objects.create(
            brand='Ray-Ban',
            model_code='0RB2132',
            color='Negru Mat',
            size='M',
            price=990.00,
            category='SUN',
            image='products/test_rb2132.png',
        )
        self.p2 = Product.objects.create(
            brand='Armani Exchange',
            model_code='0AX1019',
            color='Negru',
            size='M',
            price=400.00,
            category='OPT',
            image='products/test_ax1019.png',
        )

    def test_search_by_brand_name(self):
        response = self.client.get('/shop/', {'q': 'Ray-Ban'})
        self.assertEqual(response.status_code, 200)
        products = list(response.context['products'])
        self.assertEqual(products, [self.p1])

    def test_search_by_brand_name_without_hyphen(self):
        response = self.client.get('/shop/', {'q': 'Ray Ban'})
        self.assertEqual(response.status_code, 200)
        products = list(response.context['products'])
        self.assertEqual(products, [self.p1])

    def test_search_by_product_code(self):
        response = self.client.get('/shop/', {'q': 'RB2132'})
        self.assertEqual(response.status_code, 200)
        products = list(response.context['products'])
        self.assertEqual(products, [self.p1])

        response2 = self.client.get('/shop/', {'q': '0AX1019'})
        self.assertEqual(response2.status_code, 200)
        products2 = list(response2.context['products'])
        self.assertEqual(products2, [self.p2])


class FavouritesTestCase(TestCase):

    def setUp(self):
        self.product = Product.objects.create(
            brand='Ray-Ban',
            model_code='0RB2132',
            color='Negru Mat',
            size='M',
            price=990.00,
            category='SUN',
            image='products/test_fav.png',
        )

    def test_toggle_favourite_and_view_page(self):
        # Add to favourites
        res1 = self.client.post(f'/favourites/toggle/{self.product.id}/')
        self.assertEqual(res1.status_code, 200)
        data1 = res1.json()
        self.assertTrue(data1['is_favourite'])
        self.assertEqual(data1['count'], 1)

        # View favourites page
        fav_page = self.client.get('/favourites/')
        self.assertEqual(fav_page.status_code, 200)
        self.assertEqual(list(fav_page.context['products']), [self.product])

        # Remove from favourites
        res2 = self.client.post(f'/favourites/toggle/{self.product.id}/')
        self.assertEqual(res2.status_code, 200)
        data2 = res2.json()
        self.assertFalse(data2['is_favourite'])
        self.assertEqual(data2['count'], 0)


class ReturnPageAndFormTestCase(TestCase):

    def test_livrare_si_retur_page_renders(self):
        response = self.client.get('/livrare-si-retur/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Termenul de retur')
        self.assertContains(response, 'Condiții de acceptare a returului')
        self.assertContains(response, 'Produse eligibile pentru retur')
        self.assertContains(response, 'Formular de Retur')

    def test_formular_retur_page_renders(self):
        response = self.client.get('/formular-retur/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Formular de Retur')

    def test_submit_valid_return_request(self):
        from store.models import ReturnRequest
        post_data = {
            'order_number': '#1055',
            'full_name': 'Ion Popescu',
            'email': 'ion@example.com',
            'phone': '0722123456',
            'products': '1x Ray-Ban RB2132 Negru Mat',
            'return_reason': 'nepotrivire',
            'refund_method': 'iban',
            'iban': 'RO49AAAA1B31007593840000',
            'account_holder': 'Ion Popescu',
            'observations': 'Coletul este pregătit.',
            'accept_conditions': 'on',
        }
        response = self.client.post('/livrare-si-retur/', post_data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ReturnRequest.objects.count(), 1)
        req = ReturnRequest.objects.first()
        self.assertEqual(req.order_number, '#1055')
        self.assertEqual(req.iban, 'RO49AAAA1B31007593840000')

    def test_iban_required_when_refund_method_is_iban(self):
        from store.models import ReturnRequest
        post_data = {
            'order_number': '#1056',
            'full_name': 'Ion Popescu',
            'email': 'ion@example.com',
            'phone': '0722123456',
            'products': '1x Ray-Ban RB2132',
            'return_reason': 'nepotrivire',
            'refund_method': 'iban',
            'iban': '',
            'accept_conditions': 'on',
        }
        response = self.client.post('/formular-retur/', post_data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ReturnRequest.objects.count(), 0)
        self.assertTrue(response.context['form'].errors.get('iban'))


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class StockAndOrderTestCase(TestCase):

    def setUp(self):
        self.product = Product.objects.create(
            brand='Ray-Ban',
            model_code='0RB2140',
            color='Negru',
            size='M',
            price=850.00,
            category='SUN',
            image='products/test_rb2140.png',
        )

    def test_default_stock_is_one(self):
        self.assertEqual(self.product.stock, 1)
        self.assertTrue(self.product.in_stock)

    def test_order_paid_makes_product_unavailable(self):
        from unittest.mock import patch
        from django.core import mail
        from store.models import Order, OrderItem

        order = Order.objects.create(
            full_name='Client 1',
            email='client1@example.com',
            shipping_address='Str. Principala 1',
            amount_paid=850.00,
            gateway_order_id='bt-ord-verified-123',
            paid=False,
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            price=self.product.price,
        )

        # Bare ?order_id=... bypass attempt MUST NOT mark order as paid
        bypass_res = self.client.get(f'/cart/payment_success/?order_id={order.id}')
        self.assertEqual(bypass_res.status_code, 302)
        order.refresh_from_db()
        self.assertFalse(order.paid)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 1)

        # Verified BT iPay order status marks order paid, decrements stock, and emails customer
        with patch('cart.bt_ipay.get_order_status', return_value={'paid': True, 'order_status': 2}):
            res = self.client.get('/cart/payment_success/?orderId=bt-ord-verified-123')
            self.assertEqual(res.status_code, 302)

        order.refresh_from_db()
        self.assertTrue(order.paid)
        self.assertEqual(order.payment_status, 'PAID')
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock, 0)
        self.assertFalse(self.product.in_stock)
        self.assertTrue(any('client1@example.com' in m.to for m in mail.outbox))

        # Second client tries to add the now out-of-stock product to cart
        add_res = self.client.post('/cart/add/', {
            'action': 'post',
            'product_id': self.product.id,
            'product_qty': 1,
        })
        self.assertEqual(add_res.status_code, 400)
        self.assertIn('error', add_res.json())

        # Product detail page shows Stoc Epuizat and disabled button
        detail_res = self.client.get(f'/product/{self.product.slug}/')
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, 'Stoc Epuizat')

    def test_process_order_blocks_out_of_stock_product_already_in_cart(self):
        from store.models import Order
        # Client adds product while it is in stock
        add_res = self.client.post('/cart/add/', {
            'action': 'post',
            'product_id': self.product.id,
            'product_qty': 1,
        })
        self.assertEqual(add_res.status_code, 200)

        # Another client buys it first -> stock becomes 0
        self.product.stock = 0
        self.product.save()

        # First client tries to place order
        order_res = self.client.post('/cart/process_order/', {
            'full_name': 'Client 2',
            'email': 'client2@example.com',
            'shipping_address': 'Str. Secundara 2',
        })
        self.assertRedirects(order_res, '/cart/')
        self.assertEqual(Order.objects.count(), 0)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class LegalAndSecurityComplianceTestCase(TestCase):

    def setUp(self):
        self.sun_product = Product.objects.create(
            brand='Ray-Ban',
            model_code='0RB2132',
            color='Negru Mat',
            size='M',
            price=900.00,
            category='SUN',
            filter_category='4',
            manufacturer_info='Luxottica Group S.p.A., Milano',
            image='products/test_sun.png',
        )
        self.opt_product = Product.objects.create(
            brand='Armani Exchange',
            model_code='0AX1019',
            color='Negru',
            size='M',
            price=500.00,
            category='OPT',
            image='products/test_opt.png',
        )

    def test_first_visit_sets_zero_cookies_and_no_external_fonts(self):
        res = self.client.get('/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(dict(res.cookies), {})
        self.assertIn('Content-Security-Policy', res.headers)
        self.assertNotContains(res, 'fonts.googleapis.com')
        self.assertNotContains(res, 'consumer-redress.ec.europa.eu')
        self.assertContains(res, 'https://reclamatiisal.anpc.ro')
        self.assertContains(res, 'width="250" height="50"')
        self.assertContains(res, '<html lang="ro">')

    def test_legal_pages_and_withdrawal_download(self):
        for url in [
            '/termeni-si-conditii/',
            '/politica-de-confidentialitate/',
            '/politica-de-cookies/',
            '/accesibilitate/',
            '/faq/',
        ]:
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, f"Failed for {url}")

        dl = self.client.get('/formular-retur/model-retragere.txt')
        self.assertEqual(dl.status_code, 200)
        self.assertIn('MODEL DE FORMULAR DE RETRAGERE', dl.content.decode('utf-8'))

    def test_cookie_consent_logging(self):
        import json
        from store.models import CookieConsentLog
        res = self.client.post(
            '/cookies/consent/',
            data=json.dumps({
                'consent_id': 'test-uuid-1234',
                'banner_version': 'v1.0',
                'preferences': True,
                'statistics': False,
                'marketing': False,
            }),
            content_type='application/json',
        )
        self.assertEqual(res.status_code, 200)
        log = CookieConsentLog.objects.get(consent_id='test-uuid-1234')
        self.assertTrue(log.necessary)
        self.assertTrue(log.preferences)
        self.assertFalse(log.statistics)
        self.assertFalse(log.marketing)

    def test_contact_form_submits_and_emails(self):
        from django.core import mail
        from store.models import ContactMessage
        res = self.client.post('/contact/', {
            'name': 'Ana Pop',
            'email': 'ana@example.com',
            'message': 'Întrebare privind o comandă.',
        })
        self.assertRedirects(res, '/contact/')
        self.assertEqual(ContactMessage.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_checkout_requires_post_for_delete_and_shows_payment_obligation(self):
        self.client.post('/cart/add/', {'action': 'post', 'product_id': self.sun_product.id, 'product_qty': 1})
        res = self.client.get('/cart/checkout/')
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Comandă cu obligație de plată')

        get_del = self.client.get(f'/cart/delete/{self.sun_product.id}/')
        self.assertEqual(get_del.status_code, 405)

        post_del = self.client.post(f'/cart/delete/{self.sun_product.id}/')
        self.assertRedirects(post_del, '/cart/')

    def test_sunglasses_compliance_info_and_omnibus_price(self):
        from decimal import Decimal
        self.sun_product.price = Decimal('700.00')
        self.sun_product.save()
        self.sun_product.refresh_from_db()
        self.assertEqual(self.sun_product.lowest_price_30d, Decimal('900.00'))
        self.assertTrue(self.sun_product.has_active_discount)

        res = self.client.get(f'/product/{self.sun_product.slug}/')
        self.assertContains(res, 'Categoria 4')
        self.assertContains(res, 'nu se utilizează la condus')
        self.assertContains(res, 'Luxottica Group S.p.A., Milano')
        self.assertContains(res, 'cel mai mic preț din ultimele 30 de zile: 900,00 RON')

    @override_settings(PRESCRIPTION_ENABLED=True)
    def test_prescription_requires_art9_consent_and_encrypts_at_rest(self):
        from store.models import OrderItem
        from store.crypto import decrypt_rx_value

        # Missing consent -> 400
        bad = self.client.post('/cart/add/', {
            'action': 'post',
            'product_id': self.opt_product.id,
            'product_qty': 1,
            'od_sph': '-1.25',
            'pd': '62',
        })
        self.assertEqual(bad.status_code, 400)

        # With explicit consent -> 200
        ok = self.client.post('/cart/add/', {
            'action': 'post',
            'product_id': self.opt_product.id,
            'product_qty': 1,
            'od_sph': '-1.25',
            'pd': '62',
            'rx_consent': 'true',
        })
        self.assertEqual(ok.status_code, 200)

        item = OrderItem(product=self.opt_product, order_id=1, quantity=1, price=500)
        item.set_rx_data({'od_sph': '-1.25', 'pd': '62'})
        self.assertTrue(item.od_sph.startswith('rx1$'))
        self.assertEqual(decrypt_rx_value(item.od_sph), '-1.25')
        self.assertEqual(item.get_rx_dict()['pd'], '62')

    def test_gdpr_profile_export_and_delete_preserves_orders(self):
        from django.contrib.auth.models import User
        from store.models import Order

        user = User.objects.create_user(username='gdpruser', email='gdpr@example.com', password='StrongPass123!', first_name='Mihai', last_name='Ionescu')
        order = Order.objects.create(user=user, full_name='Mihai Ionescu', email='gdpr@example.com', shipping_address='Str. Test 1', amount_paid=500, paid=True)

        self.client.force_login(user)
        export_res = self.client.get('/profile/export/')
        self.assertEqual(export_res.status_code, 200)
        self.assertIn('Mihai', export_res.content.decode('utf-8'))

        # Logout via GET must fail (405)
        self.assertEqual(self.client.get('/logout/').status_code, 405)

        del_res = self.client.post('/profile/delete/', {'confirm_password': 'StrongPass123!'})
        self.assertRedirects(del_res, '/')
        self.assertFalse(User.objects.filter(id=user.id).exists())
        order.refresh_from_db()
        self.assertIsNone(order.user)

    def test_cleanup_retention_command(self):
        from datetime import timedelta
        from django.core.management import call_command
        from django.utils import timezone
        from store.models import ContactMessage, Order, OrderItem

        old_msg = ContactMessage.objects.create(name='Old', email='old@example.com', message='hi')
        ContactMessage.objects.filter(pk=old_msg.pk).update(created_at=timezone.now() - timedelta(days=400))

        old_order = Order.objects.create(
            full_name='Rx Client', email='rx@example.com', shipping_address='Str 1',
            amount_paid=500, paid=True, rx_consent_given=True, rx_anonymized=False,
        )
        Order.objects.filter(pk=old_order.pk).update(date_ordered=timezone.now() - timedelta(days=800))
        rx_item = OrderItem(order=old_order, product=self.opt_product, quantity=1, price=500)
        rx_item.set_rx_data({'od_sph': '-2.00', 'pd': '63'})
        rx_item.save()

        call_command('cleanup_retention')
        self.assertEqual(ContactMessage.objects.count(), 0)
        old_order.refresh_from_db()
        self.assertTrue(old_order.rx_anonymized)
        rx_item.refresh_from_db()
        self.assertIsNone(rx_item.pd)

    @override_settings(BT_IPAY_USER='bt_test', BT_IPAY_PASSWORD='bt_secret', BT_IPAY_CALLBACK_TOKEN='cb_secret_token')
    def test_bt_ipay_callback_verification_and_idempotency(self):
        from unittest.mock import patch
        from django.core import mail
        from store.models import Order, OrderItem

        order = Order.objects.create(
            full_name='BT Callback Client',
            email='btclient@example.com',
            shipping_address='Str. Test 9',
            amount_paid=900.00,
            gateway_order_id='bt-cb-999',
            paid=False,
        )
        OrderItem.objects.create(order=order, product=self.sun_product, quantity=1, price=900.00)

        # Invalid callback token -> 403
        bad = self.client.post('/cart/bt-ipay/callback/', {'orderId': 'bt-cb-999', 'token': 'wrong'})
        self.assertEqual(bad.status_code, 403)

        # Valid callback token + verified server-to-server status -> 200, order paid, stock decremented, customer emailed
        with patch('cart.bt_ipay.get_order_status', return_value={'paid': True, 'order_status': 2}):
            ok = self.client.post('/cart/bt-ipay/callback/', {'orderId': 'bt-cb-999', 'token': 'cb_secret_token'})
            self.assertEqual(ok.status_code, 200)
            # Duplicate callback call is idempotent
            ok2 = self.client.post('/cart/bt-ipay/callback/', {'orderId': 'bt-cb-999', 'token': 'cb_secret_token'})
            self.assertEqual(ok2.status_code, 200)

        order.refresh_from_db()
        self.sun_product.refresh_from_db()
        self.assertTrue(order.paid)
        self.assertEqual(self.sun_product.stock, 0)
        customer_emails = [m for m in mail.outbox if 'btclient@example.com' in m.to]
        self.assertEqual(len(customer_emails), 1)

    def test_login_brute_force_rate_limit(self):
        from django.contrib.auth.models import User
        from django.core.cache import cache

        cache.clear()
        User.objects.create_user(username='rluser', email='rl@example.com', password='CorrectPassword123!')

        for _ in range(5):
            self.client.post('/login/', {'username': 'rluser', 'password': 'WrongPassword!'})

        # 6th attempt even with correct password must be blocked for 15 minutes
        res = self.client.post('/login/', {'username': 'rluser', 'password': 'CorrectPassword123!'}, follow=True)
        self.assertFalse(res.wsgi_request.user.is_authenticated)
        self.assertContains(res, 'temporar blocat')
        cache.clear()

    def test_profile_edit_and_admin_image_validation(self):
        from django.contrib.auth.models import User
        from django.core.files.uploadedfile import SimpleUploadedFile
        from store.admin import ProductAdminForm

        user = User.objects.create_user(username='edituser', email='edit@example.com', password='PassWord123!', first_name='Ion', last_name='Pop')
        self.client.force_login(user)
        res = self.client.post('/profile/edit/', {
            'first_name': 'Ioan',
            'last_name': 'Popescu',
            'email': 'ioan.popescu@example.com',
        })
        self.assertRedirects(res, '/profile/')
        user.refresh_from_db()
        self.assertEqual(user.first_name, 'Ioan')
        self.assertEqual(user.email, 'ioan.popescu@example.com')

        fake_img = SimpleUploadedFile('not_an_image.jpg', b'not-valid-image-bytes', content_type='image/jpeg')
        form = ProductAdminForm(
            data={
                'brand': 'Test', 'color': 'Negru', 'size': 'M', 'price': '100.00',
                'stock': 1, 'category': 'SUN', 'sex': 'Unisex', 'ce_marked': True,
            },
            files={'image': fake_img},
        )
        self.assertFalse(form.is_valid())
        self.assertIn('image', form.errors)

    def test_admin_rx_access_audit_log_and_2fa_gate(self):
        from django.contrib.auth.models import User
        from store.models import Admin2FAProfile, DataAccessLog, Order, OrderItem
        from store.totp import generate_totp_secret, get_totp_token

        staff = User.objects.create_superuser(username='admin2fa', email='admin@example.com', password='AdminPass123!')
        secret = generate_totp_secret()
        profile = Admin2FAProfile(user=staff, enabled=True)
        profile.set_secret(secret)
        profile.save()

        order = Order.objects.create(
            full_name='Rx Order', email='rxorder@example.com', shipping_address='Str 2',
            amount_paid=500, rx_consent_given=True,
        )
        rx_item = OrderItem(order=order, product=self.opt_product, quantity=1, price=500)
        rx_item.set_rx_data({'od_sph': '-1.50', 'pd': '64'})
        rx_item.save()

        self.client.force_login(staff)
        # Before TOTP verification, /admin/ redirects to /admin-2fa/verify/
        blocked = self.client.get('/admin/')
        self.assertRedirects(blocked, '/admin-2fa/verify/')

        # Valid TOTP unlocks /admin/
        token = get_totp_token(secret)
        verify = self.client.post('/admin-2fa/verify/', {'code': token})
        self.assertRedirects(verify, '/admin/')

        # Viewing Rx order in Admin records DataAccessLog
        detail = self.client.get(f'/admin/store/order/{order.id}/change/')
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(DataAccessLog.objects.filter(action='ADMIN_VIEW_RX_ORDER', target_id=str(order.id)).exists())

    def test_excel_export_reimport_compliance_fields(self):
        import io
        import openpyxl
        from store.excel_import import export_products_to_xlsx, import_products_from_excel

        xlsx_bytes = export_products_to_xlsx(Product.objects.filter(id=self.sun_product.id))
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        ws = wb.active
        headers = [c.value for c in ws[1]]
        self.assertIn('filter_category', headers)
        self.assertIn('manufacturer_info', headers)
        self.assertIn('ce_marked', headers)

        ws.cell(row=2, column=headers.index('filter_category') + 1, value='3')
        ws.cell(row=2, column=headers.index('manufacturer_info') + 1, value='EssilorLuxottica EU')

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        res = import_products_from_excel(buf)
        self.assertEqual(res['updated'], 1)
        self.sun_product.refresh_from_db()
        self.assertEqual(self.sun_product.filter_category, '3')
        self.assertEqual(self.sun_product.manufacturer_info, 'EssilorLuxottica EU')


class HiddenProductsWithoutImagesTestCase(TestCase):

    def setUp(self):
        self.visible = Product.objects.create(
            brand='Vogue',
            model_code='0VO5676',
            color='Auriu',
            size='M',
            price=450.00,
            category='OPT',
            image='products/vogue_gold.png',
        )
        self.hidden = Product.objects.create(
            brand='Vogue',
            model_code='0VO5676',
            color='Negru',
            size='M',
            price=450.00,
            category='OPT',
        )
        self.gallery_only = Product.objects.create(
            brand='Vogue',
            model_code='0VO5677',
            color='Roz',
            size='M',
            price=460.00,
            category='OPT',
        )
        ProductImage.objects.create(product=self.gallery_only, image='products/gallery/vogue_roz.png')

    def test_products_without_images_are_hidden_from_storefront(self):
        shop_res = self.client.get('/shop/')
        self.assertEqual(shop_res.status_code, 200)
        shop_ids = [p.id for p in shop_res.context['products']]
        self.assertIn(self.visible.id, shop_ids)
        self.assertIn(self.gallery_only.id, shop_ids)
        self.assertNotIn(self.hidden.id, shop_ids)

        cat_res = self.client.get('/category/OPT/')
        cat_ids = [p.id for p in cat_res.context['products']]
        self.assertNotIn(self.hidden.id, cat_ids)

        brand_res = self.client.get('/brand/Vogue/')
        brand_ids = [p.id for p in brand_res.context['products']]
        self.assertNotIn(self.hidden.id, brand_ids)

        # Direct PDP & cart add are blocked for visitors
        pdp_res = self.client.get(f'/product/{self.hidden.slug}/')
        self.assertEqual(pdp_res.status_code, 404)

        add_res = self.client.post('/cart/add/', {'action': 'post', 'product_id': self.hidden.id, 'product_qty': 1})
        self.assertEqual(add_res.status_code, 400)

        # Variants on visible sibling exclude the hidden variant
        self.assertEqual(list(self.visible.get_all_variants()), [self.visible])

    def test_list_products_without_images_command(self):
        import io
        from django.core.management import call_command

        out = io.StringIO()
        call_command('list_products_without_images', stdout=out)
        output = out.getvalue()
        self.assertIn('Products without images (hidden from storefront): 1', output)
        self.assertIn(self.hidden.slug, output)
        self.assertNotIn(self.visible.slug, output)
        self.assertNotIn(self.gallery_only.slug, output)


class HealthzAndNavCacheTestCase(TestCase):

    def test_healthz_returns_ok_with_zero_queries(self):
        with self.assertNumQueries(0):
            res = self.client.get('/healthz/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, b'ok')
        self.assertEqual(res.get('Cache-Control'), 'no-store')
        self.assertNotIn('sessionid', res.cookies)

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_healthz_exempt_from_ssl_redirect(self):
        res = self.client.get('/healthz/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.content, b'ok')

    def test_nav_brands_is_cached_and_invalidates_on_product_save(self):
        from django.core.cache import cache
        from django.test import RequestFactory
        from store.context_processors import nav_brands

        cache.clear()
        Product.objects.create(
            brand='Ray-Ban',
            model_code='RB3025',
            color='Auriu',
            size='M',
            price=650.00,
            category='SUN',
            image='products/rb3025.png',
        )
        req = RequestFactory().get('/')

        with self.assertNumQueries(1):
            first = nav_brands(req)
        self.assertEqual(first['nav_sun_brands'], ['Ray-Ban'])

        with self.assertNumQueries(0):
            second = nav_brands(req)
        self.assertEqual(second['nav_sun_brands'], ['Ray-Ban'])

        # Saving a new product invalidates the cached brand list
        Product.objects.create(
            brand='Oakley',
            model_code='OO9102',
            color='Negru',
            size='M',
            price=700.00,
            category='SUN',
            image='products/oo9102.png',
        )
        third = nav_brands(req)
        self.assertEqual(third['nav_sun_brands'], ['Oakley', 'Ray-Ban'])


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    BT_IPAY_USER='bt_user',
    BT_IPAY_PASSWORD='bt_pass',
)
class ExtendedGdprAndLegalTestCase(TestCase):

    def setUp(self):
        self.product = Product.objects.create(
            brand='Ray-Ban',
            model_code='0RB3025',
            color='Auriu',
            size='M',
            price=750.00,
            category='SUN',
            image='products/test_gdpr_rb3025.png',
        )

    def test_checkout_requires_terms_phone_and_b2b_fields(self):
        from unittest.mock import patch
        from store.models import Order

        self.client.post('/cart/add/', {'action': 'post', 'product_id': self.product.id, 'product_qty': 1})

        # Missing terms_accepted -> redirects back to checkout without creating order
        res_no_terms = self.client.post('/cart/process_order/', {
            'full_name': 'Maria Ionescu',
            'email': 'maria@example.com',
            'phone': '0740123456',
            'shipping_address': 'Str. Florilor 10, Cluj',
            'customer_type': 'PF',
        })
        self.assertRedirects(res_no_terms, '/cart/checkout/')
        self.assertEqual(Order.objects.count(), 0)

        # PJ without company_name/CUI -> rejected
        res_bad_pj = self.client.post('/cart/process_order/', {
            'full_name': 'Maria Ionescu',
            'email': 'maria@example.com',
            'phone': '0740123456',
            'shipping_address': 'Str. Florilor 10, Cluj',
            'customer_type': 'PJ',
            'terms_accepted': 'on',
        })
        self.assertRedirects(res_bad_pj, '/cart/checkout/')
        self.assertEqual(Order.objects.count(), 0)

        # Valid PJ order -> creates order with terms_accepted & B2B fields and redirects to gateway
        with patch('cart.bt_ipay.register_order', return_value=('gw-b2b-1', 'https://ecclients.btrl.ro/pay/gw-b2b-1')):
            res_ok = self.client.post('/cart/process_order/', {
                'full_name': 'Maria Ionescu',
                'email': 'maria@example.com',
                'phone': '0740123456',
                'shipping_address': 'Str. Florilor 10, Cluj',
                'customer_type': 'PJ',
                'company_name': 'Optica Test SRL',
                'company_cui': 'RO12345678',
                'company_reg_com': 'J12/100/2020',
                'billing_address': 'Str. Sediului 1, Cluj',
                'terms_accepted': 'on',
            })
        self.assertEqual(res_ok.status_code, 302)
        self.assertEqual(res_ok.url, 'https://ecclients.btrl.ro/pay/gw-b2b-1')
        order = Order.objects.get(gateway_order_id='gw-b2b-1')
        self.assertTrue(order.terms_accepted)
        self.assertIsNotNone(order.terms_accepted_at)
        self.assertEqual(order.customer_type, 'PJ')
        self.assertEqual(order.company_cui, 'RO12345678')
        self.assertEqual(order.phone, '0740123456')

        # Confirming payment redirects to order confirmation page with order details
        with patch('cart.bt_ipay.get_order_status', return_value={'paid': True, 'order_status': 2}):
            confirm = self.client.get('/cart/payment_success/?orderId=gw-b2b-1', follow=True)
        self.assertEqual(confirm.status_code, 200)
        self.assertContains(confirm, f'Comanda <strong>#{order.id}</strong>')
        self.assertContains(confirm, 'Optica Test SRL')

    def test_omnibus_verified_purchase_reviews_and_delete(self):
        from django.contrib.auth.models import User
        from store.models import Order, OrderItem, Review

        buyer = User.objects.create_user(username='buyer', email='buyer@example.com', password='PassWord123!', first_name='Vlad')
        other = User.objects.create_user(username='other', email='other@example.com', password='PassWord123!', first_name='Radu')

        paid_order = Order.objects.create(
            user=buyer, full_name='Vlad Test', email='buyer@example.com',
            shipping_address='Str 1', amount_paid=750, paid=True,
        )
        OrderItem.objects.create(order=paid_order, product=self.product, user=buyer, quantity=1, price=750)

        # Buyer leaves review -> verified_purchase=True
        self.client.force_login(buyer)
        self.client.post(f'/product/{self.product.slug}/', {'rating': 5, 'comment': 'Super calitate!'})
        buyer_rev = Review.objects.get(user=buyer)
        self.assertTrue(buyer_rev.verified_purchase)

        # Other user leaves review without purchase -> verified_purchase=False
        self.client.force_login(other)
        self.client.post(f'/product/{self.product.slug}/', {'rating': 4, 'comment': 'Arată bine.'})
        other_rev = Review.objects.get(user=other)
        self.assertFalse(other_rev.verified_purchase)

        pdp = self.client.get(f'/product/{self.product.slug}/')
        self.assertContains(pdp, 'Achiziție verificată', count=2)  # 1 transparency notice + 1 badge on buyer review

        # Other user cannot delete buyer's review (404)
        self.assertEqual(self.client.post(f'/review/delete/{buyer_rev.id}/').status_code, 404)
        # Other user can delete their own review
        del_own = self.client.post(f'/review/delete/{other_rev.id}/')
        self.assertRedirects(del_own, f'/product/{self.product.slug}/')
        self.assertFalse(Review.objects.filter(pk=other_rev.pk).exists())

    def test_extended_retention_and_return_anonymization(self):
        from datetime import timedelta
        from django.contrib.auth.models import User
        from django.core.management import call_command
        from django.utils import timezone
        from store.models import DataAccessLog, Order, ReturnRequest

        abandoned = Order.objects.create(
            full_name='Abandoned', email='ab@example.com', phone='0700000001',
            shipping_address='Str A', amount_paid=100, paid=False,
        )
        Order.objects.filter(pk=abandoned.pk).update(date_ordered=timezone.now() - timedelta(days=45))

        old_paid = Order.objects.create(
            full_name='Old Paid', email='oldpaid@example.com', phone='0700000002',
            shipping_address='Str Veche 99', amount_paid=500, paid=True,
        )
        Order.objects.filter(pk=old_paid.pk).update(date_ordered=timezone.now() - timedelta(days=365 * 4))

        old_ret = ReturnRequest.objects.create(
            order_number='#10', full_name='Ret Client', email='ret@example.com',
            phone='0700000003', products='Ochelari', iban='RO49AAAA1B31007593840000',
        )
        ReturnRequest.objects.filter(pk=old_ret.pk).update(created_at=timezone.now() - timedelta(days=365 * 6))

        old_log = DataAccessLog.objects.create(action='GDPR_EXPORT', target_model='User', target_id='1')
        DataAccessLog.objects.filter(pk=old_log.pk).update(created_at=timezone.now() - timedelta(days=365 * 4))

        call_command('cleanup_retention')

        self.assertFalse(Order.objects.filter(pk=abandoned.pk).exists())
        old_paid.refresh_from_db()
        self.assertTrue(old_paid.delivery_anonymized)
        self.assertEqual(old_paid.phone, '')
        self.assertIn('ANONIMIZAT', old_paid.shipping_address)

        old_ret.refresh_from_db()
        self.assertTrue(old_ret.gdpr_anonymized)
        self.assertEqual(old_ret.iban, '')
        self.assertEqual(old_ret.phone, '')

        self.assertFalse(DataAccessLog.objects.filter(pk=old_log.pk).exists())

        # Account deletion anonymizes pending return requests
        u = User.objects.create_user(username='retdel', email='retdel@example.com', password='StrongPassword123!')
        pending_ret = ReturnRequest.objects.create(
            user=u, order_number='#50', full_name='Ion Ret', email='retdel@example.com',
            phone='0711111111', products='1x Ray-Ban', iban='RO49AAAA1B31007593840000', status='pending',
        )
        self.client.force_login(u)
        self.client.post('/profile/delete/', {'confirm_password': 'StrongPassword123!'})
        pending_ret.refresh_from_db()
        self.assertIsNone(pending_ret.user)
        self.assertTrue(pending_ret.gdpr_anonymized)
        self.assertEqual(pending_ret.iban, '')

    def test_return_honeypot_and_cookie_rate_limit(self):
        import json
        from django.core.cache import cache
        from store.models import ReturnRequest

        cache.clear()
        # Honeypot filled -> rejected
        res_bot = self.client.post('/formular-retur/', {
            'website': 'http://spam.invalid',
            'order_number': '#999',
            'full_name': 'Bot',
            'email': 'bot@example.com',
            'phone': '0712345678',
            'products': 'Test',
            'return_reason': 'nepotrivire',
            'refund_method': 'card',
            'accept_conditions': 'on',
        })
        self.assertEqual(res_bot.status_code, 200)
        self.assertEqual(ReturnRequest.objects.count(), 0)

        # Cookie consent rate limit (30 allowed, 31st -> 429)
        payload = json.dumps({'consent_id': 'rl-test', 'banner_version': 'v1.0'})
        for _ in range(30):
            r = self.client.post('/cookies/consent/', data=payload, content_type='application/json')
            self.assertEqual(r.status_code, 200)
        blocked = self.client.post('/cookies/consent/', data=payload, content_type='application/json')
        self.assertEqual(blocked.status_code, 429)
        cache.clear()


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    BT_IPAY_USER='bt_test',
    BT_IPAY_PASSWORD='bt_secret',
    BT_IPAY_API_URL='https://ecclients-sandbox.btrl.ro/payment/rest',
    BT_IPAY_TWO_PHASE=True,
)
class BTIPayTwoPhaseLifecycleTestCase(TestCase):

    def setUp(self):
        self.product = Product.objects.create(
            brand='Vogue',
            model_code='0VO5239',
            color='Negru',
            size='M',
            price=45.00,
            stock=2,
            category='SUN',
            image='products/test_bt_vogue.png',
        )

    def test_register_preauth_and_2phase_lifecycle_actions(self):
        from unittest.mock import MagicMock, patch
        from django.contrib.auth.models import User
        from store.models import DataAccessLog, Order, OrderItem
        from cart import bt_ipay

        order = Order.objects.create(
            full_name='Client Test BT',
            email='bt2phase@example.com',
            phone='0740111222',
            shipping_address='Str. Test 1',
            amount_paid=45.00,
            terms_accepted=True,
        )
        OrderItem.objects.create(order=order, product=self.product, quantity=1, price=45.00)

        # 1. register_order uses registerPreAuth.do in 2-phase mode
        mock_resp = MagicMock()
        mock_resp.json.return_value = {
            'orderId': 'md-test-uuid-999',
            'formUrl': 'https://ecclients-sandbox.btrl.ro/payment/merchants/test/payment_ro.html?mdOrder=md-test-uuid-999',
            'errorCode': '0',
        }
        with patch('cart.bt_ipay.requests.post', return_value=mock_resp) as post_mock:
            md_order, form_url = bt_ipay.register_order(
                order,
                return_url='https://imagistershop.ro/cart/payment_success/',
                fail_url='https://imagistershop.ro/cart/payment_failed/',
            )
        self.assertEqual(md_order, 'md-test-uuid-999')
        self.assertIn('ecclients-sandbox.btrl.ro', form_url)
        called_url, called_kwargs = post_mock.call_args[0][0], post_mock.call_args[1]
        self.assertTrue(called_url.endswith('/registerPreAuth.do'))
        self.assertEqual(called_kwargs['data']['orderNumber'], f'IMG-{order.id}')
        self.assertEqual(called_kwargs['data']['amount'], '4500')

        order.gateway_order_id = md_order
        order.save(update_fields=['gateway_order_id'])

        # 2. payment_success with orderStatus=1 (pre-authorized) marks paid=True and status=AUTHORIZED
        with patch('cart.bt_ipay.get_order_status', return_value={'paid': True, 'order_status': 1, 'status_label': 'AUTHORIZED'}):
            res = self.client.get(f'/cart/payment_success/?orderId={md_order}')
        self.assertEqual(res.status_code, 302)
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertTrue(order.paid)
        self.assertEqual(order.payment_status, 'AUTHORIZED')
        self.assertEqual(self.product.stock, 1)

        # Login as superuser (no 2FA configured + ADMIN_2FA_REQUIRED=False) to run Admin lifecycle actions
        admin_user = User.objects.create_superuser(username='btadmin', email='btadmin@example.com', password='AdminPassword123!')
        self.client.force_login(admin_user)

        # 3. Admin Deposit (deposit.do)
        ok_json = MagicMock()
        ok_json.json.return_value = {'errorCode': '0'}
        with patch('cart.bt_ipay.requests.post', return_value=ok_json) as dep_mock:
            dep_res = self.client.post(f'/admin/store/order/{order.id}/bt-deposit/', {'amount': '45.00'})
        self.assertEqual(dep_res.status_code, 302)
        self.assertTrue(dep_mock.call_args[0][0].endswith('/deposit.do'))
        self.assertEqual(dep_mock.call_args[1]['data']['amount'], '4500')
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'DEPOSITED')
        self.assertTrue(DataAccessLog.objects.filter(action='BT_IPAY_DEPOSIT', target_id=str(order.id)).exists())

        # 4. Admin Refund (refund.do)
        with patch('cart.bt_ipay.requests.post', return_value=ok_json) as ref_mock:
            ref_res = self.client.post(f'/admin/store/order/{order.id}/bt-refund/', {'amount': '20.00'})
        self.assertEqual(ref_res.status_code, 302)
        self.assertTrue(ref_mock.call_args[0][0].endswith('/refund.do'))
        self.assertEqual(ref_mock.call_args[1]['data']['amount'], '2000')
        order.refresh_from_db()
        self.assertEqual(order.payment_status, 'PARTIALLY_REFUNDED')
        self.assertTrue(DataAccessLog.objects.filter(action='BT_IPAY_REFUND', target_id=str(order.id)).exists())

        # 5. Admin Reverse (reverse.do) restores stock when unshipped
        with patch('cart.bt_ipay.requests.post', return_value=ok_json) as rev_mock:
            rev_res = self.client.post(f'/admin/store/order/{order.id}/bt-reverse/')
        self.assertEqual(rev_res.status_code, 302)
        self.assertTrue(rev_mock.call_args[0][0].endswith('/reverse.do'))
        order.refresh_from_db()
        self.product.refresh_from_db()
        self.assertEqual(order.payment_status, 'REVERSED')
        self.assertFalse(order.paid)
        self.assertEqual(self.product.stock, 2)
        self.assertTrue(DataAccessLog.objects.filter(action='BT_IPAY_REVERSE', target_id=str(order.id)).exists())
