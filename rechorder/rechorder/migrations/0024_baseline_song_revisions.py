import re

from django.db import migrations


BASELINE = 1


def add_baselines(apps, schema_editor):
    """ Start each song's history with how it is now, so that the first edit doesn't lose anything """
    Song = apps.get_model('rechorder', 'Song')
    SongRevision = apps.get_model('rechorder', 'SongRevision')

    for song in Song.objects.filter(revisions=None).prefetch_related('tags'):
        SongRevision.objects.create(
            song=song,
            action=BASELINE,
            user_id=song.last_modified_by_id,
            created_at=song.last_modified_at or song.created_at,
            title=song.title,
            artist=song.artist,
            ccli_number=song.ccli_number,
            original_key=song.original_key,
            key_notes=song.key_notes,
            verse_order=song.verse_order,
            # The same as in Song.get_revision_content
            raw=re.sub(r'\r\n?', '\n', song.raw),
            tag_names=sorted(tag.name for tag in song.tags.all()),
        )


class Migration(migrations.Migration):

    dependencies = [
        ('rechorder', '0023_songrevision'),
    ]

    operations = [
        # Going backwards, 0023 deletes the whole table, so there's nothing to do here
        migrations.RunPython(add_baselines, migrations.RunPython.noop),
    ]
