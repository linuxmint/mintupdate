#!/usr/bin/python3

# Exercise the refresh and tray paths without starting the application or APT.
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ["GSETTINGS_BACKEND"] = "memory"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "usr/lib/linuxmint/mintUpdate"))


# Preferences reads the automation index on import. Use the checkout's copy.
real_open = open


def open_from_checkout(path, *args, **kwargs):
    if path == "/usr/share/linuxmint/mintupdate/automation/index.json":
        path = ROOT / path[1:]
    return real_open(path, *args, **kwargs)


with mock.patch("builtins.open", open_from_checkout):
    import mintUpdate


class RestartTests(unittest.TestCase):
    def setUp(self):
        self.app = mock.Mock()
        self.app.refreshing = self.app.updates_inhibited = self.app.reboot_required = False
        self.app.settings.get_boolean.return_value = True  # hide the tray when up to date
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        self.marker = Path(directory) / "reboot-required"
        exists = os.path.exists

        def check_marker(path):
            return exists(self.marker if path in ("/run/reboot-required", "/var/run/reboot-required") else path)

        stack.enter_context(mock.patch("os.path.exists", check_marker))
        stack.enter_context(mock.patch.object(mintUpdate.GLib, "idle_add", lambda func, *args: func(*args)))
        stack.enter_context(mock.patch.object(mintUpdate, "UpdateTracker")).return_value.active = False

    def refresh(self, updates=0):
        self.app.show_infobar.reset_mock()
        self.assertTrue(mintUpdate.MintUpdate.refresh(self.app, False))
        mintUpdate.MintUpdate.show_updates_in_UI(self.app, updates, updates, 0, 100, False, [])
        mintUpdate.MintUpdate.refresh_cleanup(self.app)

    def assertRestartWarning(self):
        self.app.show_infobar.assert_called_once_with(mintUpdate._("Restart required"), mock.ANY,
            mintUpdate.Gtk.MessageType.WARNING, "xsi-reboot-symbolic", self.app._on_infobar_reboot,
            mintUpdate._("Restart"))
        self.app.set_status.assert_called_with(mock.ANY, mintUpdate._("Restart required"),
                                               "mintupdate-warning-symbolic", True)

    def test_marker_appears_and_disappears(self):
        self.refresh()
        self.app.show_infobar.assert_not_called()
        self.app.set_status.assert_called_with("", mintUpdate._("Your system is up to date"),
                                               "mintupdate-up-to-date-symbolic", False)
        self.marker.touch()
        self.refresh()
        self.assertRestartWarning()
        self.refresh(updates=1)
        self.assertRestartWarning()
        self.marker.unlink()
        self.refresh(updates=1)
        self.app.show_infobar.assert_not_called()
        self.app.set_status.assert_called_with(mock.ANY, mock.ANY, "mintupdate-updates-available-symbolic", True)

    def test_session_warning_survives_marker_removal(self):
        self.app.reboot_required = True
        self.marker.touch()
        self.refresh()
        self.assertRestartWarning()
        self.marker.unlink()
        self.refresh()
        self.assertRestartWarning()

    def test_cancelled_install_keeps_previous_warning(self):
        self.app.dpkg_locked.return_value = False
        self.app.apt_updater.install_cancelled = True
        model = self.app.treeview.get_model.return_value
        model.iter_next.return_value = None

        def install(*args):
            mintUpdate.MintUpdate._do_install(self.app, *args).join()

        self.app._do_install.side_effect = install
        for session, marker in [(True, False), (False, True), (False, False)]:
            with self.subTest(session=session, marker=marker):
                self.app.reboot_required = session
                if marker:
                    self.marker.touch()
                else:
                    self.marker.unlink(missing_ok=True)
                self.refresh(updates=1)
                model.get_value.side_effect = [True, SimpleNamespace(type="kernel", package_names=["linux-image-test"])]
                self.app.apt_updater.install_packages.reset_mock()
                mintUpdate.MintUpdate.install(self.app, None)
                self.app.apt_updater.install_packages.assert_called_once_with(["linux-image-test"])
                self.assertEqual(self.app.reboot_required, session)
                if session or marker:
                    self.assertRestartWarning()
                else:
                    self.app.set_status.assert_called_with("", "", "mintupdate-updates-available-symbolic", True)
