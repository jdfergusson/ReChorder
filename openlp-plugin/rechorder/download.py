"""
What happens when someone presses one of the buttons, including showing them how it's going.
"""
import itertools
import logging

from PyQt5 import QtCore, QtWidgets

from openlp.core.common.registry import Registry
from openlp.core.threading import ThreadWorker, run_thread

from .setdialog import SetDialog
from .sync import DownloadError, get_library, get_sets, get_songs_in_set, update_songs

log = logging.getLogger(__name__)

TITLE = 'ReChorder'
# How many titles to list if some songs couldn't be downloaded
MAX_TITLES = 10

# If a download's cancelled, its thread carries on until it's got a reply, so each one needs its own name
thread_numbers = itertools.count()


class DownloadWorker(ThreadWorker):
    """ Gets something from ReChorder in the background, so that OpenLP doesn't freeze if the network's slow """
    downloaded = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)

    def __init__(self, function, *args):
        super().__init__()
        self.function = function
        self.args = args

    def start(self):
        try:
            self.downloaded.emit(self.function(*self.args))
        except DownloadError as error:
            self.failed.emit(str(error))
        except Exception:
            log.exception('Could not download from ReChorder')
            self.failed.emit('Something went wrong. There are more details in OpenLP\'s log file.')
        self.quit.emit()


class Download(QtCore.QObject):
    """
    Something that needs to download from ReChorder, from start to finish. It deletes itself when it's done.

    This has to be a QObject for the worker's signals to run in the main thread, which is the only one that can use the
    song library.
    """
    def __init__(self, url, parent):
        """
        :param url: The address of ReChorder's home page
        :param parent: The window to show everything in front of
        """
        super().__init__(parent)
        self.window = parent
        self.url = url
        self.progress = None
        self.next_step = None

    def _download(self, message, next_step, function, *args):
        """
        Downloads something, while showing the progress window

        :param message: What to say in the progress window
        :param next_step: Called with what was downloaded, unless it failed or was cancelled. It has to call
            _close_progress.
        :param function: What to call in the background, with the url and args
        """
        self.progress = QtWidgets.QProgressDialog(message, 'Cancel', 0, 0, self.window)
        self.progress.setWindowTitle(TITLE)
        self.progress.setWindowModality(QtCore.Qt.WindowModal)
        self.progress.setMinimumDuration(0)
        self.progress.setAutoClose(False)
        self.progress.setAutoReset(False)
        self.progress.show()

        self.next_step = next_step
        worker = DownloadWorker(function, self.url, *args)
        worker.downloaded.connect(self.on_downloaded)
        worker.failed.connect(self.on_failed)
        run_thread(worker, 'rechorder_download_{}'.format(next(thread_numbers)))

    @QtCore.pyqtSlot(str)
    def on_failed(self, message):
        if not self._close_progress():
            QtWidgets.QMessageBox.critical(self.window, TITLE, message)
        self.deleteLater()

    @QtCore.pyqtSlot(object)
    def on_downloaded(self, reply):
        if self.progress.wasCanceled():
            self._close_progress()
            self.deleteLater()
        else:
            self.next_step(reply)

    def _close_progress(self):
        """ Returns whether it was cancelled """
        cancelled = self.progress.wasCanceled()
        self.progress.close()
        self.progress.deleteLater()
        return cancelled

    def _update_songs(self, songs):
        """
        Copies the songs into OpenLP's library, and closes the progress window

        :return: The same as update_songs, and whether it was cancelled. This is None if it failed, and the user's been
            told about that.
        """
        self.progress.setLabelText('Updating songs...')
        self.progress.setMaximum(len(songs))
        try:
            results, openlp_ids = update_songs(Registry().get('songs_manager'), songs, self._on_progress)
        except Exception:
            log.exception('Could not update the songs from ReChorder')
            self._close_progress()
            QtWidgets.QMessageBox.critical(
                self.window, TITLE, 'Couldn\'t update the songs. There are more details in OpenLP\'s log file.')
            return None
        cancelled = self._close_progress()
        if results['added'] or results['updated']:
            Registry().execute('songs_load_list')
        return results, openlp_ids, cancelled

    def _on_progress(self, number):
        self.progress.setValue(number)
        # So that the cancel button works
        QtWidgets.QApplication.processEvents()
        return not self.progress.wasCanceled()


