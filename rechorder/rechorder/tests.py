import io
import json
import os
import re
import tempfile
import zipfile
from html import unescape
from pathlib import Path
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from rechorder.models import Beam, ItemInSet, Set, Song, SongRevision, Tag, User
from rechorder.storage import VersionedStaticFilesStorage
from rechorder.urls import urlpatterns

# Every URL must be in exactly one of these lists. If you've added a URL and test_all_urls_are_listed is failing,
# decide who should be able to use it, and give the view the matching decorator:

# Anyone can use these. They mustn't change songs or sets.
PUBLIC = {
    'index', 'songs', 'song', 'song.print', 'song.xml', 'song.verse_order_errors', 'song.transpose',
    'songs.download_xml', 'songs.openlp', 'openlp_plugin', 'openlp_plugin.download', '_download',
    'sets', 'set', 'set.print', 'set.openlp', 'set.song',
    # These are only for public sets
    'sets.openlp', 'set.openlp_songs',
    'beaming.toggle', 'beaming.status', 'slave', 'slave_to', 'slave_token',
    'settings', 'settings.set',
    # These do their own checks
    'user', 'user.update', 'users', 'user.login', 'user.create', 'user.logout',
}

# @_user_required
USERS_ONLY = {
    'song.create', 'song.update', 'song.delete', 'song.history', 'song.revert',
    'set.new', 'set.duplicate',
}

# @_user_required, and the user has to be able to edit the set
SET_EDITORS_ONLY = {
    'set.add_song', 'set.remove_song', 'set.add_text_item', 'set.update_order', 'set.rename', 'set.item.delete',
    'item_in_set.update_notes', 'item_in_set.set_key', 'item_in_set.set_title',
}

# @_user_required, and the user has to own the set
SET_OWNER_ONLY = {'set.delete', 'set.add_collaborator', 'set.remove_collaborator'}

# @_admin_required
ADMINS_ONLY = {'songs.deleted', 'song.restore', 'tags', 'tag.create', 'tag.delete', '_upload'}

# These show a page on GET, so can't be POST only
ALLOW_GET = {'song.create', 'song.history', 'songs.deleted', 'tags', '_upload'}


class PermissionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create(uuid='owner-uuid', name='owner', password='x')
        self.collaborator = User.objects.create(uuid='collaborator-uuid', name='collaborator', password='x')
        self.other = User.objects.create(uuid='other-uuid', name='other', password='x')
        self.admin = User.objects.create(uuid='admin-uuid', name='admin', password='x', is_admin=True)

        self.song = Song.objects.create(title='Song', artist='Artist', original_key=0, verse_order='v1', raw='{v1}\nHi')
        self.song.record_revision(SongRevision.Action.CREATED, self.owner)
        self.tag = Tag.objects.create(name='Tag')
        self.set = Set.objects.create(owner=self.owner.uuid, name='Set')
        self.set.collaborators.add(self.collaborator)
        self.item = self.add_item(self.set)

    def add_item(self, this_set):
        return ItemInSet.objects.create(
            set=this_set, song=self.song, index_in_set=0, sounding_key_index=0, notes='Line 1\nLine 2',
            item_type=ItemInSet.ItemInSetType.SONG)

    def client_for(self, uuid=None):
        client = Client()
        if uuid is not None:
            session = client.session
            session['user_uuid'] = uuid
            session.save()
        return client

    def url(self, name):
        for pattern in urlpatterns:
            if pattern.name == name:
                ids = {
                    'song_id': self.song.pk,
                    'set_id': self.set.pk,
                    'item_in_set_id': self.item.pk,
                    'revision_id': self.song.revisions.first().pk,
                }
                return reverse(name, kwargs={k: ids[k] for k in pattern.pattern.regex.groupindex})

    def post_data(self, name):
        return {
            'song.create': {'title': 'New', 'artist': 'A', 'original_key': 0, 'content': '{v1}'},
            'song.update': {'title': 'Changed', 'artist': 'A', 'original_key': 0, 'key_notes': '', 'verse_order': 'v1',
                            'content': '{v1}'},
            'set.add_song': {'song_id': self.song.pk},
            'set.remove_song': {'song_id': self.song.pk},
            'set.update_order': {'new_order': '[{}]'.format(self.item.pk)},
            'set.rename': {'name': 'Renamed'},
            'set.item.delete': {'item_id': self.item.pk},
            'set.add_collaborator': {'collaborator_name': 'other'},
            'set.remove_collaborator': {'collaborator_name': 'collaborator'},
            'item_in_set.update_notes': {'notes': 'New'},
            'item_in_set.set_key': {'sounding_key_index': 1},
            'item_in_set.set_title': {'new_title': 'New'},
            'tag.create': {'tag_name': 'New'},
            'tag.delete': {'tag_id': self.tag.pk},
        }.get(name, {})

    def post(self, client, name):
        return client.post(self.url(name), self.post_data(name), headers={'X-Requested-With': 'XMLHttpRequest'})

    def snapshot(self):
        models = (Song, SongRevision, Set, ItemInSet, Tag, Set.collaborators.through, Song.tags.through)
        return [list(model.objects.order_by('pk').values()) for model in models]

    def assert_rejected(self, client, names, status):
        before = self.snapshot()
        for name in sorted(names):
            with self.subTest(url=name):
                self.assertEqual(self.post(client, name).status_code, status)
                self.assertEqual(self.snapshot(), before)

    def assert_accepted(self, uuid, names):
        for name in sorted(names):
            with self.subTest(url=name):
                self.assertIn(self.post(self.client_for(uuid), name).status_code, (200, 302))
            # Undo whatever that changed, so that each URL is tested with the same data
            for model in (Song, Set, Tag, User):
                model.objects.all().delete()
            self.setUp()

    def test_all_urls_are_listed(self):
        lists = (PUBLIC, USERS_ONLY, SET_EDITORS_ONLY, SET_OWNER_ONLY, ADMINS_ONLY)
        listed = [name for names in lists for name in names]
        self.assertCountEqual(listed, {pattern.name for pattern in urlpatterns})

    def test_guests_cannot_change_anything(self):
        self.assert_rejected(self.client_for(), USERS_ONLY | SET_EDITORS_ONLY | SET_OWNER_ONLY, 401)
        self.assert_rejected(self.client_for(), ADMINS_ONLY, 403)

    def test_guests_cannot_change_their_old_sets(self):
        # Sets made before logging in was required belong to a uuid with no user
        self.set.owner = 'guest-uuid'
        self.set.save()
        self.assert_rejected(self.client_for('guest-uuid'), SET_EDITORS_ONLY | SET_OWNER_ONLY, 401)
        self.assertContains(self.client_for('guest-uuid').get(self.url('set')), 'Set')

    def test_users_cannot_change_other_peoples_sets(self):
        self.assert_rejected(self.client_for(self.other.uuid), SET_EDITORS_ONLY | SET_OWNER_ONLY | ADMINS_ONLY, 403)

    def test_collaborators_cannot_do_owner_things(self):
        self.assert_rejected(self.client_for(self.collaborator.uuid), SET_OWNER_ONLY, 403)

    def test_permitted_users(self):
        self.assert_accepted('other-uuid', USERS_ONLY)
        self.assert_accepted('collaborator-uuid', SET_EDITORS_ONLY)
        self.assert_accepted('owner-uuid', SET_EDITORS_ONLY | SET_OWNER_ONLY)
        self.assert_accepted('admin-uuid', ADMINS_ONLY - {'songs.deleted', 'tags'})

    def test_get_does_not_change_anything(self):
        before = self.snapshot()
        for name in sorted((USERS_ONLY | SET_EDITORS_ONLY | SET_OWNER_ONLY | ADMINS_ONLY)):
            with self.subTest(url=name):
                response = self.client_for(self.admin.uuid).get(self.url(name))
                self.assertEqual(response.status_code, 200 if name in ALLOW_GET else 405)
                self.assertEqual(self.snapshot(), before)

    def test_guests_are_sent_to_log_in(self):
        login = reverse('settings') + '?login_required=1'
        self.assertRedirects(self.client_for().get(reverse('song.create')), login)
        self.assertRedirects(self.client_for().post(reverse('set.new')), login)
        self.assertContains(self.client_for().get(login), 'You need to log in')

    def test_song_authors_are_recorded(self):
        self.post(self.client_for(self.owner.uuid), 'song.create')
        song = Song.objects.get(title='New')
        self.assertEqual((song.created_by, song.last_modified_by), (self.owner, self.owner))

        self.song = song
        self.post(self.client_for(self.other.uuid), 'song.update')
        song.refresh_from_db()
        self.assertEqual((song.created_by, song.last_modified_by), (self.owner, self.other))

    def test_edit_controls(self):
        song_in_set = reverse('set.song', args=[self.set.pk, 0])
        # (page, something that's only there if you can edit, who can edit)
        pages = (
            (self.url('song'), 'id="btn-editor-save"', {'owner', 'collaborator', 'other'}),
            (self.url('song'), 'action="/set/new"', {'owner', 'collaborator', 'other'}),
            (self.url('songs'), 'href="/song/create"', {'owner', 'collaborator', 'other'}),
            (self.url('sets'), 'action="/set/new"', {'owner', 'collaborator', 'other'}),
            (self.url('set'), 'id="btn-editor-save"', {'owner', 'collaborator'}),
            (self.url('set'), '/duplicate"', {'owner', 'collaborator', 'other'}),
            (song_in_set, 'id="btn-notes-editor-save"', {'owner', 'collaborator'}),
        )
        for page, control, editors in pages:
            for name in ('owner', 'collaborator', 'other', 'guest'):
                with self.subTest(page=page, control=control, user=name):
                    # The guest uuid has no user
                    response = self.client_for(name + '-uuid').get(page)
                    self.assertEqual(control in response.content.decode(), name in editors)

        for name in ('owner', 'collaborator', 'other', 'guest'):
            for page in ('set', 'song'):
                self.assertContains(self.client_for(name + '-uuid').get(self.url(page)), 'id="btn-toggle-share"')

        # Everyone can still read the notes
        self.assertContains(self.client_for().get(song_in_set), 'Line 1<br>Line 2')
        # and use the title to get to the song
        self.assertContains(self.client_for().get(song_in_set), '<h1 id="song-title"><a href="{}">'.format(self.url('song')))


