"""
The window for choosing a set.
"""
from datetime import datetime

from PyQt5 import QtCore, QtWidgets


def _format_date(text):
    """ The date in the computer's time zone and format """
    date = datetime.fromisoformat(text).astimezone().date()
    return QtCore.QLocale().toString(QtCore.QDate(date.year, date.month, date.day), QtCore.QLocale.ShortFormat)


class SetDialog(QtWidgets.QDialog):
    def __init__(self, sets, parent):
        """
        :param sets: The sets from get_sets
        """
        super().__init__(parent, QtCore.Qt.WindowTitleHint | QtCore.Qt.WindowCloseButtonHint)
        self.setWindowTitle('Add Set from ReChorder')
        self.resize(600, 400)
        layout = QtWidgets.QVBoxLayout(self)

        self.search_edit = QtWidgets.QLineEdit(self)
        self.search_edit.setPlaceholderText('Search for a set or person')
        self.search_edit.setClearButtonEnabled(True)
        layout.addWidget(self.search_edit)

        self.set_list = QtWidgets.QTreeWidget(self)
        self.set_list.setHeaderLabels(['Set', 'Songs', 'Created', 'By'])
        self.set_list.setRootIsDecorated(False)
        self.set_list.setAllColumnsShowFocus(True)
        self.set_list.setAlternatingRowColors(True)
        for this_set in sets:
            item = QtWidgets.QTreeWidgetItem(self.set_list, [
                this_set['name'], str(this_set['song_count']), _format_date(this_set['created_at']), this_set['owner']])
            item.setData(0, QtCore.Qt.UserRole, this_set['id'])
        header = self.set_list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.set_list)

        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel, self)
        self.add_button = self.buttons.addButton('Add to Service', QtWidgets.QDialogButtonBox.AcceptRole)
        self.add_button.setDefault(True)
        layout.addWidget(self.buttons)

        self.search_edit.textChanged.connect(self.on_search)
        self.set_list.itemSelectionChanged.connect(self.on_selection_changed)
        self.set_list.itemDoubleClicked.connect(self.accept)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        # They're most likely to want the newest one
        self.set_list.setCurrentItem(self.set_list.topLevelItem(0))
        self.on_selection_changed()

    def get_set_id(self):
        """ The chosen set, or None """
        items = self.set_list.selectedItems()
        return items[0].data(0, QtCore.Qt.UserRole) if items else None

    def on_selection_changed(self):
        self.add_button.setEnabled(self.get_set_id() is not None)

    def on_search(self, text):
        """ Hides any sets that don't match, and chooses the first one that does """
        text = text.strip().lower()
        first = None
        for index in range(self.set_list.topLevelItemCount()):
            item = self.set_list.topLevelItem(index)
            matches = text in item.text(0).lower() or text in item.text(3).lower()
            item.setHidden(not matches)
            if matches and first is None:
                first = item
        # Otherwise, a hidden set could still be chosen
        self.set_list.clearSelection()
        if first is not None:
            self.set_list.setCurrentItem(first)
