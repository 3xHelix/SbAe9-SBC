# SPDX-License-Identifier: GPL-2.0-only
"""The update check: only after the user said yes, stable releases only,
compared with the running version; an update installs only a download that
matches its checksum and is the release it says it is. Never online here:
GitHub's answers and the downloads are made up."""

import hashlib
import io
import os
import subprocess
import tarfile
import tempfile
import time
import unittest
from unittest import mock

from PySide6.QtWidgets import QLabel

import support as S
from sbcommand import __version__, pages, update_ui, updates

DL = updates.DOWNLOAD_PREFIX
KEY_LINE = 'sbae9-sbc-release namespaces="sbae9-sbc-release" ssh-ed25519 AAAAtest\n'


def setUpModule():
    """A release key for the tests (the real file may have none yet), and an
    ssh-keygen that's "installed": the fake run() answers for it."""
    d = tempfile.mkdtemp(dir=S._TMP)
    signers = os.path.join(d, "release_signers")
    with open(signers, "w") as f:
        f.write("# test key\n" + KEY_LINE)
    for p in (mock.patch.object(updates, "SIGNERS_FILE", signers),
              mock.patch.object(updates.shutil, "which",
                                lambda n: "/usr/bin/ssh-keygen" if n == "ssh-keygen" else None)):
        p.start()
        unittest.addModuleCleanup(p.stop)


def api(version="99.0.0", prerelease=False, notes="Pairs with SbAe9-Drv v0.14.1\n\n- New things",
        host=DL, signed=True):
    name = f"SbAe9-SBC-{version}.tar.gz"
    assets = [{"name": name, "browser_download_url": f"{host}v{version}/{name}"},
              {"name": name + ".sha256", "browser_download_url": f"{host}v{version}/{name}.sha256"}]
    if signed:
        assets.append({"name": name + ".sig", "browser_download_url": f"{host}v{version}/{name}.sig"})
    return {"tag_name": f"v{version}", "prerelease": prerelease, "draft": False, "body": notes,
            "html_url": f"https://github.com/{updates.REPO}/releases/tag/v{version}",
            "assets": assets}


def release(version="99.0.0", **kw):
    return updates.parse_release(api(version, **kw))


def tarball(version="99.0.0", inner_version=None, installer=True):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        files = {"sbcommand/__init__.py": f'__version__ = "{inner_version or version}"\n'}
        if installer:
            files["install.sh"] = "#!/bin/sh\necho installed\n"
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"SbAe9-SBC-{version}/{name}")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class ReleaseTest(unittest.TestCase):
    def test_parsed(self):
        r = release()
        self.assertEqual(r.version, "99.0.0")
        self.assertEqual(r.driver, "0.14.1")
        self.assertTrue(r.newer())
        self.assertTrue(r.tarball_url.endswith("SbAe9-SBC-99.0.0.tar.gz"))

    def test_same_or_older_not_newer(self):
        self.assertFalse(release(__version__).newer())
        self.assertFalse(release("0.1.0").newer())
        self.assertTrue(release("0.26.10").newer("0.26.9"))

    def test_prerelease_refused(self):
        with self.assertRaises(updates.UpdateError):
            release(prerelease=True)

    def test_bad_tag_refused(self):
        with self.assertRaises(updates.UpdateError):
            updates.parse_release({"tag_name": "nightly"})

    def test_suffixed_tag_refused(self):
        """"v0.27.0-rc1" would read as 0.27.0: the real 0.27.0 would never be newer."""
        for tag in ("v0.27.0-rc1", "v0.27.0+git5", "v0.27", "0.27.0.1"):
            with self.assertRaises(updates.UpdateError, msg=tag):
                updates.parse_release(dict(api(), tag_name=tag))
        self.assertEqual(updates.parse_release(dict(api(), tag_name="0.27.0")).version, "0.27.0")

    def test_downloads_only_from_the_repo(self):
        r = release(host="https://example.com/")
        self.assertIsNone(r.tarball_url)
        self.assertIsNone(r.sha_url)
        self.assertIsNone(r.sig_url)
        self.assertFalse(r.installable)

    def test_signed_and_unsigned(self):
        self.assertTrue(release().sig_url.endswith("SbAe9-SBC-99.0.0.tar.gz.sig"))
        self.assertTrue(release().installable)
        self.assertFalse(release(signed=False).installable)

    def test_release_key_file(self):
        self.assertTrue(updates.has_release_key())
        d = tempfile.mkdtemp(dir=S._TMP)
        only_comments = os.path.join(d, "s")
        with open(only_comments, "w") as f:
            f.write("# no key yet\n\n")
        self.assertFalse(updates.has_release_key(only_comments))
        self.assertFalse(updates.has_release_key(os.path.join(d, "missing")))

    def test_driver_as_the_notes_word_it(self):
        notes = ("Pairs with\n[SbAe9-Drv v0.14.1](https://github.com/3xHelix/SbAe9-Drv/releases/"
                 "tag/v0.14.1), as 0.26.0 and 0.26.1 do.\n\n- Kit 0.4.6:")
        self.assertEqual(release(notes=notes).driver, "0.14.1")

    def test_driver_behind(self):
        r = release()
        self.assertTrue(r.driver_behind("0.14.0"))
        self.assertFalse(r.driver_behind("0.14.1"))
        self.assertFalse(r.driver_behind(None))       # not loaded: nothing to say
        self.assertFalse(release(notes="").driver_behind("0.1.0"))


