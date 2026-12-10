"""Left is the archive (owner, 2026-12-09): set after five years inactive,
details kept, reinstated in one step.

It replaces deleting a student with history, so `deleted_at` goes: a student
deleted before is made Left, hidden from the list as they were. Every status
clock starts at the student's last change.
"""

import django.utils.timezone
from django.db import migrations, models
from django.db.models import F


def start_the_clock(apps, schema_editor):
    # Checked as the rows change, so no check waits to block the ALTER after.
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    Student = apps.get_model("students", "Student")
    Student.objects.update(status_changed_at=F("updated_at"))
    Student.objects.filter(deleted_at__isnull=False).update(status="LEFT")
    schema_editor.execute("SET CONSTRAINTS ALL DEFERRED")


class Migration(migrations.Migration):
    dependencies = [
        ("ranks", "0002_seed_ranks"),
        ("students", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="student",
            name="status_changed_at",
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.RunPython(start_the_clock, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="student",
            name="deleted_at",
        ),
    ]
