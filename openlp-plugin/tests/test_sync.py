"""
Tests of copying songs into OpenLP's library. These need OpenLP to be installed, see the README for how to run them.
"""
import json
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from openlp.core.common.registry import Registry
from openlp.core.db.manager import DBManager
from openlp.plugins.songs.lib.db import Author, Song, Topic, init_schema

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from rechorder.sync import DownloadError, get_library, get_sets, get_songs_in_set, update_songs # noqa: E402

XML = '''<song xmlns="http://openlyrics.info/namespace/2009/song" version="0.9">
<properties><titles><title>{title}</title><title>{version_name}</title></titles>
<authors>{authors}</authors><verseOrder>v1</verseOrder></properties>
<lyrics>{lyrics}</lyrics></song>'''


def make_song(song_id=1, version='aaaa1111', title='Song', authors=('Someone',), words='Words'):
    version_name = 'From ReChorder {} {}'.format(song_id, version)
    return {'id': song_id, 'title': title, 'version_name': version_name, 'xml': XML.format(
        title=title, version_name=version_name,
        authors=''.join('<author>{}</author>'.format(author) for author in authors),
        lyrics='<verse name="v1"><lines>{}</lines></verse>'.format(words) if words else '')}


class SyncTestCase(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        Registry.create()
        # This also stops it from using the real database
        settings = MagicMock()
        settings.value.return_value = ''
        Registry().register('settings', settings)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.manager = DBManager('songs', init_schema, session=init_schema('sqlite:///{}/songs'.format(folder.name)))
        self.addCleanup(self.manager.session.close)

    def update(self, *songs):
        """ Returns the number of songs that were added, updated, unchanged and failed """
        results, _ = update_songs(self.manager, songs, lambda number: True)
        return [len(titles) for titles in results.values()]

    def get_songs(self):
        self.manager.session.expire_all()
        return self.manager.get_all_objects(Song, order_by_ref=Song.id)


class UpdateSongsTests(SyncTestCase):
    def test_add_then_update(self):
        self.assertEqual(self.update(make_song(1), make_song(2, title='Other')), [2, 0, 0, 0])
        self.assertEqual(self.update(make_song(1), make_song(2, title='Other')), [0, 0, 2, 0])

        self.assertEqual(self.update(
            make_song(1, 'bbbb2222', 'New title', ['Someone', 'Someone else'], 'New words'), make_song(2, title='Other'),
            make_song(3, title='Third')), [1, 1, 1, 0])
        song, other, third = self.get_songs()
        self.assertEqual((song.id, song.title, song.alternate_title), (1, 'New title', 'From ReChorder 1 bbbb2222'))
        self.assertEqual(sorted(author.display_name for author in song.authors), ['Someone', 'Someone else'])
        self.assertIn('New words', song.lyrics)
        self.assertEqual((song.search_title, song.search_lyrics),
                         ('new title@from rechorder 1 bbbb2222', 'new words'))
        self.assertEqual((other.title, third.title), ('Other', 'Third'))

    def test_things_from_openlp_are_kept(self):
        self.update(make_song())
        [song] = self.get_songs()
        song.theme_name = 'Blue'
        song.copyright = 'Public domain'
        song.ccli_number = '123'
        song.topics.append(Topic(name='Harvest'))
        self.manager.save_object(song)
        self.assertEqual(self.update(make_song(version='bbbb2222', words='New')), [0, 1, 0, 0])
        [song] = self.get_songs()
        self.assertEqual((song.theme_name, song.copyright, song.ccli_number, [topic.name for topic in song.topics]),
                         ('Blue', 'Public domain', '123', ['Harvest']))

    def test_authors_are_replaced(self):
        self.update(make_song(authors=['']))
        self.assertEqual([author.display_name for author in self.get_songs()[0].authors], ['Author Unknown'])
        self.update(make_song(version='bbbb2222', authors=['First', 'Second']))
        self.update(make_song(version='cccc3333', authors=['Second']))
        self.assertEqual([author.display_name for author in self.get_songs()[0].authors], ['Second'])

    def test_other_songs_are_not_changed(self):
        names = [None, '', 'Another name', 'From ReChorder', 'From ReChorder 2241a75b', 'My From ReChorder 1 aaaa1111']
        for name in names:
            self.manager.save_object(Song(title='Song', alternate_title=name, lyrics='', search_title='',
                                          search_lyrics=''))
        # and neither are temporary ones
        self.manager.save_object(Song(title='Song', alternate_title='From ReChorder 1 aaaa1111', lyrics='',
                                      search_title='', search_lyrics='', temporary=True))
        self.assertEqual(self.update(make_song()), [1, 0, 0, 0])
        self.assertEqual(self.update(make_song(version='bbbb2222')), [0, 1, 0, 0])
        songs = self.get_songs()
        self.assertEqual([song.alternate_title for song in songs],
                         names + ['From ReChorder 1 aaaa1111', 'From ReChorder 1 bbbb2222'])
        self.assertEqual({song.lyrics for song in songs[:-1]}, {''})

    def test_songs_deleted_from_either_side(self):
        self.update(make_song(1), make_song(2, title='Other'))
        self.assertEqual(self.update(make_song(1)), [0, 0, 1, 0])
        self.assertEqual(len(self.get_songs()), 2)

        # The next song will have the same ID in OpenLP, but it isn't from ReChorder
        self.manager.delete_object(Song, 2)
        self.manager.save_object(Song(title='Mine', lyrics='', search_title='', search_lyrics=''))
        self.assertEqual(self.get_songs()[1].id, 2)
        self.assertEqual(self.update(make_song(1), make_song(2, 'bbbb2222', 'Other')), [1, 0, 1, 0])
        self.assertEqual([song.title for song in self.get_songs()], ['Song', 'Mine', 'Other'])

    def test_broken_song_is_left_as_it_was(self):
        self.update(make_song(1), make_song(2))
        # OpenLP can't import songs without any verses
        self.assertEqual(self.update(make_song(1, 'bbbb2222', 'Broken', ['Nobody'], words=''), make_song(2, 'bbbb2222'),
                                     make_song(3, words='')), [0, 1, 0, 2])
        song, other = self.get_songs()
        self.assertEqual((song.title, song.alternate_title), ('Song', 'From ReChorder 1 aaaa1111'))
        self.assertEqual([author.display_name for author in song.authors], ['Someone'])
        self.assertEqual(other.alternate_title, 'From ReChorder 2 bbbb2222')
        self.assertEqual(self.manager.get_all_objects(Author, Author.display_name == 'Nobody'), [])

    def test_cancel(self):
        results, openlp_ids = update_songs(self.manager, [make_song(1), make_song(2), make_song(3)],
                                           lambda number: number < 1)
        self.assertEqual((len(results['added']), openlp_ids), (1, [1]))
        self.assertEqual(self.update(make_song(1), make_song(2), make_song(3)), [2, 0, 1, 0])

    def test_songs_in_set(self):
        self.update(make_song(1), make_song(2), make_song(3))
        # In a different order, with a song that's in there twice, and one that's failed and shouldn't be used
        songs = [make_song(4), make_song(3), make_song(2, 'bbbb2222'), make_song(1, 'bbbb2222', words=''), make_song(4)]
        results, openlp_ids = update_songs(self.manager, songs, lambda number: True)
        self.assertEqual([len(titles) for titles in results.values()], [1, 1, 2, 1])
        self.assertEqual(openlp_ids, [4, 3, 2, 4])
        self.assertEqual(len(self.get_songs()), 4)


@patch('rechorder.sync.get_proxy_settings', return_value=None)
class DownloadTests(SyncTestCase):
    LIBRARY = {'songs': [], 'without_lyrics': ['Instrumental'], 'failed': ['Broken']}

    def get(self, url='https://example.com', status=200, content=json.dumps(LIBRARY).encode(), function=get_library,
            args=()):
        response = requests.Response()
        response.status_code = status
        response._content = content
        with patch('rechorder.sync.requests.get', return_value=response) as get:
            reply = function(url, *args)
        return reply, get.call_args[0][0]

    def test_url(self, _):
        for url in ('https://example.com', ' https://example.com/ '):
            self.assertEqual(self.get(url), (self.LIBRARY, 'https://example.com/song/openlp'))
        self.assertEqual(self.get('localhost:8000')[1], 'http://localhost:8000/song/openlp')

    def test_sets(self, _):
        self.assertEqual(self.get(function=get_sets, content=b'{"sets": [{"id": 5}]}'),
                         ([{'id': 5}], 'https://example.com/set/openlp'))
        self.assertEqual(self.get(function=get_songs_in_set, args=[5]),
                         (self.LIBRARY, 'https://example.com/set/5/openlp-songs'))

    def test_errors(self, _):
        for kwargs, message in (
            ({'status': 404}, 'Couldn\'t find that'), ({'status': 500}, 'error 500'),
            ({'content': b'<html>'}, 'doesn\'t seem to be'), ({'content': b'[]'}, 'doesn\'t seem to be'),
        ):
            with self.subTest(**kwargs), self.assertRaisesRegex(DownloadError, message):
                self.get(**kwargs)
        # These don't use the network
        for url in ('http://', 'http://[', 'nonsense://example'):
            with self.subTest(url=url), self.assertRaisesRegex(DownloadError, 'Couldn\'t connect'):
                get_library(url)


if __name__ == '__main__':
    unittest.main()