class OpenLPTests(TestCase):
    def setUp(self):
        self.set = Set.objects.create(name='Sunday Morning')

    def add_song(self, **kwargs):
        song = Song.objects.create(**{
            'title': 'Song', 'artist': 'Artist', 'original_key': 0, 'verse_order': 'v1', 'raw': '{v1}\nHi', **kwargs})
        # In reverse, to check that they're sorted
        ItemInSet.objects.create(set=self.set, song=song, index_in_set=-song.pk, sounding_key_index=0,
                                 item_type=ItemInSet.ItemInSetType.SONG)

    def get_items(self):
        response = self.client.get(reverse('set.openlp', args=[self.set.pk]))
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="sunday-morning.osz"')
        with zipfile.ZipFile(io.BytesIO(response.content)) as zip_file:
            core, *items = json.loads(zip_file.read('service_data.osj'))
        self.assertEqual(core['openlp_core']['openlp-servicefile-version'], 3)
        return [item['serviceitem'] for item in items]

    def get_slides(self):
        [item] = self.get_items()
        return [(slide['verseTag'], slide['raw_slide']) for slide in item['data']]

    def test_song(self):
        self.add_song(title="It's a Song (Live)", artist='First Person & Second Person', verse_order='v1 c v1',
                      raw='{i!}\n[A] [B]\n{v1}\n[A]One \\two\n\nTh[B]ree\n{c}\nFour & five')
        verse = 'One\ntwo\n[---]\nThree'
        self.assertEqual(self.get_slides(), [('V1', verse), ('C1', 'Four & five'), ('V1', verse)])

        header = self.get_items()[0]['header']
        self.assertEqual((header['name'], header['title']), ('songs', "It's a Song (Live)"))
        self.assertRegex(header['data']['title'], '^its a song live @from rechorder [0-9]+ [0-9a-f]{8}$')
        self.assertEqual(header['data']['authors'], 'First Person, Second Person')
        # OpenLP breaks the XML if it has a declaration
        self.assertTrue(header['xml_version'].startswith('<song '))

    def test_each_version_of_a_song_is_different(self):
        """ OpenLP uses the title to choose between its copy of the song and ours """
        self.add_song()
        original = self.get_items()[0]['header']
        self.assertEqual(self.get_items()[0]['header'], original)

        song = Song.objects.get()
        song.raw = '{v1}\nChanged'
        song.save()
        changed = self.get_items()[0]['header']
        self.assertNotEqual(changed['data']['title'], original['data']['title'])
        # That's not in the title that's shown on the screen
        self.assertEqual(changed['title'], 'Song')

        # and it's only for service files
        self.assertNotIn('ReChorder', song.to_xml())

    def test_only_songs_are_included_in_order(self):
        self.add_song(title='Last')
        self.add_song(title='Instrumental', raw='{i!}\n[A]')
        self.add_song(title='First')
        ItemInSet.objects.create(set=self.set, index_in_set=0, item_type=ItemInSet.ItemInSetType.TEXT, title='Notices')
        self.assertEqual([item['header']['title'] for item in self.get_items()], ['First', 'Last'])

    def test_no_verse_order_or_artist(self):
        self.add_song(verse_order='', artist=None, raw='{v1}\nOne\n{m2}\nTwo')
        self.assertEqual(self.get_slides(), [('V1', 'One'), ('O2', 'Two')])
        self.assertEqual(self.get_items()[0]['header']['data']['authors'], 'Author Unknown')

    def test_no_section_headings(self):
        self.add_song(verse_order='', raw='[A]One\nTwo')
        self.assertEqual(self.get_slides(), [('C1', 'One\nTwo')])

    def test_empty_set(self):
        self.assertEqual(self.get_items(), [])

    def test_library_for_plugin(self):
        self.add_song(title='First')
        self.add_song(title='Instrumental', raw='{i!}\n[A]')
        self.add_song(title='Deleted', is_deleted=True)
        # These characters aren't allowed in XML
        self.add_song(title='Broken', raw='{v1}\n\x01')
        with self.assertLogs('rechorder.openlp', 'ERROR'):
            library = self.client.get(reverse('songs.openlp')).json()
        self.assertEqual((library['failed'], library['without_lyrics']), (['Broken'], ['Instrumental']))
        [song] = library['songs']
        self.assertEqual((song['id'], song['title']), (Song.objects.get(title='First').pk, 'First'))
        self.assertRegex(song['version_name'], '^From ReChorder {} [0-9a-f]{{8}}$'.format(song['id']))

        # It's the same as in service files, so that OpenLP uses the plugin's copy of the song for them
        Song.objects.get(title='Broken').delete()
        Song.objects.get(title='Deleted').delete()
        [item] = self.get_items()
        self.assertEqual(item['header']['xml_version'], song['xml'])
        self.assertIn('<title>{}</title>'.format(song['version_name']), song['xml'])

    def test_sets_for_plugin(self):
        self.add_song(title='Last')
        self.add_song(title='Instrumental', raw='{i!}\n[A]')
        self.add_song(title='First')
        ItemInSet.objects.create(set=self.set, index_in_set=0, item_type=ItemInSet.ItemInSetType.TEXT, title='Notices')
        owner = User.objects.create(uuid='owner-uuid', name='owner', password='x')
        newer_set = Set.objects.create(name='Evening', owner=owner.uuid)
        private_set = Set.objects.create(name='Private', owner=owner.uuid, is_public=False)

        sets = self.client.get(reverse('sets.openlp')).json()['sets']
        self.assertEqual([(s['id'], s['name'], s['owner'], s['song_count']) for s in sets], [
            (newer_set.pk, 'Evening', 'owner', 0), (self.set.pk, 'Sunday Morning', '', 3)])

        library = self.client.get(reverse('set.openlp_songs', args=[self.set.pk])).json()
        self.assertEqual([song['title'] for song in library['songs']], ['First', 'Last'])
        self.assertEqual(library['without_lyrics'], ['Instrumental'])
        self.assertEqual(self.client.get(reverse('set.openlp_songs', args=[private_set.pk])).status_code, 404)

    def test_plugin_download(self):
        self.assertContains(self.client.get(reverse('songs')), reverse('openlp_plugin'))
        page = self.client.get(reverse('openlp_plugin'), secure=True)
        self.assertContains(page, reverse('openlp_plugin.download'))
        self.assertContains(page, 'https://testserver/')

        response = self.client.get(reverse('openlp_plugin.download'), secure=True)
        with zipfile.ZipFile(io.BytesIO(response.content)) as zip_file:
            files = {name: zip_file.read(name).decode() for name in zip_file.namelist()}
        folder = 'contrib/plugins/rechorder/'
        self.assertEqual(files[folder + 'address.txt'], 'https://testserver/')
        self.assertIn('class RechorderPlugin', files[folder + 'rechorderplugin.py'])
        self.assertTrue(all(re.fullmatch(folder + r'(\w+\.py|address\.txt)', name) for name in files), files.keys())

    def test_plugin_not_deployed(self):
        with patch('rechorder.openlp.PLUGIN_FOLDER', Path('/nonexistent')):
            songs = self.client.get(reverse('songs'))
            self.assertNotContains(songs, reverse('openlp_plugin'))
            self.assertContains(songs, reverse('songs.download_xml'))
            for name in ('openlp_plugin', 'openlp_plugin.download'):
                self.assertEqual(self.client.get(reverse(name)).status_code, 404)


class SongHistoryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(uuid='user-uuid', name='someone', password='x', is_admin=True)
        session = self.client.session
        session['user_uuid'] = self.user.uuid
        session.save()

        self.fast = Tag.objects.create(name='Fast')
        self.slow = Tag.objects.create(name='Slow')
        self.data = {'title': 'Song', 'artist': 'Artist', 'original_key': 0, 'key_notes': '', 'verse_order': 'v1',
                     'content': '{v1}\nOne\nTwo', 'ccli_number': '123', 'tags[]': [self.fast.pk]}
        self.client.post(reverse('song.create'), self.data)
        self.song = Song.objects.get()

    def post(self, name, *args, **data):
        return self.client.post(reverse(name, args=[self.song.pk, *args]), data)

    def edit(self, **changes):
        self.assertEqual(self.post('song.update', **{**self.data, **changes}).status_code, 200)

    def history(self):
        return self.client.get(reverse('song.history', args=[self.song.pk]))

    def actions(self):
        return [SongRevision.Action(action).name for action in
                self.song.revisions.order_by('pk').values_list('action', flat=True)]

    def test_changes_are_recorded(self):
        self.edit(title='New title')
        self.post('song.delete')
        self.post('song.restore')
        self.assertEqual(self.actions(), ['CREATED', 'EDITED', 'DELETED', 'UNDELETED'])
        self.assertEqual({revision.user for revision in self.song.revisions.all()}, {self.user})

    def test_saves_without_changes_are_not_recorded(self):
        self.edit()
        self.assertEqual(self.actions(), ['CREATED'])
        self.edit(**{'tags[]': [self.slow.pk]})
        self.assertEqual(self.actions(), ['CREATED', 'EDITED'])

    def test_close_edits_are_condensed(self):
        self.edit(title='First')
        self.edit(title='Second')
        self.assertEqual(list(self.song.revisions.order_by('pk').values_list('title', flat=True)), ['Song', 'Second'])

        # The time limit's from the first edit, not the latest one
        self.song.revisions.update(created_at=timezone.now() - SongRevision.CONDENSE_WINDOW)
        self.edit(title='Third')
        self.assertEqual(self.actions(), ['CREATED', 'EDITED', 'EDITED'])

    def test_undoing_a_close_edit_removes_it(self):
        self.edit(title='Mistake')
        self.edit()
        self.assertEqual(self.actions(), ['CREATED'])

    def test_other_edits_are_not_condensed(self):
        self.edit(title='First')
        self.song.revisions.update(user=User.objects.create(uuid='other-uuid', name='other', password='x'))
        self.edit(title='Second')
        self.assertEqual(self.actions(), ['CREATED', 'EDITED', 'EDITED'])

        # Only edits are combined, so going back to a version always shows up
        self.post('song.revert', self.song.revisions.get(title='First').pk)
        self.edit(title='Third')
        self.assertEqual(self.actions(), ['CREATED', 'EDITED', 'EDITED', 'REVERTED', 'EDITED'])

    def test_edits_by_unknown_people_are_not_condensed(self):
        for title in ('First', 'Second'):
            self.song.title = title
            self.song.save()
            self.song.record_revision(SongRevision.Action.EDITED, None)
        self.assertEqual(self.actions(), ['CREATED', 'EDITED', 'EDITED'])

    def test_oldest_revisions_are_deleted(self):
        other = Song.objects.create(title='Other', artist='Artist', original_key=0, raw='')
        other.record_revision(SongRevision.Action.CREATED, None)

        # With the one from creating the song, this is one too many
        for i in range(SongRevision.MAX_PER_SONG):
            self.song.title = str(i)
            self.song.save()
            # Edits by unknown people aren't condensed
            self.song.record_revision(SongRevision.Action.EDITED, None)

        titles = list(self.song.revisions.order_by('pk').values_list('title', flat=True))
        self.assertEqual(titles, [str(i) for i in range(SongRevision.MAX_PER_SONG)])
        self.assertEqual(other.revisions.count(), 1)
        self.assertEqual(self.history().status_code, 200)

    def test_restoring_a_song_that_is_not_deleted(self):
        self.post('song.restore')
        self.assertEqual(self.actions(), ['CREATED'])

    def test_line_endings_are_not_a_change(self):
        song = Song.objects.create(title='Song', artist='Artist', original_key=0, raw='{v1}\r\nOne')
        song.record_revision(SongRevision.Action.CREATED, None)
        song.raw = '{v1}\nOne'
        song.save()
        song.record_revision(SongRevision.Action.EDITED, None)
        self.assertEqual(song.revisions.count(), 1)

    def test_revert(self):
        original = self.song.revisions.get()
        self.edit(title='New', artist='New', original_key=5, key_notes='New', verse_order='c', content='{c}\nNew',
                  ccli_number='', **{'tags[]': [self.slow.pk]})
        edited = self.song.revisions.get(action=SongRevision.Action.EDITED)
        self.assertEqual((edited.title, edited.ccli_number, edited.tag_names), ('New', None, ['Slow']))

        self.assertRedirects(self.post('song.revert', original.pk), reverse('song.history', args=[self.song.pk]))
        self.song = Song.objects.get()
        self.assertEqual(self.song.get_revision_content(), original.content)
        self.assertEqual(self.actions(), ['CREATED', 'EDITED', 'REVERTED'])

        # That can be undone too
        self.post('song.revert', edited.pk)
        self.assertEqual(Song.objects.get().get_revision_content(), edited.content)

    def test_revert_with_a_deleted_tag(self):
        original = self.song.revisions.get()
        self.edit(**{'tags[]': [self.slow.pk]})
        self.fast.delete()
        self.post('song.revert', original.pk)
        self.assertEqual(self.song.tags.count(), 0)
        self.assertContains(self.history(), 'Fast')

    def test_cannot_revert_deleted_songs_or_to_other_songs(self):
        other = Song.objects.create(title='Other', artist='Artist', original_key=0, raw='')
        other.record_revision(SongRevision.Action.CREATED, None)
        self.assertEqual(self.post('song.revert', other.revisions.get().pk).status_code, 404)

        original = self.song.revisions.get()
        self.edit(title='New')
        self.post('song.delete')
        self.assertEqual(self.post('song.revert', original.pk).status_code, 404)
        self.assertNotContains(self.history(), 'Go back to this version')

    def test_history_page(self):
        self.assertNotContains(self.history(), 'Go back to this version')
        self.edit(original_key=3, content='{v1}\nOne\n<b>Three</b>')
        response = self.history()
        self.assertContains(response, 'Go back to this version', count=1)
        self.assertContains(response, '<del>A</del>')
        self.assertContains(response, '<ins>C</ins>')
        self.assertContains(response, '<div class="diff-same">One</div><div class="diff-removed">Two</div>'
                                      '<div class="diff-added">&lt;b&gt;Three&lt;/b&gt;</div>')
        self.assertContains(self.client.get(self.song.get_absolute_url()), reverse('song.history', args=[self.song.pk]))

    def test_skipped_lines_are_marked(self):
        lines = [str(i) for i in range(20)]
        old = SongRevision(raw='\n'.join(lines))
        new = SongRevision(raw='\n'.join(['first', *lines[1:-1], 'last']))
        changes = new.get_raw_changes(old)
        self.assertEqual([line['type'] for line in changes],
                         ['removed', 'added', 'same', 'same', 'gap', 'same', 'same', 'removed', 'added'])


