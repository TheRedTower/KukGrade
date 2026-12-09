"""The hourly housekeeping `kukgrade.serve` runs: abandoned imports, and
students inactive long enough to become Left. Each runs even if the other
fails, and any failure fails the command."""

from __future__ import annotations

from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from students.services import leave_long_inactive_students


class Command(BaseCommand):
    help = "Expire abandoned imports and set long-inactive students Left."

    def handle(self, *args: Any, **options: Any) -> None:
        failed: list[str] = []
        try:
            call_command("expire_stale_import_batches", stdout=self.stdout)
        except Exception as error:  # noqa: BLE001 - reported, the next still runs
            failed.append(f"Imports: {error}")
        try:
            left = leave_long_inactive_students()
            self.stdout.write(f"{left} long-inactive student(s) set Left.")
        except Exception as error:  # noqa: BLE001 - reported below
            failed.append(f"Students: {error}")
        if failed:
            raise CommandError(" ".join(failed))