class SweepTest(unittest.TestCase):
    def test_old_leftovers_go_and_the_rest_stay(self):
        import tempfile, time
        base = tempfile.mkdtemp(dir=S._TMP)
        now = time.time()
        for name, age in (("update-old", 2 * updates.DAY), ("update-new", 60), ("other", 2 * updates.DAY)):
            d = os.path.join(base, name)
            os.mkdir(d)
            open(os.path.join(d, "f"), "w").close()
            os.utime(d, (now - age, now - age))
        target = os.path.join(base, "keep")
        os.mkdir(target)
        os.symlink(target, os.path.join(base, "update-link"))
        os.utime(os.path.join(base, "update-link"), (now - 2 * updates.DAY,) * 2, follow_symlinks=False)
        updates.sweep(base, now=now)
        self.assertEqual(sorted(os.listdir(base)), ["keep", "other", "update-link", "update-new"])
        self.assertTrue(os.path.isdir(target))

    def test_missing_folder_is_fine(self):
        updates.sweep(os.path.join(S._TMP, "no-such-dir"))


class InstallKindTest(unittest.TestCase):
    def test_kinds(self):
        with tempfile.TemporaryDirectory() as d:
            clone = os.path.join(d, "clone")
            os.makedirs(os.path.join(clone, ".git"))
            self.assertEqual(updates.install_kind(clone), "git")
            user = os.path.join(d, "share", "sbae9-sbc")
            os.makedirs(user)
            with mock.patch.object(updates, "USER_INSTALL", user):
                self.assertEqual(updates.install_kind(user), "user")
                self.assertEqual(updates.install_kind(d), "other")


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.runs = []
        self.verifies = []

    def tearDown(self):
        S.shutil.rmtree(self.work, True)

    def fake_get(self, tar, sha=None):
        sha = sha if sha is not None else hashlib.sha256(tar).hexdigest()
        files = {"tar.gz": tar, "sha256": f"{sha}  SbAe9-SBC-99.0.0.tar.gz\n".encode(),
                 "sig": b"-----BEGIN SSH SIGNATURE-----\ntest\n-----END SSH SIGNATURE-----\n"}
        return lambda url, limit=0: files[url.rsplit(".", 1)[-1] if url.endswith((".sha256", ".sig"))
                                          else "tar.gz"]

    def fake_run(self, code=0, out="Installed build.\n", err="", sig_ok=True):
        def run(cmd, **kw):
            if cmd[0].endswith("ssh-keygen"):
                self.verifies.append((cmd, kw.get("stdin").read()))
                return subprocess.CompletedProcess(cmd, 0 if sig_ok else 255, "", "")
            self.runs.append((cmd, kw.get("cwd")))
            return subprocess.CompletedProcess(cmd, code, out, err)
        return run

    def install(self, tar, sha=None, code=0, err="", sig_ok=True, r=None):
        return updates.install(r or release(), get=self.fake_get(tar, sha),
                               run=self.fake_run(code, err=err, sig_ok=sig_ok), work_dir=self.work)

    def test_installs_a_matching_download(self):
        tar = tarball()
        out = self.install(tar)
        self.assertIn("Installed", out)
        (cmd, cwd), = self.runs
        self.assertEqual(cmd[0], "sh")
        self.assertTrue(cmd[1].endswith("SbAe9-SBC-99.0.0/install.sh"))
        self.assertEqual(os.listdir(self.work), [])      # cleaned up
        (vcmd, signed), = self.verifies                  # the tarball itself was checked
        self.assertEqual(signed, tar)
        self.assertEqual(vcmd[1:3], ["-Y", "verify"])
        self.assertEqual(vcmd[vcmd.index("-f") + 1], updates.SIGNERS_FILE)
        self.assertEqual(vcmd[vcmd.index("-I") + 1], updates.SIGNER)
        self.assertEqual(vcmd[vcmd.index("-n") + 1], updates.SIGN_NAMESPACE)

    def test_bad_signature_not_installed(self):
        with self.assertRaisesRegex(updates.UpdateError, "signature"):
            self.install(tarball(), sig_ok=False)
        self.assertEqual(self.runs, [])
        self.assertEqual(os.listdir(self.work), [])

    def test_unsigned_release_not_installed(self):
        with self.assertRaisesRegex(updates.UpdateError, "isn't signed"):
            self.install(tarball(), r=release(signed=False))
        self.assertEqual(self.runs + self.verifies, [])

    def test_no_release_key_not_installed(self):
        with mock.patch.object(updates, "SIGNERS_FILE", os.path.join(self.work, "none")):
            with self.assertRaisesRegex(updates.UpdateError, "no release key"):
                self.install(tarball())
        self.assertEqual(self.runs + self.verifies, [])

    def test_no_ssh_keygen_not_installed(self):
        with mock.patch.object(updates.shutil, "which", lambda n: None):
            with self.assertRaisesRegex(updates.UpdateError, "ssh-keygen"):
                self.install(tarball())
        self.assertEqual(self.runs, [])

    def test_checksum_checked_before_the_signature(self):
        with self.assertRaisesRegex(updates.UpdateError, "checksum"):
            self.install(tarball(), sha="0" * 64)
        self.assertEqual(self.verifies, [])

    def test_checksum_mismatch_not_installed(self):
        with self.assertRaisesRegex(updates.UpdateError, "checksum"):
            self.install(tarball(), sha="0" * 64)
        self.assertEqual(self.runs, [])
        self.assertEqual(os.listdir(self.work), [])

    def test_wrong_version_inside_not_installed(self):
        with self.assertRaisesRegex(updates.UpdateError, "isn't the release"):
            self.install(tarball(inner_version="1.0.0"))
        self.assertEqual(self.runs, [])

    def test_no_installer_not_installed(self):
        with self.assertRaises(updates.UpdateError):
            self.install(tarball(installer=False))
        self.assertEqual(self.runs, [])

    def test_installer_failure_reported(self):
        with self.assertRaisesRegex(updates.UpdateError, "boom"):
            self.install(tarball(), code=1, err="line\nboom\n")

    def test_no_download(self):
        r = release(host="https://example.com/")
        with self.assertRaises(updates.UpdateError):
            updates.install(r, get=self.fake_get(b""), run=self.fake_run(), work_dir=self.work)


