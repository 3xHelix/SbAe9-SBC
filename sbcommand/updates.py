# SPDX-License-Identifier: GPL-2.0-only
"""New versions of the app: asks GitHub for the latest release (stable only:
GitHub's releases/latest leaves out pre-releases and drafts) and compares it
with the version running. Only when the user said yes ("update_check" in the
settings); otherwise the app never goes online.

An update downloads the release's tarball and its .sha256, checks one
against the other, unpacks it in the cache folder and runs its install.sh,
the same per-user install as a manual one (no password). Any failure before
install.sh swaps the copy leaves the installed app as it was."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request

from PySide6.QtCore import QObject, QTimer, Signal

from sbae9kit.ae9 import version_tuple

from . import __version__, config

REPO = "3xHelix/SbAe9-SBC"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
USER_AGENT = "SbAe9-SBC-update-check"    # generic: nothing about the user
DAY = 24 * 3600
MAX_DOWNLOAD = 50 * 1024 * 1024
TIMEOUT = 20

# Release signing: each release's tarball has a .sig made with the release key
# (ssh-keygen -Y sign -n SIGN_NAMESPACE). Its public half ships with the app in
# release_signers (ssh-keygen's allowed_signers format), and Update now
# installs nothing whose signature doesn't check against it.
SIGN_NAMESPACE = "sbae9-sbc-release"
SIGNER = "sbae9-sbc-release"
SIGNERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "release_signers")

# where the app runs from: the installed copy, a git clone, or anything else
APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_INSTALL = os.path.expanduser("~/.local/share/sbae9-sbc")


class UpdateError(Exception):
    """A check or an update that failed; the message is for the user."""


class Release:
    """The latest release, from GitHub's answer."""

    def __init__(self, version, notes, page, tarball_url, sha_url, sig_url=None):
        self.version = version
        self.notes = notes
        self.page = page
        self.tarball_url = tarball_url
        self.sha_url = sha_url
        self.sig_url = sig_url

    @property
    def installable(self):
        """Has everything Update now needs: the tarball, its checksum and its signature."""
        return bool(self.tarball_url and self.sha_url and self.sig_url)

    @property
    def driver(self):
        """The driver version it pairs with ("Pairs with SbAe9-Drv v0.14.1"
        in the notes), or None."""
        m = re.search(r"Pairs with\s+\[?SbAe9-Drv\s+v?(\d+(?:\.\d+)+)", self.notes or "")
        return m.group(1) if m else None

    def newer(self, than=__version__):
        return version_tuple(self.version) > version_tuple(than)

    def driver_behind(self, loaded):
        """The loaded driver is older than the one this release pairs with."""
        want = version_tuple(self.driver or "")
        have = version_tuple(loaded or "")
        return bool(want and have and have < want)


