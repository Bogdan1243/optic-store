from datetime import timedelta
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone
from store.models import ContactMessage, CookieConsentLog, DataAccessLog, Order, OrderItem


class Command(BaseCommand):
    help = "Enforces GDPR data retention limits: clears expired sessions, old contact messages, consent logs, and anonymizes expired Rx data."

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

        old_contacts = ContactMessage.objects.filter(created_at__lt=contact_cutoff)
        old_consents = CookieConsentLog.objects.filter(created_at__lt=consent_cutoff)
        expired_rx_orders = Order.objects.filter(date_ordered__lt=rx_cutoff, rx_anonymized=False, rx_consent_given=True)

        self.stdout.write(
            f"Retention check (dry_run={dry_run}): "
            f"contacts={old_contacts.count()}, consents={old_consents.count()}, rx_orders={expired_rx_orders.count()}"
        )

        if dry_run:
            return

        call_command('clearsessions')
        old_contacts.delete()
        old_consents.delete()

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

        self.stdout.write(self.style.SUCCESS("Retention cleanup completed."))