class UpdaterCase(S.AppTestCase):
    def setUp(self):
        super().setUp()
        self.fetches = 0
        self.answer = release()
        u = self.updater = self.ctx.updates
        u._threaded = False
        u._fetch = self.fetch
        self.installs = []
        u._install = lambda r: self.installs.append(r.version) or "Installed."

    def fetch(self):
        self.fetches += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class UpdaterTest(UpdaterCase):
    def test_never_online_before_a_yes(self):
        self.assertFalse(self.updater.asked)
        self.assertFalse(self.updater.check(manual=True))
        self.updater.maybe_check()
        self.updater.set_enabled(False)
        self.assertFalse(self.updater.check(manual=True))
        self.assertEqual(self.fetches, 0)

    def test_yes_checks_then_daily(self):
        seen = []
        self.updater.checked.connect(lambda r, manual: seen.append((r.version, manual)))
        self.updater.set_enabled(True)
        self.assertEqual(self.fetches, 1)
        self.assertEqual(seen, [("99.0.0", False)])
        self.updater.maybe_check()                  # not a day yet
        self.assertEqual(self.fetches, 1)
        self.ctx.settings["update_last"] = time.time() - updates.DAY - 1
        self.updater.maybe_check()
        self.assertEqual(self.fetches, 2)
        self.assertEqual(self.updater.available().version, "99.0.0")

    def test_failure_kept_and_reported(self):
        self.answer = updates.UpdateError("Couldn't reach GitHub (offline).")
        errors = []
        self.updater.failed.connect(lambda m, manual: errors.append(m))
        self.updater.set_enabled(True)
        self.assertEqual(errors, ["Couldn't reach GitHub (offline)."])
        self.assertIn("offline", pages.update_status(self.updater))
        self.assertFalse(self.updater.busy)

    def test_skip(self):
        r = release()
        self.assertTrue(self.updater.offer(r, False))
        self.updater.skip("99.0.0")
        self.assertFalse(self.updater.offer(r, False))
        self.assertTrue(self.updater.offer(r, True))           # asked for: shown anyway
        self.assertTrue(self.updater.offer(release("99.0.1"), False))
        self.assertFalse(self.updater.offer(release(__version__), True))


