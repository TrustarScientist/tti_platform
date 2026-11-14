from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Write, read and delete a tiny test file in the configured media storage."

    def handle(self, *args, **options):
        self.stdout.write(f"Storage: {type(default_storage).__name__}")
        name = default_storage.save('healthcheck/ping.txt', ContentFile(b'ok'))
        try:
            with default_storage.open(name) as fh:
                self.stdout.write(f"Read back: {fh.read()!r}")
            self.stdout.write(f"Link looks like: {default_storage.url(name)[:60]}...")
        finally:
            default_storage.delete(name)
        self.stdout.write("OK")