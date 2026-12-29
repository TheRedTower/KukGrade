"""The two technique sets the 2014 Junior chart's black belt box lists first,
Maek Cha Ki 1-15 and Joo Muhk Maga Ki Bon Soo 1-15, as JKN requirements for
ages 9-12. The box builds on itself: the Age 8 & Under sets are required at
9-12 too, before the 9-12 sets (owner, 2026-12-19). Maek Chi Ki 1-15 already
reaches 9-12 from DBN. Sequences 80 and 90 put them before Joong Geup Sohn
Mohk Soo (100), as on the chart.

An install whose syllabus already maps one of them at JKN for 9-12 keeps its
own mapping: this only adds what is missing, and the reverse removes only
rows still as seeded.
"""

from __future__ import annotations

from typing import Any

from django.db import migrations

AGE_BAND = "AGE_9_TO_12"
NOTE = "Promotion requirements for Age 9-12."
# (item, sequence, start, end)
ITEMS = [
    ("MAEK_CHA_KI", 80, 1, 15),
    ("JOO_MUHK_MAGA_KI_BON_SOO", 90, 1, 15),
]


def seed(apps: Any, _schema_editor: Any) -> None:
    Rank = apps.get_model("ranks", "Rank")
    SyllabusItem = apps.get_model("syllabus", "SyllabusItem")
    SyllabusRequirement = apps.get_model("syllabus", "SyllabusRequirement")

    jkn = Rank.objects.filter(code="JKN").first()
    if jkn is None:
        return
    items = SyllabusItem.objects.in_bulk(
        [code for code, *_ in ITEMS], field_name="code"
    )
    for code, sequence, start, end in ITEMS:
        item = items.get(code)
        if item is None:
            continue
        SyllabusRequirement.objects.get_or_create(
            rank=jkn,
            age_band=AGE_BAND,
            item=item,
            defaults={
                "required": True,
                "sequence": sequence,
                "start_number": start,
                "end_number": end,
                "notes": NOTE,
                "active": True,
            },
        )


def unseed(apps: Any, _schema_editor: Any) -> None:
    SyllabusRequirement = apps.get_model("syllabus", "SyllabusRequirement")
    for code, sequence, start, end in ITEMS:
        SyllabusRequirement.objects.filter(
            rank__code="JKN",
            age_band=AGE_BAND,
            item__code=code,
            required=True,
            sequence=sequence,
            start_number=start,
            end_number=end,
            notes=NOTE,
            active=True,
        ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("syllabus", "0003_seed_jkn_optional_techniques"),
    ]

    operations = [
        migrations.RunPython(seed, unseed),
    ]
