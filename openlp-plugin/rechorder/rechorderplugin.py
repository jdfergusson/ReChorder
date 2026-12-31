"""
OpenLP plugin to download songs from ReChorder. OpenLP looks for a file with a name ending in "plugin.py", and makes one
of any Plugin classes in it.
"""
import logging
from pathlib import Path

from openlp.core.common.enum import PluginStatus
from openlp.core.common.registry import Registry
from openlp.core.lib.plugin import Plugin, StringContent
from openlp.core.lib.ui import create_action
from openlp.core.state import State
from openlp.core.ui.icons import UiIcons

from .download import SetDownload, SongDownload
from .settingstab import RechorderTab

log = logging.getLogger(__name__)


def _get_default_url():
    """ When the plugin's downloaded from ReChorder, it comes with a file with that ReChorder's address in it """
    try:
        return (Path(__file__).parent / 'address.txt').read_text(encoding='utf-8').strip()
    except (OSError, ValueError):
        return ''


DEFAULT_SETTINGS = {
    # Someone's had to install this themselves, so they won't expect to need to turn it on as well
    'rechorder/status': PluginStatus.Active,
    'rechorder/url': _get_default_url(),
}


# OpenLP works out the plugin's name in its registry from this. With a capital C, it'd be "re_chorder_plugin".
class RechorderPlugin(Plugin):
    def __init__(self):
        super().__init__('rechorder', settings_tab_class=RechorderTab, version='1.2')
        self.weight = -1
        self.icon_path = UiIcons().download
        self.icon = self.icon_path
        self.settings.extend_default_settings(DEFAULT_SETTINGS)
        State().add_service(self.name, self.weight, is_plugin=True)
        State().update_pre_conditions(self.name, self.check_pre_conditions())

    @staticmethod
    def about():
        return ('<strong>ReChorder Plugin</strong><br />This downloads songs from ReChorder, keeps them up to date, and '
                'adds sets to the service.')

    def set_plugin_text_strings(self):
        self.text_strings[StringContent.Name] = {'singular': 'ReChorder', 'plural': 'ReChorder'}
        self.text_strings[StringContent.VisibleName] = {'title': 'ReChorder'}

    def add_tools_menu_item(self, tools_menu):
        self.download_action = create_action(
            tools_menu, 'rechorder_download',
            text='Download Songs from ReChorder',
            icon=self.icon,
            statustip='Add new songs from ReChorder, and update any that have changed.',
            visible=False,
            triggers=self.on_download_triggered)
        tools_menu.addAction(self.download_action)
        self.add_set_action = create_action(
            tools_menu, 'rechorder_add_set',
            text='Add Set from ReChorder to Service',
            icon=self.icon,
            statustip='Choose a set from ReChorder, and add its songs to the end of the current service.',
            visible=False,
            triggers=self.on_add_set_triggered)
        tools_menu.addAction(self.add_set_action)

    def initialise(self):
        super().initialise()
        self.download_action.setVisible(True)
        self.add_set_action.setVisible(True)

    def finalise(self):
        self.download_action.setVisible(False)
        self.add_set_action.setVisible(False)
        super().finalise()

    def on_download_triggered(self):
        self._start(SongDownload)

    def on_add_set_triggered(self):
        self._start(SetDownload)

    def _start(self, download_class):
        url = self.settings.value('rechorder/url')
        if url:
            download_class(url, self.main_window).start()
        else:
            Registry().get('settings_form').exec(self.get_visible_name())