class SettingsTests(TestCase):
    def setUp(self):
        self.song = Song.objects.create(title='Song', artist='Artist', original_key=3, verse_order='v1',
                                        raw='{v1}\n[C]Hi')
        this_set = Set.objects.create(owner='me', name='Set')
        self.item = ItemInSet.objects.create(
            set=this_set, song=self.song, index_in_set=0, sounding_key_index=5,
            item_type=ItemInSet.ItemInSetType.SONG)
        self.song_in_set_url = reverse('set.song', args=[this_set.pk, 0])

    def set(self, **data):
        response = self.client.post(reverse('settings.set'), data)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_pages_do_not_reset_each_others_settings(self):
        self.set(display_style='roman', opt_line_breaks='true', hide_nav_buttons='true')
        self.set(permitted_shapes='{"1": "on"}', device_name='Phone')
        self.set(hide_nav_buttons='false')

        session = self.client.session
        self.assertEqual(session['chord_display_style'], 'roman')
        self.assertTrue(session['opt_line_breaks'])
        self.assertFalse(session['hide_nav_buttons'])
        self.assertEqual(session['selected_chord_shapes'], [1])
        self.assertEqual(session['device_name'], 'Phone')

    def test_song_is_sent_back_with_new_settings(self):
        data = self.set(display_style='roman', hide_section_hr='true', song_id=self.song.pk)
        self.assertIn('block-chord roman', data['song_data']['song_html'])
        self.assertEqual(data['visual_style_classes'], 'hide-section-hr')
        self.assertEqual(data['song_data']['key_details']['key_index'], 3)

        # In a set, it has to stay in the set's key
        data = self.set(song_id=self.song.pk, item_in_set_id=self.item.pk)
        self.assertEqual(data['song_data']['key_details']['key_index'], 5)

        self.assertNotIn('song_data', self.set(display_style='letters'))

    def test_lock_notes(self):
        self.assertNotContains(self.client.get(self.song_in_set_url), 'class="lock-notes"')
        self.assertEqual(self.set(lock_notes='true')['visual_style_classes'], 'lock-notes')
        response = self.client.get(self.song_in_set_url)
        self.assertContains(response, 'class="lock-notes"')
        self.assertContains(response, 'id="lock-notes" checked')
        # There aren't any notes outside of a set
        self.assertNotContains(self.client.get(reverse('song', args=[self.song.pk])), 'id="lock-notes"')

    def test_colour_sections(self):
        # The setting's old name
        session = self.client.session
        session['distinguish_choruses'] = True
        session.save()
        self.assertEqual(self.set()['visual_style_classes'], 'colour-sections')

        self.assertEqual(self.set(colour_sections='false')['visual_style_classes'], '')
        self.assertEqual(self.set(colour_sections='true')['visual_style_classes'], 'colour-sections')
        response = self.client.get(reverse('song', args=[self.song.pk]))
        self.assertContains(response, 'class="colour-sections">')
        self.assertContains(response, 'class="song-section section-v"')
        # They're never coloured when printing
        self.assertNotContains(self.client.get(reverse('song.print', args=[self.song.pk])), 'colour-sections')

        # Text without a heading isn't a chorus, even though it's given the same code
        for raw, order, count in (('{v1}\n[C]Hi\n\n{c1}\n[C]Ho', 'v1 c1 v1 c1', 1), ('[C]Hi', '', 0)):
            with self.subTest(raw=raw):
                song = Song.objects.create(title='Song', original_key=3, verse_order=order, raw=raw)
                html = render_to_string('rechorder/_print_song.html', {'song': song, 'is_verse_order_okay': True})
                self.assertEqual(html.count('song-section section-c"'), count)
                if count:
                    html = render_to_string('rechorder/_print_song.html', {
                        'song': song, 'is_verse_order_okay': True, 'repeats': 'full'})
                    self.assertEqual(html.count('song-section section-c"'), 2)

    def test_repeats(self):
        self.song.raw = '{v1}\n[C]Hi\n\n{c1}\n[C]Ho\n\n{v2}\n[C]Hey'
        self.song.verse_order = 'v1 c1 v2 c1'
        self.song.save()
        for repeats, titles, choruses in (
            ('hide', ['Verse 1', 'Chorus 1', 'Verse 2'], 1),
            ('title', ['Verse 1', 'Chorus 1', 'Verse 2', 'Chorus 1'], 1),
            ('full', ['Verse 1', 'Chorus 1', 'Verse 2', 'Chorus 1'], 2),
            # Falls back to the default
            ('nonsense', ['Verse 1', 'Chorus 1', 'Verse 2'], 1),
        ):
            with self.subTest(repeats=repeats):
                html = self.set(repeats=repeats, song_id=self.song.pk)['song_data']['song_html']
                self.assertEqual(re.findall(r'class="section-title.*?">(.*?)<', html), titles)
                self.assertEqual(html.count('title-only'), 1 if repeats == 'title' else 0)
                self.assertEqual(html.count('>Ho<'), choruses)

    def test_old_full_song_order_setting_is_kept(self):
        self.client.get(self.song_in_set_url)
        session = self.client.session
        del session['repeats']
        session['display_full_song_order'] = True
        session.save()
        self.assertEqual(self.client.get(self.song_in_set_url).context['repeats'], 'full')

    def test_words_are_not_split(self):
        for raw, expected in (
            ('[C]Amazing gr[F]ace how sweet', ['Amazing ', 'gr|ace ', 'how sweet']),
            ('A[C]ma[D]zing [F]grace', ['A|ma|zing ', 'grace']),
            ('wor[C][D]ld', ['wor||ld']),
            ('[C]one [F]two[G] three', ['one ', 'two', ' three']),
            ('[C][F] [G]', ['', ' ', '']),
        ):
            with self.subTest(raw=raw):
                blocks = Song(raw=raw, original_key=3)._parse_small_line(raw)
                words = []
                for block in blocks:
                    if block.get('joined'):
                        words[-1] += '|' + block['lyric']
                    else:
                        words.append(block['lyric'])
                self.assertEqual(words, expected)

    def test_formatting_tab(self):
        beam = Beam.objects.create(owner='them', current_item=self.item)
        for page in (reverse('song', args=[self.song.pk]), self.song_in_set_url, reverse('slave_to', args=[beam.pk])):
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertContains(response, 'id="formatting-settings"')
                # If the switch isn't there, the setting mustn't be sent either, or it'd be overwritten
                has_nav_buttons = page == self.song_in_set_url
                for text in ('id="show-nav-buttons"', "'hide_nav_buttons':"):
                    self.assertEqual(text in response.content.decode(), has_nav_buttons)
        self.assertNotContains(self.client.get(reverse('settings')), 'id="chord-display-style"')


