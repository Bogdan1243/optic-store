from datetime import timedelta
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone
from store.models import (
    ContactMessage,
    CookieConsentLog,
    DataAccessLog,
    Order,
    OrderItem,
    ReturnRequest,
)


class Command(BaseCommand):
    help = (
        "Enforces GDPR data retention limits: clears expired sessions, old contact messages, "
        "consent logs, abandoned unpaid orders, audit logs, and anonymizes expired Rx, delivery, and return data."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Print counts without modifying the database.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        now = timezone.now()

        contact_cutoff = now - timedelta(days=365)
        consent_cutoff = now - timedelta(days=365 * 3)
        rx_cutoff = now - timedelta(days=365 * 2)
        unpaid_cutoff = now - timedelta(days=30)
        delivery_cutoff = now - timedelta(days=365 * 3)
        return_cutoff = now - timedelta(days=365 * 5)
        audit_cutoff = now - timedelta(days=365 * 3)

        old_contacts = ContactMessage.objects.filter(created_at__lt=contact_cutoff)
        old_consents = CookieConsentLog.objects.filter(created_at__lt=consent_cutoff)
        abandoned_orders = Order.objects.filter(paid=False, date_ordered__lt=unpaid_cutoff)
        expired_rx_orders = Order.objects.filter(
            date_ordered__lt=rx_cutoff, rx_anonymized=False, rx_consent_given=True
        )
        expired_delivery_orders = Order.objects.filter(
            paid=True, date_ordered__lt=delivery_cutoff, delivery_anonymized=False
        )
        expired_returns = ReturnRequest.objects.filter(
            created_at__lt=return_cutoff, gdpr_anonymized=False
        )
        old_audit_logs = DataAccessLog.objects.filter(created_at__lt=audit_cutoff)

        self.stdout.write(
            f"Retention check (dry_run={dry_run}): "
            f"contacts={old_contacts.count()}, consents={old_consents.count()}, "
            f"abandoned_orders={abandoned_orders.count()}, rx_orders={expired_rx_orders.count()}, "
            f"delivery_orders={expired_delivery_orders.count()}, returns={expired_returns.count()}, "
            f"audit_logs={old_audit_logs.count()}"
        )

        if dry_run:
            return

        call_command('clearsessions')
        old_contacts.delete()
        old_consents.delete()
        abandoned_orders.delete()
        old_audit_logs.delete()

        for order in expired_rx_orders:
            OrderItem.objects.filter(order=order).update(
                od_sph=None, od_cyl=None, od_axis=None,
                os_sph=None, os_cyl=None, os_axis=None, pd=None,
            )
            order.rx_anonymized = True
            order.save(update_fields=['rx_anonymized'])
            DataAccessLog.objects.create(
                actor=None,
                action='RETENTION_RX_ANONYMIZED',
                target_model='Order',
                target_id=str(order.id),
            )

        for order in expired_delivery_orders:
            order.shipping_address = '[ANONIMIZAT DUPĂ 3 ANI — GDPR]'
            order.phone = ''
            order.delivery_anonymized = True
            order.save(update_fields=['shipping_address', 'phone', 'delivery_anonymized'])
            DataAccessLog.objects.create(
                actor=None,
                action='RETENTION_DELIVERY_ANONYMIZED',
                target_model='Order',
                target_id=str(order.id),
            )

        for ret in expired_returns:
            ret.full_name = '[ANONIMIZAT GDPR]'
            ret.email = 'anonimizat@gdpr.invalid'
            ret.phone = ''
            ret.iban = ''
            ret.account_holder = ''
            ret.observations = ''
            ret.gdpr_anonymized = True
            ret.save(update_fields=[
                'full_name', 'email', 'phone', 'iban',
                'account_holder', 'observations', 'gdpr_anonymized',
            ])
            DataAccessLog.objects.create(
                actor=None,
                action='RETENTION_RETURN_ANONYMIZED',
                target_model='ReturnRequest',
                target_id=str(ret.id),
            )

        self.stdout.write(self.style.SUCCESS("Retention cleanup completed."))
