# SPDX-License-Identifier: GPL-2.0-only
"""New versions of the app: SBC's settings for the kit's update checker
(sbae9kit.updates). Only when the user said yes ("update_check" in the
settings); otherwise the app never goes online.

The module-level names stay so the app and its tests can read and patch
them: every call builds its UpdateConfig from them at call time."""

import os
import shutil  # noqa: F401 - tests patch updates.shutil.which

from sbae9kit import updates as kit
from sbae9kit.updates import (DAY, MAX_DOWNLOAD, TIMEOUT, Release, UpdateConfig,  # noqa: F401
                              UpdateError)

from . import __version__, config

REPO = "3xHelix/SbAe9-SBC"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
USER_AGENT = "SbAe9-SBC-update-check"    # generic: nothing about the user

# Release signing: see sbae9kit.updates. The public key ships in release_signers.
SIGN_NAMESPACE = "sbae9-sbc-release"
SIGNER = "sbae9-sbc-release"
SIGNERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "release_signers")

# where the app runs from: the installed copy, a git clone, or anything else
APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_INSTALL = os.path.expanduser("~/.local/share/sbae9-sbc")


def update_config():
    return UpdateConfig(repo=REPO, app_id=config.APP_ID, version=__version__, package="sbcommand",
                        signers_file=SIGNERS_FILE, app_root=APP_ROOT, user_install=USER_INSTALL,
                        user_agent=USER_AGENT, namespace=SIGN_NAMESPACE, signer=SIGNER)


def parse_release(data):
    return kit.parse_release(data, update_config())


def fetch_latest():
    return kit.fetch_latest(update_config())


def install_kind(root=None):
    return kit.install_kind(update_config(), root)


def sweep(work_dir=None, older=DAY, now=None):
    kit.sweep(work_dir or config.cache_dir(), older, now)


def has_release_key(signers=None):
    return kit.has_release_key(signers or SIGNERS_FILE)


def verify_signature(path, sig_path, run, signers=None):
    cfg = update_config()
    if signers:
        cfg = kit.dataclasses.replace(cfg, signers_file=signers)
    kit.verify_signature(path, sig_path, run, cfg)


def install(release, get=None, run=None, work_dir=None):
    return kit.install(release, update_config(), get=get, run=run, work_dir=work_dir)


class Updater(kit.Updater):
    """The kit's Updater with SBC's config; fetch and install go through
    this module, so patches of its names reach them."""

    def __init__(self, settings, parent=None, fetch=None, do_install=None, threaded=True):
        super().__init__(update_config(), settings, parent,
                         fetch=fetch or (lambda: fetch_latest()),
                         do_install=do_install or (lambda release: install(release)),
                         threaded=threaded)
