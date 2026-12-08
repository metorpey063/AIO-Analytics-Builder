"""Windows: the server starts as a child process with its arguments as a list, so a folder with a space works.

Seen 2026-12-07: install.py's os.execvp on Windows split "...\\Desktop\\Demo Builder Tool\\..." at the space
("can't open file ...\\Builder"). No Windows needed: python3 -m unittest tests.test_windows_launch -v
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web-ui"))

import install  # noqa: E402
import restart_helper  # noqa: E402

SPACED = Path(r"C:\Users\someone\Desktop\Demo Builder Tool\AIO-Analytics-Builder-main")


class InstallLaunch(unittest.TestCase):
    def test_windows_runs_the_server_as_a_child(self):
        with mock.patch.object(install.platform, "system", return_value="Windows"), \
                mock.patch.object(install.subprocess, "call", return_value=0) as call, \
                mock.patch.object(install.os, "execvp") as execvp, \
                mock.patch("builtins.print") as out:
            with self.assertRaises(SystemExit):
                install.launch_server(SPACED, SPACED / ".venv")
        execvp.assert_not_called()
        args = call.call_args[0][0]
        self.assertEqual(len(args), 2)                       # one argument per path, spaces and all
        self.assertIn("Demo Builder Tool", args[1])
        self.assertIn("AIO Builder.bat", "".join(str(c) for c in out.call_args_list))

    def test_mac_still_execs(self):
        with mock.patch.object(install.platform, "system", return_value="Darwin"), \
                mock.patch.object(install.os, "execvp") as execvp, mock.patch("builtins.print"):
            install.launch_server(SPACED, SPACED / ".venv")
        execvp.assert_called_once()


class RestartHelper(unittest.TestCase):
    def test_windows_starts_the_server_as_a_child(self):
        argv = ["restart_helper.py", "123", "5100", r"C:\A B\.venv\Scripts\python.exe", r"C:\A B\web-ui\app.py"]
        with mock.patch.object(restart_helper, "WINDOWS", True), mock.patch.object(sys, "argv", argv), \
                mock.patch.object(restart_helper, "pid_alive", return_value=False), \
                mock.patch.object(restart_helper, "port_free", return_value=True), \
                mock.patch.object(restart_helper.subprocess, "call", return_value=0) as call, \
                mock.patch.object(restart_helper.os, "execv") as execv, mock.patch("builtins.print"):
            with self.assertRaises(SystemExit):
                restart_helper.main()
        execv.assert_not_called()
        self.assertEqual(call.call_args[0][0], [r"C:\A B\.venv\Scripts\python.exe", r"C:\A B\web-ui\app.py"])


class FreshFlag(unittest.TestCase):
    """install_windows.ps1 runs `install.py --fresh`: no "used AIO before?" prompt, install where install.py is."""

    def _main(self, argv):
        steps = ["banner", "check_python", "create_venv", "install_deps", "ensure_sf_cli",
                 "ensure_screenshot_browser", "create_config", "create_launcher", "launch_server"]
        patches = [mock.patch.object(install, n) for n in steps]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(install, "choose_install_path", return_value=Path("/elsewhere")) as choose, \
                mock.patch.object(install, "log"):
            mocks = [pt.start() for pt in patches]
            try:
                install.main()
            finally:
                for pt in patches:
                    pt.stop()
        return choose, dict(zip(steps, mocks))

    def test_fresh_skips_the_prompt(self):
        choose, m = self._main(["install.py", "--fresh"])
        choose.assert_not_called()
        self.assertEqual(m["create_venv"].call_args[0][0], install.SCRIPT_DIR)

    def test_without_the_flag_it_asks(self):
        choose, m = self._main(["install.py"])
        choose.assert_called_once()
        self.assertEqual(m["create_venv"].call_args[0][0], Path("/elsewhere"))


if __name__ == "__main__":
    unittest.main()