def parse_release(data):
    """A Release from the API's JSON; UpdateError when it isn't one we take."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        raise UpdateError("GitHub gave no stable release.")
    tag = str(data.get("tag_name") or "").strip()
    if not re.fullmatch(r"v?\d+\.\d+\.\d+", tag):
        # a plain x.y.z only: "v0.27.0-rc1" would read as 0.27.0, and the real
        # 0.27.0 would then never look newer
        raise UpdateError(f"The latest release's tag ({tag or 'none'}) isn't a version.")
    version = tag.lstrip("v")
    want = f"SbAe9-SBC-{version}.tar.gz"
    urls = {a.get("name"): a.get("browser_download_url") for a in data.get("assets") or []
            if isinstance(a, dict)}
    tarball, sha, sig = urls.get(want), urls.get(want + ".sha256"), urls.get(want + ".sig")
    for u in (tarball, sha, sig):
        if u is not None and not str(u).startswith(DOWNLOAD_PREFIX):
            tarball = sha = sig = None    # only this repo's own downloads
    return Release(version, str(data.get("body") or ""), str(data.get("html_url") or RELEASES_PAGE),
                   tarball, sha, sig)


def _get(url, limit=MAX_DOWNLOAD, accept=None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    if accept:
        req.add_header("Accept", accept)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            body = r.read(limit + 1)
    except OSError as e:          # URLError, timeouts, refused connections
        raise UpdateError(f"Couldn't reach GitHub ({getattr(e, 'reason', e)}).") from e
    if len(body) > limit:
        raise UpdateError("The download is larger than expected.")
    return body


def fetch_latest():
    """The latest stable release, from GitHub."""
    try:
        data = json.loads(_get(LATEST_URL, 2 * 1024 * 1024, "application/vnd.github+json"))
    except ValueError as e:
        raise UpdateError("GitHub's answer couldn't be read.") from e
    return parse_release(data)


def install_kind(root=APP_ROOT):
    """"user": the copy install.sh makes (Update can replace it); "git": run
    from a clone (update with git pull); "other": a distro package or a copy
    put somewhere else (update it the way it was installed)."""
    if os.path.isdir(os.path.join(root, ".git")):
        return "git"
    if os.path.realpath(root) == os.path.realpath(USER_INSTALL):
        return "user"
    return "other"


def _unpack(tar_path, dest):
    with tarfile.open(tar_path) as t:
        if hasattr(tarfile, "data_filter"):
            t.extractall(dest, filter="data")    # no links out, no absolute paths
        else:                                    # Python before 3.12 (and 3.11.4)
            for m in t.getmembers():
                p = os.path.normpath(m.name)
                if p.startswith(("/", "..")) or m.issym() or m.islnk() or m.isdev():
                    raise UpdateError("The download has unexpected files in it.")
            t.extractall(dest)
    tops = [d for d in os.listdir(dest) if os.path.isdir(os.path.join(dest, d))]
    if len(tops) != 1:
        raise UpdateError("The download isn't laid out as a release.")
    return os.path.join(dest, tops[0])


def _version_in(top):
    try:
        with open(os.path.join(top, "sbcommand", "__init__.py")) as f:
            m = re.search(r'__version__ = "([^"]+)"', f.read())
    except OSError:
        m = None
    return m.group(1) if m else None


def sweep(work_dir=None, older=DAY, now=None):
    """Remove update-* folders an install left behind (the app quit during
    it): only ones older than `older` seconds, so a running install is kept.
    Symlinks are left alone."""
    base = work_dir or config.cache_dir()
    now = now or time.time()
    try:
        names = os.listdir(base)
    except OSError:
        return
    for n in names:
        p = os.path.join(base, n)
        if not n.startswith("update-") or os.path.islink(p) or not os.path.isdir(p):
            continue
        try:
            if now - os.path.getmtime(p) >= older:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass


def has_release_key(signers=None):
    """This copy ships the release key (a key line in release_signers)."""
    try:
        with open(signers or SIGNERS_FILE) as f:
            return any(ln.strip() and not ln.lstrip().startswith("#") for ln in f)
    except OSError:
        return False


def verify_signature(path, sig_path, run, signers=None):
    """UpdateError unless `sig_path` is the release key's signature of `path`."""
    signers = signers or SIGNERS_FILE
    if not has_release_key(signers):
        raise UpdateError("This copy of the app has no release key to check updates with. "
                          "Update from the Release page instead.")
    exe = shutil.which("ssh-keygen")
    if not exe:
        raise UpdateError("Checking the release's signature needs ssh-keygen (OpenSSH, e.g. the "
                          "openssh or openssh-clients package). Install it, or update from the "
                          "Release page.")
    try:
        with open(path, "rb") as f:
            r = run([exe, "-Y", "verify", "-f", signers, "-I", SIGNER, "-n", SIGN_NAMESPACE,
                     "-s", sig_path], stdin=f, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise UpdateError(f"The release's signature couldn't be checked ({e}).") from e
    if r.returncode != 0:
        raise UpdateError("The download's signature doesn't match the release key, "
                          "so it wasn't installed.")


def install(release, get=None, run=None, work_dir=None):
    """Download, check and install `release` for this user. Returns the
    installer's last lines; raises UpdateError (the app as it was) on any
    failure."""
    if not (release.tarball_url and release.sha_url):
        raise UpdateError("This release has no download to install from.")
    if not release.sig_url:
        raise UpdateError("This release isn't signed, so it can't be installed from here. "
                          "Update from the Release page instead.")
    get = get or _get
    run = run or subprocess.run
    work = tempfile.mkdtemp(prefix="update-", dir=work_dir or config.cache_dir())
    try:
        tar = get(release.tarball_url)
        want = get(release.sha_url, 4096).decode("ascii", "replace").split()
        have = hashlib.sha256(tar).hexdigest()
        if not want or not re.fullmatch(r"[0-9a-f]{64}", want[0].lower()) or want[0].lower() != have:
            raise UpdateError("The download doesn't match its checksum, so it wasn't installed.")
        path = os.path.join(work, "release.tar.gz")
        with open(path, "wb") as f:
            f.write(tar)
        sig_path = os.path.join(work, "release.tar.gz.sig")
        with open(sig_path, "wb") as f:
            f.write(get(release.sig_url, 16384))
        verify_signature(path, sig_path, run)
        try:
            top = _unpack(path, os.path.join(work, "src"))
        except (tarfile.TarError, OSError) as e:
            raise UpdateError(f"The download couldn't be unpacked ({e}).") from e
        if _version_in(top) != release.version or not os.path.isfile(os.path.join(top, "install.sh")):
            raise UpdateError("The download isn't the release it says it is, so it wasn't installed.")
        try:
            r = run(["sh", os.path.join(top, "install.sh")], cwd=top, capture_output=True,
                    text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise UpdateError(f"The installer didn't run ({e}).") from e
        if r.returncode != 0:
            tail = "\n".join((r.stderr or r.stdout or "").strip().splitlines()[-5:])
            raise UpdateError("The installer stopped" + (f":\n{tail}" if tail else "."))
        return "\n".join((r.stdout or "").strip().splitlines()[-4:])
    finally:
        shutil.rmtree(work, ignore_errors=True)


class Updater(QObject):
    """Checks once a day while the user said yes, in a background thread.
    `fetch` and `do_install` are swapped for fakes in the tests, and
    `threaded=False` runs them in place."""
    checked = Signal(object, bool)     # Release (or None), manual
    failed = Signal(str, bool)         # message, manual
    installed = Signal(bool, str)      # ok, message
    state_changed = Signal()
    _done = Signal(object, object, bool)
    _install_done = Signal(bool, str)

    def __init__(self, settings, parent=None, fetch=None, do_install=None, threaded=True):
        super().__init__(parent)
        self.settings = settings
        self._fetch = fetch or (lambda: fetch_latest())
        self._install = do_install or (lambda release: install(release))
        self._threaded = threaded
        self.busy = False
        self.installing = False
        self.latest = None
        self.error = None
        self._timer = QTimer(self)
        self._timer.setInterval(3600 * 1000)        # looks hourly; checks daily
        self._timer.timeout.connect(self.maybe_check)
        self._done.connect(self._finish)
        self._install_done.connect(self._finish_install)

    # --- the user's choice -------------------------------------------------------
    @property
    def enabled(self):
        return self.settings["update_check"] is True

    @property
    def asked(self):
        return self.settings["update_check"] is not None

    def set_enabled(self, on):
        self.settings["update_check"] = bool(on)
        self.state_changed.emit()
        if on:
            self.maybe_check()

    def skip(self, version):
        self.settings["update_skip"] = version
        self.state_changed.emit()

    # --- checks ------------------------------------------------------------------
    def start(self, delay_ms=15000):
        """The app's start: a first check soon, then hourly looks."""
        sweep()
        self._timer.start()
        QTimer.singleShot(delay_ms, self.maybe_check)

    def due(self, now=None):
        last = self.settings["update_last"] or 0
        return self.enabled and ((now or time.time()) - last >= DAY or last > (now or time.time()))

    def maybe_check(self):
        if self.due():
            self.check()

    def check(self, manual=False):
        """Ask GitHub now. Never while the user said no."""
        if not self.enabled or self.busy:
            return False
        self.busy = True
        self.state_changed.emit()

        def work():
            try:
                self._done.emit(self._fetch(), None, manual)
            except UpdateError as e:
                self._done.emit(None, str(e), manual)
            except Exception as e:      # noqa: BLE001 - never take the app down
                self._done.emit(None, f"The check failed ({e}).", manual)
        if self._threaded:
            threading.Thread(target=work, name="update-check", daemon=True).start()
        else:
            work()
        return True

    def _finish(self, release, error, manual):
        self.busy = False
        self.settings["update_last"] = time.time()
        self.error = error
        if release is not None:
            self.latest = release
        self.state_changed.emit()
        if error:
            self.failed.emit(error, manual)
        else:
            self.checked.emit(release, manual)

    def available(self):
        """The latest release when it's newer than this one."""
        return self.latest if self.latest and self.latest.newer() else None

    def offer(self, release, manual):
        """Show this release to the user: newer, and not skipped (unless they asked)."""
        return bool(release and release.newer() and
                    (manual or release.version != self.settings["update_skip"]))

    # --- installing --------------------------------------------------------------
    def install(self, release):
        if self.installing:
            return
        self.installing = True
        self.state_changed.emit()

        def work():
            try:
                self._install_done.emit(True, self._install(release))
            except UpdateError as e:
                self._install_done.emit(False, str(e))
            except Exception as e:      # noqa: BLE001
                self._install_done.emit(False, f"The update failed ({e}).")
        if self._threaded:
            threading.Thread(target=work, name="update-install", daemon=True).start()
        else:
            work()

    def _finish_install(self, ok, message):
        self.installing = False
        self.state_changed.emit()
        self.installed.emit(ok, message)