def _list_titles(heading, titles):
    """ Part of a message, which is empty if there aren't any titles """
    if not titles:
        return []
    lines = [heading, *titles[:MAX_TITLES]]
    if len(titles) > MAX_TITLES:
        lines.append('and {} more'.format(len(titles) - MAX_TITLES))
    return ['\n'.join(lines)]


class SongDownload(Download):
    """ Updates OpenLP's library with all of the songs """
    def start(self):
        self._download('Downloading songs from ReChorder...', self._on_songs, get_library)

    def _on_songs(self, library):
        updated = self._update_songs(library['songs'])
        if updated is not None:
            self._show_results(library, *updated)
        self.deleteLater()

    def _show_results(self, library, results, openlp_ids, cancelled):
        message = '{} added, {} updated and {} already up to date.'.format(
            *(len(results[name]) for name in ('added', 'updated', 'unchanged')))
        if cancelled:
            message = 'Stopped before all of the songs were done. ' + message
        failed = _list_titles('These songs couldn\'t be downloaded:', library['failed'] + results['failed'])
        show = QtWidgets.QMessageBox.warning if failed else QtWidgets.QMessageBox.information
        show(self.window, TITLE, '\n\n'.join([message, *failed]))


class SetDownload(Download):
    """ Asks the user to choose a set, and adds its songs to the end of the current service """
    def start(self):
        if not Registry().get('songs_plugin').is_active():
            QtWidgets.QMessageBox.warning(
                self.window, TITLE, 'OpenLP\'s Songs plugin needs to be turned on first. It\'s in Manage Plugins, in the '
                                    'Settings menu.')
            self.deleteLater()
            return
        self._download('Getting the list of sets from ReChorder...', self._on_sets, get_sets)

    def _on_sets(self, sets):
        self._close_progress()
        if not sets:
            QtWidgets.QMessageBox.information(self.window, TITLE, 'There aren\'t any public sets in ReChorder.')
            self.deleteLater()
            return
        dialog = SetDialog(sets, self.window)
        set_id = dialog.get_set_id() if dialog.exec() == QtWidgets.QDialog.Accepted else None
        dialog.deleteLater()
        if set_id is None:
            self.deleteLater()
            return
        self._download('Downloading the set from ReChorder...', self._on_songs, get_songs_in_set, set_id)

    def _on_songs(self, library):
        updated = self._update_songs(library['songs'])
        if updated is not None:
            results, openlp_ids, cancelled = updated
            # Some of the songs may have been updated, but part of a set isn't any use
            if not cancelled:
                self._add_to_service(openlp_ids)
                self._show_problems(library, results, openlp_ids)
        self.deleteLater()

    @staticmethod
    def _add_to_service(openlp_ids):
        media_item = Registry().get('songs_plugin').media_item
        for openlp_id in openlp_ids:
            # This is what's in OpenLP's own list of songs
            item = QtWidgets.QListWidgetItem()
            item.setData(QtCore.Qt.UserRole, openlp_id)
            media_item.add_to_service(item)

    def _show_problems(self, library, results, openlp_ids):
        """ They can see the songs in the service, so only say something if there are any missing """
        parts = _list_titles('These songs don\'t have any words, so they haven\'t been added:', library['without_lyrics'])
        parts += _list_titles('These songs couldn\'t be downloaded, so they haven\'t been added:',
                              library['failed'] + results['failed'])
        if not parts and not openlp_ids:
            parts = ['There aren\'t any songs in this set.']
        if parts:
            QtWidgets.QMessageBox.warning(self.window, TITLE, '\n\n'.join(parts))
