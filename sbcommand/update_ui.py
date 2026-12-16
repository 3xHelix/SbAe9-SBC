# SPDX-License-Identifier: GPL-2.0-only
"""The "new version" window: what's new, the driver it pairs with, and
Update now / Skip this version / Later."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPushButton, QTextBrowser, QVBoxLayout

from . import __version__, updates
from . import card as C
from .pages import Banner
from .widgets import label


def kind_hint(kind):
    """How a copy that Update can't replace is updated."""
    if kind == "git":
        return "This copy runs from a git clone: update it with git pull, then ./install.sh."
    if kind == "other":
        return "This copy wasn't installed by install.sh: update it the way you installed it."
    return ""


def sign_hint(release):
    """Why a copy install.sh made can't take this release with Update now, or ""."""
    if not release.installable:
        return ("This release isn't signed with the release key, so Update now can't install it. "
                "Get it from the Release page.")
    if not updates.has_release_key():
        return ("This copy has no release key to check updates with. "
                "Get this one from the Release page.")
    return ""


class UpdateDialog(QDialog):
    def __init__(self, ctx, release, parent=None, kind=None):
        super().__init__(parent)
        self.ctx = ctx
        self.release = release
        self.kind = kind or updates.install_kind()
        self._done = False
        self._mine = False      # this window started the install
        self.setWindowTitle("A new version is out")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        v.setSpacing(10)
        v.addWidget(label(f"Sound Blaster Command {release.version} is out. "
                          f"You have {__version__}.", "sectionTitle", wrap=True))
        loaded = C.installed_driver_version()
        self.driver_note = None
        if release.driver:
            v.addWidget(label(f"It pairs with driver SbAe9-Drv v{release.driver}.", "muted", wrap=True))
            if release.driver_behind(loaded):
                self.driver_note = Banner(
                    f"The driver loaded now is {loaded}, older than v{release.driver}: update the "
                    "driver too, or some of this version's settings won't show.", warn=True)
                v.addWidget(self.driver_note)
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(release.notes or "No release notes.")
        notes.setMinimumHeight(240)
        v.addWidget(notes, 1)
        hint = kind_hint(self.kind) or (sign_hint(release) if self.kind == "user" else "")
        if hint:
            v.addWidget(label(hint, "hint", wrap=True))
        self.status = label("", "muted", wrap=True)
        self.status.hide()
        v.addWidget(self.status)

        row = QHBoxLayout()
        self.page_btn = QPushButton("Release page")
        self.page_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(release.page)))
        row.addWidget(self.page_btn)
        row.addStretch()
        self.skip_btn = QPushButton("Skip this version")
        self.skip_btn.setToolTip("No reminder for this version; the next one shows again")
        self.skip_btn.clicked.connect(self._skip)
        row.addWidget(self.skip_btn)
        self.later_btn = QPushButton("Later")
        self.later_btn.clicked.connect(self.reject)
        row.addWidget(self.later_btn)
        self.update_btn = QPushButton("Update now")
        self.update_btn.setObjectName("accentButton")
        self.update_btn.setToolTip("Downloads the release, checks its checksum and its signature "
                                   "(the release key), and installs it for you, as install.sh does "
                                   "(no password)")
        self.update_btn.clicked.connect(self._update)
        self.update_btn.setVisible(self.kind == "user" and not sign_hint(release))
        row.addWidget(self.update_btn)
        v.addLayout(row)
        ctx.updates.installed.connect(self._installed)

    def _skip(self):
        self.ctx.updates.skip(self.release.version)
        self.reject()

    def _update(self):
        if self._done:
            self.ctx.restart_requested.emit()
            return
        if self.ctx.updates.installing:
            self._say("Another update is installing. Try again when it's done.")
            return
        self._mine = True
        self._say("Downloading and installing…")
        for b in (self.update_btn, self.skip_btn, self.later_btn):
            b.setEnabled(False)
        self.ctx.updates.install(self.release)

    def _installed(self, ok, message):
        if not self._mine:          # another window's install
            return
        self._mine = False
        for b in (self.update_btn, self.skip_btn, self.later_btn):
            b.setEnabled(True)
        if ok:
            self._done = True
            self._say(f"Updated to {self.release.version}. Restart the app to use it.")
            self.update_btn.setText("Restart now")
            self.skip_btn.hide()
        else:
            self._say(message)
            self.update_btn.setText("Try again")

    def _say(self, text):
        self.status.setText(text)
        self.status.show()

    def reject(self):
        if not self.ctx.updates.installing:      # not mid-install
            super().reject()
