from django.core.management.base import BaseCommand

from computations.tasks import square


class Command(BaseCommand):
    help = "Enqueue the infrastructure test job that squares an integer."

    def add_arguments(self, parser):
        parser.add_argument("value", type=int, help="Integer to square")

    def handle(self, *args, **options):
        value = options["value"]
        job_id = square.defer(value=value)
        self.stdout.write(
            self.style.SUCCESS(
                f"Enqueued test_square job: id={job_id}, value={value}"
            )
        )