class StaticFileTests(TestCase):
    def test_addresses_change_with_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            storage = VersionedStaticFilesStorage(folder, '/static/')
            icon = Path(folder, 'icon.svg')
            icon.write_text('old')
            old_url = storage.url('icon.svg')
            self.assertRegex(old_url, r'^/static/icon\.svg\?v=[0-9a-f]{8}$')
            self.assertEqual(storage.url('icon.svg'), old_url)

            icon.write_text('new')
            os.utime(icon, (0, 0))
            self.assertNotEqual(storage.url('icon.svg'), old_url)
            self.assertEqual(storage.url('missing.svg'), '/static/missing.svg')

    def test_pages_use_them(self):
        html = self.client.get(reverse('songs')).content.decode()
        for name in ('icons/mdi-magnify.svg', 'js/common.js'):
            self.assertRegex(html, re.escape(name) + r'\?v=[0-9a-f]{8}"')


class SongListTests(TestCase):
    def test_grouped_by_letter(self):
        for title in ('Zion', 'be Still', 'Élan', 'Abide', 'Echo', '10,000', 'Bless', "'Tis", 'Even'):
            Song.objects.create(title=title, original_key=0, raw='{v1}\nHi')
        Song.objects.create(title='Quiet', original_key=0, raw='{v1}\nHi', is_deleted=True)

        html = self.client.get(reverse('songs')).content.decode()
        self.assertEqual(html.count('<li class="song-li-all'), 9)
        # The letters and titles, in the order they're on the page
        found = re.findall(r'class="(?:song-group-letter|list-primary)">(.*?)<', html)
        self.assertEqual([unescape(text) for text in found], [
            '#', "'Tis", '10,000',
            'A', 'Abide',
            'B', 'be Still', 'Bless',
            'E', 'Echo', 'Even', 'Élan',
            'Z', 'Zion',
        ])


