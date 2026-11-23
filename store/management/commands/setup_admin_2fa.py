from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from store.models import Admin2FAProfile
from store.totp import generate_totp_secret, get_provisioning_uri


class Command(BaseCommand):
    help = "Generates or displays a TOTP 2FA secret and otpauth:// URI for a Django Admin staff user."

    def add_arguments(self, parser):
        parser.add_argument('username', type=str, help='Staff/superuser username')
        parser.add_argument('--enable', action='store_true', help='Mark 2FA enabled immediately after generating.')

    def handle(self, *args, **options):
        username = options['username']
        try:
            user = User.objects.get(username=username, is_staff=True)
        except User.DoesNotExist:
            raise CommandError(f"Staff user '{username}' not found.")

        profile, created = Admin2FAProfile.objects.get_or_create(
            user=user,
            defaults={'encrypted_secret': ''},
        )
        if created or not profile.encrypted_secret:
            secret = generate_totp_secret()
            profile.set_secret(secret)
        else:
            secret = profile.get_secret()

        if options['enable']:
            profile.enabled = True
        profile.save()

        uri = get_provisioning_uri(secret, user.username)
        self.stdout.write(f"User: {user.username} | Enabled: {profile.enabled}")
        self.stdout.write(f"Secret: {secret}")
        self.stdout.write(f"URI: {uri}")