class WindowTest(UpdaterCase):
    def dialogs(self, w):
        return [d for d in w.findChildren(update_ui.UpdateDialog) if d.isVisible()]

    def test_first_run_question(self):
        w = self.window()
        self.assertTrue(w.update_ask.isVisible())
        w.update_no.click()
        self.assertFalse(w.update_ask.isVisible())
        self.assertIs(self.ctx.settings["update_check"], False)
        self.assertEqual(self.fetches, 0)

    def test_yes_checks_and_offers(self):
        w = self.window()
        w.update_ask.button.click()
        S.process()
        self.assertFalse(w.update_ask.isVisible())
        self.assertEqual(self.fetches, 1)
        self.assertEqual(len(self.dialogs(w)), 1)

    def test_answered_no_question(self):
        self.ctx.settings["update_check"] = False
        w = self.window()
        self.assertFalse(w.update_ask.isVisible())

    def test_skipped_version_not_offered(self):
        self.ctx.settings["update_skip"] = "99.0.0"
        w = self.window()
        self.updater.set_enabled(True)
        S.process()
        self.assertEqual(self.dialogs(w), [])

    def test_latest_not_offered(self):
        self.answer = release(__version__)
        w = self.window()
        self.updater.set_enabled(True)
        S.process()
        self.assertEqual(self.dialogs(w), [])


class OneWindowTest(UpdaterCase):
    def test_newer_release_mid_install_keeps_the_window(self):
        """It can't close mid-install: a newer release found then shows it, not a second."""
        w = self.window()
        first = w.show_update(release("99.0.0"))
        self.updater.installing = True
        try:
            self.assertIs(w.show_update(release("99.0.1")), first)
        finally:
            self.updater.installing = False
        self.assertEqual([d for d in w.findChildren(update_ui.UpdateDialog) if d.isVisible()], [first])

    def test_a_replaced_window_goes(self):
        w = self.window()
        first = w.show_update(release("99.0.0"))
        second = w.show_update(release("99.0.1"))
        self.assertIsNot(second, first)
        S.QCoreApplication.sendPostedEvents(None, S.QEvent.DeferredDelete)
        self.assertEqual(w.findChildren(update_ui.UpdateDialog), [second])