class SetListTests(TestCase):
    BUTTON = 'My sets</button>'
    SHARED_BUTTON = 'Shared with me</button>'

    def setUp(self):
        self.me = User.objects.create(uuid='me', name='me', password='x')
        User.objects.create(uuid='them', name='them', password='x')
        for owner in ('me', 'them', 'old-guest'):
            for is_public in (True, False):
                name = '{} {}'.format(owner, 'public' if is_public else 'private')
                Set.objects.create(owner=owner, name=name, is_public=is_public)

    def client_for(self, uuid):
        client = Client()
        session = client.session
        session['user_uuid'] = uuid
        session.save()
        return client

    def assert_shows(self, response, names):
        self.assertCountEqual([s.name for s in response.context['sets']], names)

    def test_shows_my_sets_and_public_sets(self):
        response = self.client_for('me').get('/set/')
        self.assert_shows(response, ['me public', 'me private', 'them public', 'old-guest public'])
        self.assertContains(response, self.BUTTON)

    def test_filter_is_remembered(self):
        client = self.client_for('me')
        mine = ['me public', 'me private']
        self.assert_shows(client.get('/set/?mine=1'), mine)
        self.assert_shows(client.get('/set/'), mine)
        self.assert_shows(client.get('/set/?page=1'), mine)
        self.assertEqual(len(client.get('/set/?mine=0').context['sets']), 4)
        self.assertEqual(len(client.get('/set/').context['sets']), 4)

    def test_shared_sets(self):
        for name in ('them public', 'them private'):
            this_set = Set.objects.get(name=name)
            # With more than one collaborator, to check that the set's only listed once
            this_set.collaborators.add(self.me, User.objects.get(name='them'))

        mine = ['me public', 'me private']
        shared = ['them public', 'them private']
        client = self.client_for('me')
        response = client.get('/set/')
        self.assert_shows(response, mine + shared + ['old-guest public'])
        self.assertContains(response, self.SHARED_BUTTON)
        self.assertContains(response, 'Shared with you', count=2)

        self.assert_shows(client.get('/set/?shared=1'), shared)
        self.assert_shows(client.get('/set/?mine=1'), mine + shared)
        self.assert_shows(client.get('/set/?shared=0'), mine)

    def test_header_link(self):
        set_url = reverse('set', args=[Set.objects.get(name='me public').pk])
        client = self.client_for('me')
        # From the set itself, it goes to the list. From anywhere else, it goes to the current set
        self.assertEqual(client.get(set_url).context['header_link_set'], '/set/')
        self.assertEqual(client.get('/song/').context['header_link_set'], set_url)

    def test_set_list_keeps_current_set(self):
        first, second = Set.objects.get(name='me public'), Set.objects.get(name='me private')
        client = self.client_for('me')
        client.get(reverse('set', args=[first.pk]))
        client.get('/set/')
        self.assertEqual(client.get('/song/').context['current_set_id'], first.pk)
        client.get(reverse('set', args=[second.pk]))
        self.assertEqual(client.get('/song/').context['current_set_id'], second.pk)

    def test_guests(self):
        public =['me public', 'them public', 'old-guest public']
        client = self.client_for('new-guest')
        # They can't see the button, so they mustn't be able to get stuck with the filter on
        response = client.get('/set/?mine=1&shared=1')
        self.assert_shows(response, public)
        self.assertNotContains(response, self.BUTTON)

        # Guests with sets from before logging in was required can still find them
        response = self.client_for('old-guest').get('/set/?mine=1')
        self.assert_shows(response, ['old-guest public', 'old-guest private'])
        self.assertContains(response, self.BUTTON)
        self.assertNotContains(response, self.SHARED_BUTTON)
