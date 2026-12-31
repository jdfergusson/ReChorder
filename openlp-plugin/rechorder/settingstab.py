"""
The plugin's page in OpenLP's settings.
"""
from PyQt5 import QtCore, QtWidgets

from openlp.core.lib.settingstab import SettingsTab

from .download import SongDownload


class RechorderTab(SettingsTab):
    def setup_ui(self):
        self.setObjectName('RechorderTab')
        self.tab_layout = QtWidgets.QVBoxLayout(self)
        self.tab_layout.setAlignment(QtCore.Qt.AlignTop)
        self.group_box = QtWidgets.QGroupBox(self)
        self.tab_layout.addWidget(self.group_box)
        self.form_layout = QtWidgets.QFormLayout(self.group_box)
        self.form_layout.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.url_label = QtWidgets.QLabel(self.group_box)
        self.url_edit = QtWidgets.QLineEdit(self.group_box)
        self.form_layout.addRow(self.url_label, self.url_edit)
        self.download_button = QtWidgets.QPushButton(self.group_box)
        self.form_layout.addRow('', self.download_button)
        self.help_label = QtWidgets.QLabel(self.group_box)
        self.help_label.setWordWrap(True)
        self.form_layout.addRow(self.help_label)

        self.url_edit.textChanged.connect(self.on_url_changed)
        self.download_button.clicked.connect(self.on_download_clicked)

    def retranslate_ui(self):
        self.group_box.setTitle('Songs')
        self.url_label.setText('ReChorder address:')
        self.url_edit.setPlaceholderText('e.g. https://rechorder.example.com')
        self.download_button.setText('Download Songs')
        self.help_label.setText(
            'This adds any new songs from ReChorder, and updates any that have changed since the last download. Changes '
            'made in OpenLP to the words, title or authors of a song are replaced when it\'s updated. Songs that didn\'t '
            'come from ReChorder aren\'t changed.')

    def resizeEvent(self, event=None):
        # OpenLP's version of this is for tabs with two columns
        QtWidgets.QWidget.resizeEvent(self, event)

    def load(self):
        self.url_edit.setText(self.settings.value('rechorder/url'))
        self.on_url_changed()

    def save(self):
        self.settings.setValue('rechorder/url', self.url_edit.text().strip())

    def on_url_changed(self):
        self.download_button.setEnabled(bool(self.url_edit.text().strip()))

    def on_download_clicked(self):
        self.save()
        SongDownload(self.settings.value('rechorder/url'), self.window()).start()