class DialogTest(UpdaterCase):
    def dialog(self, kind="user", r=None):
        return update_ui.UpdateDialog(self.ctx, r or release(), kind=kind)

    def test_update_then_restart(self):
        d = self.dialog()
        self.assertFalse(d.update_btn.isHidden())
        restarts = []
        self.ctx.restart_requested.connect(lambda: restarts.append(1))
        d.update_btn.click()
        self.assertEqual(self.installs, ["99.0.0"])
        self.assertEqual(d.update_btn.text(), "Restart now")
        d.update_btn.click()
        self.assertEqual(restarts, [1])
        self.assertEqual(self.installs, ["99.0.0"])

    def test_only_its_own_install(self):
        mine, other = self.dialog(), self.dialog(r=release("99.0.1"))
        mine.update_btn.click()
        self.assertIn("Updated to 99.0.0", mine.status.text())
        self.assertNotIn("Updated", other.status.text())
        self.assertEqual(other.update_btn.text(), "Update now")

    def test_another_install_running(self):
        d = self.dialog()
        self.updater.installing = True
        try:
            d.update_btn.click()
        finally:
            self.updater.installing = False
        self.assertIn("Another update is installing", d.status.text())
        self.assertEqual(self.installs, [])
        self.assertTrue(d.update_btn.isEnabled())

    def test_failed_update_can_retry(self):
        def boom(r):
            raise updates.UpdateError("The download doesn't match its checksum, so it wasn't installed.")
        self.updater._install = boom
        d = self.dialog()
        d.update_btn.click()
        self.assertEqual(d.update_btn.text(), "Try again")
        self.assertIn("checksum", d.status.text())
        self.assertTrue(d.update_btn.isEnabled())

    def test_no_update_button_for_an_unsigned_release(self):
        d = self.dialog(r=release(signed=False))
        self.assertTrue(d.update_btn.isHidden())
        texts = " ".join(x.text() for x in d.findChildren(QLabel))
        self.assertIn("isn't signed", texts)
        self.assertFalse(d.page_btn.isHidden())

    def test_no_update_button_without_the_release_key(self):
        with mock.patch.object(updates, "SIGNERS_FILE", os.path.join(S._TMP, "no-key")):
            d = self.dialog()
        self.assertTrue(d.update_btn.isHidden())
        texts = " ".join(x.text() for x in d.findChildren(QLabel))
        self.assertIn("no release key", texts)

    def test_no_update_button_for_a_clone_or_package(self):
        for kind in ("git", "other"):
            d = self.dialog(kind)
            self.assertTrue(d.update_btn.isHidden())
            texts = " ".join(x.text() for x in d.findChildren(QLabel))
            self.assertIn(update_ui.kind_hint(kind), texts)

    def test_old_driver_warned(self):
        S.PARAMS["version"] = "0.14.0"
        self.assertIsNotNone(self.dialog().driver_note)
        S.PARAMS["version"] = "0.14.1"
        self.assertIsNone(self.dialog().driver_note)

    def test_skip_button(self):
        d = self.dialog()
        d.skip_btn.click()
        self.assertEqual(self.ctx.settings["update_skip"], "99.0.0")


class SettingsTest(UpdaterCase):
    def test_switch_and_status(self):
        pg = self.page(pages.SettingsPage)
        self.assertFalse(pg.upd_check.isChecked())
        self.assertFalse(pg.upd_now.isEnabled())
        self.assertEqual(pg.upd_status.text(), "Not set yet.")
        pg.upd_check.setChecked(True)
        self.assertEqual(self.fetches, 1)
        self.assertIn("99.0.0 is out", pg.upd_status.text())
        self.assertFalse(pg.upd_show.isHidden())
        self.answer = release(__version__)
        self.updater.latest = None
        pg.upd_now.click()
        self.assertIn("You have the latest version", pg.upd_status.text())
        self.assertTrue(pg.upd_show.isHidden())
        pg.upd_check.setChecked(False)
        self.assertEqual(pg.upd_status.text(), "Off: the app doesn't go online.")
        self.assertFalse(pg.upd_now.isEnabled())


if __name__ == "__main__":
    unittest.main()
