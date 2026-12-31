"""
Makes service files for OpenLP 3, the projection software, and the list of songs for our OpenLP plugin. Also makes the
download of the plugin itself.

A service file is a zip with a JSON file in it. There isn't a specification for them, so this is based on what OpenLP's
code does when it opens one: load_file in servicemanager.py, set_from_service in serviceitem.py, and service_load in the
songs plugin's mediaitem.py.
"""
from django.conf import settings

from pathlib import Path
from xml.etree import ElementTree

import hashlib
import json
import logging
import re
import zipfile

logger = logging.getLogger(__name__)

PLUGIN_FOLDER = Path(settings.BASE_DIR).parent / 'openlp-plugin' / 'rechorder'

OPENLYRICS = '{http://openlyrics.info/namespace/2009/song}'

# The version of the file format, rather than of OpenLP
SERVICE_FILE_VERSION = 3
TEXT_ITEM = 1
# From ItemCapabilities in OpenLP: CanEdit, CanPreview, CanLoop, OnLoadUpdate, AddIfNewItem, CanSoftBreak and
# HasMetaData, which are what it gives to its own songs. OnLoadUpdate is what makes it look for the song in its library.
SONG_CAPABILITIES = [2, 1, 5, 8, 9, 13, 22]

# The types of section that OpenLP has. It imports any others as "other", which is "o".
OPENLP_SECTIONS = 'vcbpieo'
OPTIONAL_BREAK = '[---]'


def _get_version_name(song):
    """
    An alternate title for the song, which is different for each version of it.

    OpenLP uses the song in its library if the titles and authors match, even if the words are different. It includes the
    alternate title in that, so this makes sure it only uses exactly the same version of the song, and imports it if it
    doesn't have it. The alternate title isn't normally shown on the screen, unlike the title.

    Our OpenLP plugin reads the song's ID and version out of this (see VERSION_NAME in openlp-plugin/rechorder/sync.py),
    so they both need changing together.
    """
    return 'From ReChorder {} {}'.format(song.pk, hashlib.sha256(song.to_xml().encode()).hexdigest()[:8])


def _get_openlp_xml(song, version_name):
    """ The song in the form that OpenLP imports """
    # OpenLP removes the first 38 characters if there's an XML declaration, but ours is shorter than that, so leave it out
    return re.sub(r'^<\?xml.*?\?>\s*', '', song.to_xml(alternate_title=version_name))


def _get_search_title(*titles):
    """ The title and alternate title in the form that OpenLP uses to look for the song in its library """
    titles = [re.sub(r"['`’ʻ′]", '', title.rstrip()) for title in titles]
    return '@'.join(re.sub(r'[\W_]+', ' ', title).lower() for title in titles)


def _get_verses(song_xml):
    """ The text of each section, as {section ID: text}, in the form that OpenLP would import it """
    verses = {}
    for verse in song_xml.iter(OPENLYRICS + 'verse'):
        lines = []
        for line in verse.iter(OPENLYRICS + 'lines'):
            lines.append(line.text)
            if line.get('break') is not None:
                lines.append(OPTIONAL_BREAK)
        # A section can be split into several parts with the same ID
        name = verse.get('name')
        verses[name] = '\n'.join(([verses[name]] if name in verses else []) + lines)
    return verses


def _get_verse_tag(name):
    """ What OpenLP calls a section, e.g. C1 for c """
    section, number = name[0], name[1:]
    return '{}{}'.format(section if section in OPENLP_SECTIONS else 'o', number or '1').upper()


def _get_song_item(song):
    """ Returns the song as an item in a service, or None if it has no lyrics """
    version_name = _get_version_name(song)
    xml = _get_openlp_xml(song, version_name)

    verses = _get_verses(ElementTree.fromstring(xml))
    if not verses:
        # OpenLP can't import these, and fails to open the whole file
        return None

    # If the verse order doesn't match any of the sections, show each of them once
    order = [name for name in song.verse_order.split() if name in verses] or list(verses)

    authors = ', '.join(song.authors)
    return {'serviceitem': {
        'header': {
            'name': 'songs',
            'plugin': 'songs',
            'from_plugin': False,
            'type': TEXT_ITEM,
            'capabilities': SONG_CAPABILITIES,
            'title': song.title,
            # OpenLP replaces the footer and audit with its own
            'footer': [song.title, authors],
            'audit': [song.title, song.authors, '', str(song.ccli_number or '')],
            'notes': '',
            # Use whichever theme is set up in OpenLP
            'theme': None,
            'theme_overwritten': False,
            'search': '',
            # OpenLP uses its own copy of the song if these match. It uses "Author Unknown" for songs without any.
            'data': {
                'title': _get_search_title(song.title, version_name),
                'authors': authors or 'Author Unknown',
            },
            # Otherwise, it imports this
            'xml_version': xml,
        },
        # OpenLP doesn't work these out from the song when it opens the file, so without them there'd be nothing to show
        'data': [
            {'title': verses[name][:30].split('\n')[0], 'raw_slide': verses[name], 'verseTag': _get_verse_tag(name)}
            for name in order
        ],
    }}


def get_library(songs):
    """
    Everything that our OpenLP plugin needs to copy the songs into OpenLP. OpenLP can't import songs without lyrics, so
    there are only titles for those.
    """
    library = {'songs': [], 'without_lyrics': [], 'failed': []}
    for song in songs:
        try:
            version_name = _get_version_name(song)
            xml = _get_openlp_xml(song, version_name)
            if _get_verses(ElementTree.fromstring(xml)):
                library['songs'].append({'id': song.pk, 'title': song.title, 'version_name': version_name, 'xml': xml})
            else:
                library['without_lyrics'].append(song.title)
        except Exception:
            # One broken song shouldn't stop all of the others from being downloaded
            logger.exception('Could not export song %s', song.pk)
            library['failed'].append(song.title)
    return library


def write_service(songs, file):
    """
    Writes an OpenLP service file with the songs in it. Songs without lyrics are left out.

    :param songs: The songs, in order
    :param file: File-like object to write to
    """
    items = [{'openlp_core': {
        'lite-service': False,
        'service-theme': None,
        'openlp-servicefile-version': SERVICE_FILE_VERSION,
    }}]
    items += [item for item in map(_get_song_item, songs) if item is not None]

    with zipfile.ZipFile(file, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr('service_data.osj', json.dumps(items))


def has_plugin():
    """ Whether we've got our OpenLP plugin, as it's outside the website's folder so might not have been deployed """
    return (PLUGIN_FOLDER / 'rechorderplugin.py').is_file()


def write_plugin(address, file):
    """
    Writes a zip of our OpenLP plugin. The folders are the ones that OpenLP looks in, so that it only needs copying into
    OpenLP's data folder.

    :param address: The address of our home page, which the plugin starts off set to
    :param file: File-like object to write to
    """
    folder = 'contrib/plugins/rechorder/'
    with zipfile.ZipFile(file, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for path in sorted(PLUGIN_FOLDER.glob('*.py')):
            zip_file.writestr(folder + path.name, path.read_bytes())
        # Read by _get_default_url in rechorderplugin.py
        zip_file.writestr(folder + 'address.txt', address)
