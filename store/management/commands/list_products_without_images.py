from django.core.management.base import BaseCommand
from store.excel_import import export_products_to_xlsx
from store.models import Product


class Command(BaseCommand):
    help = "Lists all products that currently have no main image and no gallery images (hidden from storefront)."

    def add_arguments(self, parser):
        parser.add_argument(
            '--xlsx',
            type=str,
            default='',
            help='Optional output path to save an Excel (.xlsx) list of products without images.',
        )

    def handle(self, *args, **options):
        missing = Product.objects.without_images().order_by('brand', 'model_code', 'color', 'id')
        total = missing.count()
        self.stdout.write(f"Products without images (hidden from storefront): {total}")
        for p in missing:
            self.stdout.write(
                f"  ID={p.id} | {p.brand} | {p.model_code or '-'} | {p.color} | "
                f"{p.category} | stock={p.stock} | slug={p.slug}"
            )

        xlsx_path = (options.get('xlsx') or '').strip()
        if xlsx_path:
            data = export_products_to_xlsx(missing)
            with open(xlsx_path, 'wb') as f:
                f.write(data)
            self.stdout.write(self.style.SUCCESS(f"Saved Excel report to {xlsx_path}"))
