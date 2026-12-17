"""QGIS export feedback with a shortcut to the resulting folder."""

from qgis.core import Qgis
from qgis.gui import QgsMessageBarItem
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import QPushButton


def show_export_notice(bar, message, folder, level=Qgis.MessageLevel.Success):
    folder = folder.resolve()
    duration = 0 if level == Qgis.MessageLevel.Warning else 15
    notice = QgsMessageBarItem(message, level, duration, bar)
    button = QPushButton("打开成果目录", notice)
    button.setToolTip(str(folder))
    button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
    notice.setWidget(button)
    bar.pushItem(notice)
