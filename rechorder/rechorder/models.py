from django.db import models
from django.urls import reverse
from django.db.models import JSONField
from django.core.validators import MaxValueValidator, MinValueValidator
from django.utils import timezone
from django.contrib.auth.hashers import make_password, check_password

from datetime import timedelta
from difflib import SequenceMatcher
from xml.etree import ElementTree
from xml.dom import minidom

import re
import unicodedata
from .music_handler.chord import Chord
from .music_handler.interpret import KEYS, interpret_absolute_chord

SECTION_NAMES = {
    'v': 'Verse',
    'c': 'Chorus',
    'b': 'Bridge',
    'p': 'Prechorus',
    'm': 'Instrumental',
    'i': 'Intro',
    'o': 'Ending',
}


class Tag(models.Model):
    name = models.CharField(max_length=64, null=False, unique=True)

    def __str__(self):
        return self.name


class Song(models.Model):
    title = models.CharField(max_length=200)
    # TODO: This is an index - maybe the name should reflect this?
    original_key = models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(11)]
    )
    artist = models.CharField(max_length=200, null=True)
    key_notes = models.CharField(max_length=200, null=False, default="")
    verse_order = models.CharField(max_length=200, null=False, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey('User', null=True, on_delete=models.SET_NULL, related_name='songs_created')
    # Null for songs that haven't been saved since this field was added
    last_modified_at = models.DateTimeField(auto_now=True, null=True)
    last_modified_by = models.ForeignKey('User', null=True, on_delete=models.SET_NULL, related_name='songs_last_modified')
    raw = models.TextField()
    ccli_number = models.IntegerField(null=True, default=None)
    tags = models.ManyToManyField(Tag)
    is_deleted = models.BooleanField(default=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._key_index = self.original_key
        self._display_style = 'letters'

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('song', args=[str(self.id)])

    def save(self, *args, **kwargs):
        self.verse_order = self.verse_order.strip().lower().replace(',', '')

        # Remove double blank lines from text
        self.raw = re.sub(r"^([\s]*\n){2,}", "\n", self.raw, flags=re.MULTILINE)

        super().save(*args, **kwargs)

    def get_revision_content(self):
        """ Everything that a SongRevision stores about the song, as it is now """
        content = {}
        for name in SongRevision.SONG_FIELDS:
            # Values straight from a form may still be strings, which wouldn't match the ones from the database
            content[name] = self._meta.get_field(name).to_python(getattr(self, name))
        # Uploaded songs can have Windows line endings, but the editor removes them. That's not worth showing as a change.
        content['raw'] = re.sub(r'\r\n?', '\n', content['raw'])
        content['tag_names'] = sorted(self.tags.values_list('name', flat=True))
        return content

    def record_revision(self, action, user):
        """
        Adds the song as it is now to its history. Anything that changes a song needs to call this, after saving both
        the song and its tags. It isn't part of save(), as that doesn't know about the user or the tags.

        :param action: SongRevision.Action
        :param user: Who made the change, or None if we don't know
        """
        content = self.get_revision_content()
        latest, previous = [*self.revisions.order_by('-pk')[:2], None, None][:2]

        if action in (SongRevision.Action.EDITED, SongRevision.Action.REVERTED):
            if latest is not None and latest.content == content:
                # Someone pressed save without changing anything
                return

        if action == SongRevision.Action.EDITED and latest is not None and latest.can_condense(user):
            if previous is not None and previous.content == content:
                # They've undone their own edit, so there's nothing left to show
                latest.delete()
                return
            # created_at stays as it was, so that a long session of editing is still split up
            for name, value in content.items():
                setattr(latest, name, value)
            latest.save()
            return

        self.revisions.create(action=action, user=user, **content)

        too_old = self.revisions.order_by('-pk').values_list('pk', flat=True)[SongRevision.MAX_PER_SONG:]
        self.revisions.filter(pk__in=list(too_old)).delete()

    def revert_to(self, revision, user):
        """ Changes the song back to how it was in the revision. This is a new revision, so it can be undone. """
        for name in SongRevision.SONG_FIELDS:
            setattr(self, name, getattr(revision, name))
        self.last_modified_by = user
        self.save()
        # Any tags that have been deleted since then are left out
        self.tags.set(Tag.objects.filter(name__in=revision.tag_names))
        self.record_revision(SongRevision.Action.REVERTED, user)

    ###########################################
    # NON-DATABASE FUNCTIONS
    ###########################################

    @property
    def list_letter(self):
        """The letter to list the song under. Accents are ignored, and anything that isn't a letter goes under #."""
        first = unicodedata.normalize('NFD', self.title.strip())[:1].upper()
        return first if first.isascii() and first.isalpha() else '#'

    @property
    def authors(self):
        """ The names of everyone in the artist field """
        return [name.strip() for name in re.split(r'[;,&\+]', self.artist or '') if name.strip()]

    def check_verse_order(self):
        problems = []

        if self.verse_order == "":
            problems.append("Verse order empty")

        verses_in_order = {}

        for i in self.verse_order.split(' '):
            verses_in_order[i] = 0

        for i in re.findall(r'\{[a-zA-Z0-9]+\}', self.raw.lower()):
            section = i[1:-1]
            if section not in verses_in_order:
                problems.append("Section '{}' in song but not in verse order.".format(section))
            else:
                verses_in_order[section] += 1
            if re.sub(r'[0-9]+', '', section) not in SECTION_NAMES:
                problems.append("Section '{}' not a valid section type (see syntax help for full list).".format(section))

        for i in re.findall(r'\{[a-zA-Z0-9]+!\}', self.raw.lower()):
            section = i[1:-2]
            if section in verses_in_order:
                verses_in_order[section] += 1

        for i in verses_in_order:
            if verses_in_order[i] == 0:
                problems.append("Section '{}' found in the verse order but doesn't exist in the song".format(i))

        return problems

    def to_xml(self, alternate_title=None):
        _song = ElementTree.Element('song', {
            'xmlns': 'http://openlyrics.info/namespace/2009/song',
            'version': '0.9',
        })

        # Properties
        _properties = ElementTree.SubElement(_song, 'properties')
        _titles = ElementTree.SubElement(_properties, 'titles')
        _title = ElementTree.SubElement(_titles, 'title')
        _title.text = self.title
        if alternate_title is not None:
            ElementTree.SubElement(_titles, 'title').text = alternate_title

        _authors = ElementTree.SubElement(_properties, 'authors')
        # OpenLP needs there to be an author, even if it's empty
        for author in self.authors or ['']:
            _author = ElementTree.SubElement(_authors, 'author')
            _author.text = author

        if self.verse_order.strip():
            _verse_order = ElementTree.SubElement(_properties, 'verseOrder')
            _verse_order.text = self.verse_order

        # Lyrics
        _lyrics = ElementTree.SubElement(_song, 'lyrics')
        for section in self.sections:
            _lines = None
            if section['is_lyrical'] and section['subsections']:
                _verse = ElementTree.SubElement(_lyrics, 'verse', {
                    # Songs without any section headings don't have an ID
                    'name': section.get('id', section['code']),
                })
                for subsection in section['subsections']:
                    # Set break=optional (can we make it mandatory?)
                    for long_line in subsection:
                        for line in long_line:
                            line = ''.join([i['lyric'] for i in line])
                            line = line.replace('&nbsp;', ' ').strip()
                            line = re.sub(r' {2,}', ' ', line)
                            if line.strip():
                                _lines = ElementTree.SubElement(_verse, 'lines')
                                _lines.text = line
                    if _lines is not None:
                        _lines.set("break", "optional")
                # For some reason, casting an element to boolean will reveal whether it has any children.
                # This will remove a verse that has no lyrics in
                if not _verse:
                    _lyrics.remove(_verse)
            if _lines is not None:
                _lines.attrib.pop("break")

        rough_string = ElementTree.tostring(_song)
        reparsed = minidom.parseString(rough_string)
        return reparsed.toprettyxml(indent='  ')

    def display_in(self, target_key, display_style):
        """
        How to display the song's chords

        :param target_key: Key index as integer or absolute chord string
        :param display_style: Display style for chords
        """
        try:
            target_index = int(target_key) % 12
        except ValueError:
            target_index, _, _ = interpret_absolute_chord(target_key)

        if target_index is not None:
            self._key_index = target_index

        self._display_style = display_style

    @staticmethod
    def _extract_title(search):
        '''
        Returns the section title details

        :param search: Regex search to use to extract the details
        :return: (
            Section title, e.g. "Verse 2",
            Details of the section
        )
        '''
        if search is None:
            return ('', {'code': 'c', 'number': '', 'is_lyrical': True})

        section_code = search.group(1).lower()
        number = search.group(2)
        is_lyrical = not search.group(3) == '!'

        details = {
            'code': section_code,
            'number': number,
            'is_lyrical': is_lyrical,
            'id': '{}{}'.format(section_code, number),
        }

        return (
            '{} {}'.format(
                SECTION_NAMES.get(section_code, 'Section'),
                number,
            ).strip(),
            details,
        )

    def _extract_sections(self, text):
        section_header_re = re.compile(r'\{([vcbmiop])([0-9]*)(\!?)\}', flags=re.IGNORECASE|re.MULTILINE)
        sections = []
        remaining_text = text
        while True:
            title_search = section_header_re.search(remaining_text)

            title, section_details = self._extract_title(title_search)

            if title_search is None:
                sections.append(self._parse_section('', section_details, remaining_text))
                break

            remaining_text = remaining_text[title_search.end():]
            next_break = section_header_re.search(remaining_text)

            if next_break is None:
                sections.append(self._parse_section(title, section_details, remaining_text))
                break
            else:
                sections.append(self._parse_section(
                    title,
                    section_details,
                    remaining_text[:next_break.start()]
                ))

        return sections

    def _parse_section(self, title, details, text):
        section = {
            'title': title,
            **details,
        }

        # Section contains three levels of array:
        # Section [
        #   subsection [
        #       long_line [
        #           short_line [
        # ] ] ] ]

        text = text.strip()

        section['subsections'] = []
        for subsection_text in text.split('\n\n'):
            subsection = []
            for long_line_text in subsection_text.split('\n'):
                long_line = []
                for small_line in long_line_text.split("\\"):
                    long_line.append(self._parse_small_line(small_line))
                subsection.append(long_line)
            section['subsections'].append(subsection)

        return section

    def _parse_small_line(self, line):
        blocks = []
        a = line.split('[')
        for block in a:
            k = block.split(']')
            if len(k) > 1:
                chord = k[0]
                lyric = k[1]
            else:
                chord = ''
                lyric = block
            if not lyric.strip() and not chord.strip():
                continue
            # The spaces matter, as they keep the chords apart. The CSS for .block-lyric stops them being collapsed.
            lyric = lyric.replace('\n', '')
            blocks.append({'chord': Chord(chord, self, self._display_style), 'lyric': lyric})

        # Where a chord's in the middle of a word, mark the block as joined to the one before, so that they stay on the
        # same line. The rest of the lyrics on either side are split off into their own blocks, so they can still wrap.
        lyrics = [block['lyric'] for block in blocks]
        joined = [bool(''.join(lyrics[:i])[-1:].strip() and ''.join(lyrics[i:])[:1].strip())
                  for i in range(len(blocks) + 1)]
        split_blocks = []
        for i, block in enumerate(blocks):
            parts = re.split(r'(?<=\s)(?=\S)', block['lyric'], maxsplit=1) if joined[i] else [block['lyric']]
            if joined[i + 1]:
                parts[-1:] = re.split(r'(?<=\s)(?=\S+$)', parts[-1])
            split_blocks.append({**block, 'lyric': parts[0], 'joined': joined[i]})
            split_blocks += [{'chord': Chord('', self, self._display_style), 'lyric': part} for part in parts[1:]]
        return split_blocks

    @property
    def sections(self):
        return self._extract_sections(self.raw)

    @property
    def expanded_sections(self):
        sections = self._extract_sections(self.raw)

        non_lyrical_sections = {}
        for i in range(len(sections)):
            if not sections[i]['is_lyrical']:
                non_lyrical_sections[sections[i]['id']] = {
                    'prev': sections[i - 1]['id'] if i > 0 else None,
                    'next': sections[i + 1]['id'] if i < len(sections) - 1 else None,
                }

        section_order = self.verse_order.split(" ")
        intros = [i for i in non_lyrical_sections if i.startswith("i")]
        outros = [i for i in non_lyrical_sections if i.startswith("o")]
        section_order = intros + section_order + outros

        non_lyrical_sections = {i: non_lyrical_sections[i] for i in non_lyrical_sections if not (i.startswith("i") or i.startswith("o"))}

        new_section_order = []
        for section in section_order:
            for i in non_lyrical_sections:
                if non_lyrical_sections[i]['prev'] is None and non_lyrical_sections[i]['next'] == section:
                    new_section_order.append(i)
            new_section_order.append(section)
            for i in non_lyrical_sections:
                if non_lyrical_sections[i]['prev'] == section:
                    new_section_order.append(i)


        try:
            sections = {i['id']: i for i in sections}
            sections = [{**sections[i], 'is_repeat': i in new_section_order[:n]}
                        for n, i in enumerate(new_section_order) if i in sections]
        except Exception:
            sections = ['Error rendering song - check the verse order is okay']

        return sections

    @property
    def key(self):
        return self._key_index


class SongRevision(models.Model):
    """ A copy of a song, made each time it's changed. See Song.record_revision. """
    class Action(models.IntegerChoices):
        # Songs from before we kept a history start with one of these
        BASELINE = 1, 'Earliest recorded version'
        CREATED = 2, 'Created'
        EDITED = 3, 'Edited'
        DELETED = 4, 'Deleted'
        UNDELETED = 5, 'Undeleted'
        REVERTED = 6, 'Went back to an earlier version'

    # Edits by the same person within this long of the first one are combined
    CONDENSE_WINDOW = timedelta(minutes=10)

    # The oldest revisions are deleted once a song has more than this
    MAX_PER_SONG = 50

    # The fields that are copied from the song. If you add one to Song that can be edited, add it here too.
    SONG_FIELDS = ('title', 'artist', 'ccli_number', 'original_key', 'key_notes', 'verse_order', 'raw')

    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='revisions')
    action = models.IntegerField(choices=Action.choices)
    user = models.ForeignKey('User', null=True, on_delete=models.SET_NULL, related_name='song_revisions')
    created_at = models.DateTimeField(default=timezone.now)

    title = models.CharField(max_length=200)
    artist = models.CharField(max_length=200, null=True)
    ccli_number = models.IntegerField(null=True)
    original_key = models.IntegerField()
    key_notes = models.CharField(max_length=200, default="")
    verse_order = models.CharField(max_length=200, default="")
    raw = models.TextField()
    # Names rather than links to the tags, so that they're still here if the tag's deleted
    tag_names = JSONField(default=list)

    def __str__(self):
        return '{} ({}, {:%Y-%m-%d %H:%M})'.format(self.title, self.get_action_display(), self.created_at)

    def can_condense(self, user):
        """ Whether an edit the user's making now should be combined with this one, rather than being a new revision """
        return (
            self.action == self.Action.EDITED
            # If we don't know who made them, they might not be the same person
            and user is not None and self.user == user
            and timezone.now() - self.created_at < self.CONDENSE_WINDOW
        )

    @property
    def content(self):
        """ In the same format as Song.get_revision_content """
        return {name: getattr(self, name) for name in (*self.SONG_FIELDS, 'tag_names')}

    @property
    def details(self):
        """ Everything but the words and chords, as (label, value to display) """
        return [
            ('Title', self.title),
            ('Artist', self.artist or ''),
            ('Tags', '; '.join(self.tag_names)),
            ('CCLI number', '' if self.ccli_number is None else str(self.ccli_number)),
            ('Original key', KEYS[self.original_key % 12]),
            ('Advice on key', self.key_notes),
            ('Verse order', self.verse_order),
        ]

    def get_detail_changes(self, previous):
        """ The details that are different from the previous revision """
        return [
            {'label': label, 'old': old, 'new': new}
            for (label, old), (_, new) in zip(previous.details, self.details) if old != new
        ]

    def get_raw_changes(self, previous):
        """
        The lines of the words and chords that are different from the previous revision, with a couple of lines either
        side of them. The type of each line is 'added', 'removed', 'same', or 'gap' where some have been skipped.
        """
        old_lines = previous.raw.split('\n')
        new_lines = self.raw.split('\n')
        lines = []
        for group in SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_grouped_opcodes(2):
            if lines:
                lines.append({'type': 'gap', 'text': ''})
            for tag, old_start, old_end, new_start, new_end in group:
                if tag == 'equal':
                    lines += [{'type': 'same', 'text': line} for line in new_lines[new_start:new_end]]
                else:
                    lines += [{'type': 'removed', 'text': line} for line in old_lines[old_start:old_end]]
                    lines += [{'type': 'added', 'text': line} for line in new_lines[new_start:new_end]]
        return lines


class Set(models.Model):
    last_updated = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Owner is a UUID, but the UUID django field has a bug, so we'll just store it as a string
    # The UUID may match an actual User object, or it may just point to someone's local session.
    owner = models.CharField(max_length=36, default='')
    name = models.CharField(max_length=200, default='')
    is_public = models.BooleanField(default=True)
    is_protected = models.BooleanField(default=False)
    collaborators = models.ManyToManyField('User')

    def save(self, *args, **kwargs):

        # Let's make sure the set has a name while we're here
        if not self.name.strip():
            self.name = "Unnamed set"

        super().save(*args, **kwargs)

    @property
    def user(self):
        try:
            return User.objects.get(uuid=self.owner)
        except User.DoesNotExist:
            return None

    def __str__(self):
        return '"{}" containing {} songs'.format(self.name, self.num_of_songs)

    @property
    def num_of_items(self):
        return self.items.count()

    @property
    def num_of_songs(self):
        return ItemInSet.objects.filter(set=self, item_type=ItemInSet.ItemInSetType.SONG).count()
    
    def can_user_edit(self, uuid):
        if uuid == self.owner:
            return True
        
        # Gets correct user or None
        for collab in self.collaborators.all():
            if collab.uuid == uuid:
                return True
        
        return False


class ItemInSet(models.Model):
    class ItemInSetType(models.IntegerChoices):
        SONG = 1
        TEXT = 2
    set = models.ForeignKey(Set, null=False, on_delete=models.CASCADE, related_name='items')
    index_in_set = models.IntegerField(null=False)
    item_type = models.IntegerField(choices=ItemInSetType.choices, null=False)

    # Song info
    song = models.ForeignKey(Song, null=True, blank=True, on_delete=models.CASCADE)
    sounding_key_index = models.IntegerField(null=True, blank=True)
    notes = models.TextField(blank=True)

    # Text info
    title = models.CharField(max_length=200, blank=True, null=True)


class Beam(models.Model):
    last_updated = models.DateTimeField(auto_now=True)
    # Owner is a UUID, but the UUID django field has a bug, so we'll just store it as a string
    owner = models.CharField(max_length=36, default='')
    current_item = models.ForeignKey(ItemInSet, null=True, on_delete=models.SET_NULL, default=None)
    has_changed_count = models.IntegerField(default=0)
    beamer_device_name = models.CharField(max_length=200, default='Unknown')

    def save(self, *args, **kwargs):
        self.has_changed_count = self.has_changed_count + 1 % 10000

        super().save(*args, **kwargs)


class User(models.Model):
    uuid = models.CharField(max_length=36, null=False, unique=True)
    name = models.CharField(max_length=64, null=False, unique=True)
    password = models.CharField(max_length=256, null=False)
    is_admin = models.BooleanField(default=False)

    def __str__(self):
        return self.name

    def set_password(self, plain_text_password):
        self.password = make_password(plain_text_password)

    def check_password(self, plain_text_attempt):
        return check_password(plain_text_attempt, self.password)

    @property
    def sets(self):
        return Set.objects.filter(owner=self.uuid)
