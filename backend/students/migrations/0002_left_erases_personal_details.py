"""A student who has left has their personal details erased (owner, 2026-12-09).

Left is set only after five years inactive, and replaces deleting a student
with history, so `deleted_at` goes. Existing rows are brought into line before
the constraint: a deleted student, and one already Left, is Left with their
name, date of birth and extra details erased. No school holds real students
yet, so the rows this touches are made up.
"""

import django.utils.timezone
from django.db import migrations, models
from django.db.models import F, Q


def erase_left_students(apps, schema_editor):
    Student = apps.get_model("students", "Student")
    StudentExtraInfo = apps.get_model("students", "StudentExtraInfo")
    Student.objects.update(status_changed_at=F("updated_at"))
    gone = Student.objects.filter(Q(status="LEFT") | Q(deleted_at__isnull=False))
    StudentExtraInfo.objects.filter(student__in=gone).delete()
    gone.update(status="LEFT", first_name="", last_name="", date_of_birth=None)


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
        migrations.AlterField(
            model_name="student",
            name="date_of_birth",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="student",
            name="first_name",
            field=models.CharField(blank=True, max_length=150),
        ),
        migrations.AlterField(
            model_name="student",
            name="last_name",
            field=models.CharField(blank=True, max_length=150),
        ),
        migrations.RunPython(erase_left_students, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="student",
            name="deleted_at",
        ),
        migrations.AddConstraint(
            model_name="student",
            constraint=models.CheckConstraint(
                condition=Q(
                    Q(
                        ("status", "LEFT"),
                        ("date_of_birth__isnull", True),
                        ("first_name", ""),
                        ("last_name", ""),
                    ),
                    Q(
                        Q(("status", "LEFT"), _negated=True),
                        Q(("first_name", ""), _negated=True),
                        Q(("last_name", ""), _negated=True),
                        ("date_of_birth__isnull", False),
                    ),
                    _connector="OR",
                ),
                name="student_details_held_until_left",
            ),
        ),
    ]
