"""
Stops browsers from using old copies of the icons and scripts after an update. This is turned on by STORAGES in the
settings.
"""
from django.conf import settings
from django.contrib.staticfiles.storage import StaticFilesStorage

from functools import lru_cache

import hashlib
import os


@lru_cache(maxsize=1000)
def _get_version(path, modified_at):
    """ modified_at is only here so that this is worked out again if the file changes """
    with open(path, 'rb') as file:
        return hashlib.sha256(file.read()).hexdigest()[:8]


class VersionedStaticFilesStorage(StaticFilesStorage):
    """
    Adds a code for each file's contents to its address, e.g. icon.svg?v=1a2b3c4d, so that browsers download it again when
    it changes. Django's ManifestStaticFilesStorage does something similar, but needs collectstatic to be run.
    """
    def url(self, name):
        url = super().url(name)
        # STATIC_ROOT can be a relative path, which is only right if the site was started from its own folder
        for folder in (self.location, *settings.STATICFILES_DIRS):
            path = os.path.join(folder, name)
            try:
                return '{}?v={}'.format(url, _get_version(path, os.stat(path).st_mtime_ns))
            except OSError:
                pass
        # The page will still work without it
        return url
