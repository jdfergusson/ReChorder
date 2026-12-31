"""
Gets songs and sets from ReChorder, and copies the songs into OpenLP's song library. There's no user interface in here.
"""
import logging
import re

import requests

from openlp.core.common.httputils import get_proxy_settings
from openlp.plugins.songs.lib.db import Song
from openlp.plugins.songs.lib.openlyricsxml import OpenLyrics

log = logging.getLogger(__name__)

# Seconds to wait to connect, and then for ReChorder to reply
TIMEOUT = (10, 60)

# The alternate title that ReChorder gives to songs, which has the song's ID and version in it. This is how we know which
# songs came from ReChorder, and whether they've changed. It's stored in the song, rather than keeping a separate list of
# OpenLP's song IDs, as OpenLP can reuse the ID of a deleted song, and we mustn't overwrite someone's own song.
VERSION_NAME = re.compile(r'From ReChorder (\d+) [0-9a-f]+')


class DownloadError(Exception):
    """ The message is shown to the user """


def _get_lists(url, path, names):
    """
    Downloads something from ReChorder

    :param url: The address of ReChorder's home page
    :param path: The page to get
    :param names: The names of the lists that should be in the reply
    :return: {name: list, ...}
    """
    url = url.strip().rstrip('/')
    if '://' not in url:
        url = 'http://' + url
    try:
        response = requests.get(url + path, timeout=TIMEOUT, proxies=get_proxy_settings())
        response.raise_for_status()
    except requests.HTTPError as error:
        log.exception('ReChorder returned an error')
        if error.response.status_code == 404:
            raise DownloadError('Couldn\'t find that at {}. Check that the address is right, and that ReChorder is up to '
                                'date.'.format(url))
        raise DownloadError('ReChorder had a problem (error {}).'.format(error.response.status_code))
    except (requests.RequestException, ValueError):
        # Some invalid addresses give a ValueError
        log.exception('Could not connect to ReChorder')
        raise DownloadError('Couldn\'t connect to {}. Check that the address is right, and that you\'re connected to the '
                            'network.'.format(url))
    try:
        reply = response.json()
        return {name: list(reply[name]) for name in names}
    except (ValueError, KeyError, TypeError):
        log.exception('Unexpected reply from ReChorder')
        raise DownloadError('{} doesn\'t seem to be an up to date version of ReChorder. Check that the address is '
                            'right.'.format(url))


def get_library(url):
    """
    Downloads all of the songs

    :return: {'songs': [{'id', 'title', 'version_name', 'xml'}, ...], 'without_lyrics': [title, ...],
        'failed': [title, ...]}
    """
    return _get_lists(url, '/song/openlp', ('songs', 'without_lyrics', 'failed'))


def get_sets(url):
    """
    Downloads the list of public sets, with the newest first

    :return: [{'id', 'name', 'owner', 'created_at', 'song_count'}, ...]
    """
    return _get_lists(url, '/set/openlp', ('sets',))['sets']


def get_songs_in_set(url, set_id):
    """ Downloads the songs in one set, in order. This returns the same things as get_library. """
    return _get_lists(url, '/set/{}/openlp-songs'.format(set_id), ('songs', 'without_lyrics', 'failed'))


def _get_existing_songs(manager):
    """ The songs in OpenLP's library that came from ReChorder, as {ReChorder's song ID: song} """
    songs = {}
    for song in manager.get_all_objects(Song, Song.alternate_title.like('From ReChorder %'), Song.id):
        match = VERSION_NAME.fullmatch(song.alternate_title)
        # Temporary songs are ones from service files, that aren't in the library
        if match and not song.temporary:
            # If there's more than one, the others are clones, or were added by opening a service file. Use the oldest.
            songs.setdefault(int(match.group(1)), song)
    return songs


def _save_song(manager, xml, song=None):
    """
    Adds the song to the library, or updates it if it's already there. Updating it keeps everything that ReChorder doesn't
    have, such as the theme, topics and song books.
    """
    if song is None:
        song = OpenLyrics(manager).xml_to_song(xml)
    else:
        # OpenLP keeps the old title and authors unless they're removed first
        song.title = ''
        song.authors_songs.clear()
        manager.session.flush()
        OpenLyrics(manager).xml_to_song(xml, update_song_id=song.id)
    # This works out where the song goes in the list
    song.init_on_load()
    return song


def update_songs(manager, songs, on_progress):
    """
    Adds any new songs to OpenLP's library, and updates any that have changed in ReChorder. Anything else is left alone,
    including songs that have been deleted from ReChorder.

    :param manager: The song database manager
    :param songs: The songs from get_library or get_songs_in_set. The same song can be in a set more than once.
    :param on_progress: Called with the number of songs that have been done. Return False to stop.
    :return: {'added': [title, ...], 'updated': [...], 'unchanged': [...], 'failed': [...]}, and a list of the IDs in
        OpenLP of the songs that are now up to date, in the same order as the songs
    """
    results = {'added': [], 'updated': [], 'unchanged': [], 'failed': []}
    openlp_ids = []
    existing_songs = _get_existing_songs(manager)
    for index, song in enumerate(songs):
        if not on_progress(index):
            break
        existing_song = existing_songs.get(song['id'])
        try:
            if existing_song is None:
                existing_songs[song['id']] = existing_song = _save_song(manager, song['xml'])
                result = 'added'
            elif existing_song.alternate_title != song['version_name']:
                _save_song(manager, song['xml'], existing_song)
                result = 'updated'
            else:
                result = 'unchanged'
            openlp_ids.append(existing_song.id)
        except Exception:
            # Put the song back to how it was, and carry on with the others
            log.exception('Could not save song {} from ReChorder'.format(song['id']))
            manager.session.rollback()
            result = 'failed'
        results[result].append(song['title'])
    return results, openlp_ids
