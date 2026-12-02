"""Exercise the Windows shortcut launcher without starting the real app."""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import unittest
import venv


LAUNCHER = Path(__file__).resolve().parents[2] / "scripts" / "start-shiguang.ps1"
POWERSHELL = shutil.which("powershell.exe")


@unittest.skipUnless(os.name == "nt" and POWERSHELL, "Windows PowerShell launcher")
class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(LAUNCHER.is_file(), "The project needs a reusable shortcut launcher")
        self.sandbox = tempfile.TemporaryDirectory(prefix="shiguang-launcher-")
        self.addCleanup(self.sandbox.cleanup)
        self.project = Path(self.sandbox.name).resolve() / "project 有空格"
        (self.project / "scripts").mkdir(parents=True)
        self.script = self.project / "scripts" / LAUNCHER.name
        shutil.copy2(LAUNCHER, self.script)
        venv.EnvBuilder(with_pip=False).create(self.project / "backend" / ".venv")
        self.python = self.project / "backend" / ".venv" / "Scripts" / "python.exe"
        self.frontend = self.project / "frontend" / "dist"
        self.frontend.mkdir(parents=True)
        (self.frontend / "index.html").write_text("isolated fixture", encoding="utf-8")
        # Intercept `python -m uvicorn`; never import companion or touch its database.
        (self.project / "uvicorn.py").write_text(
            "import json, os, sys\n"
            "print('LAUNCHER_PROBE=' + json.dumps({'cwd': os.getcwd(), 'args': sys.argv[1:]}))\n"
            "sys.exit(int(os.environ.get('SHIGUANG_TEST_EXIT', '0')))\n",
            encoding="utf-8",
        )
        self.env = {**os.environ, "PYTHONIOENCODING": "utf-8",
                    "COMPANION_DATA_DIR": str(self.project / "isolated-data")}
        self.env.pop("COMPANION_FRONTEND_DIST", None)
        self.env.pop("SHIGUANG_TEST_EXIT", None)

    def invoke(self, *arguments):
        return subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(self.script), *arguments],
            cwd=self.sandbox.name, env=self.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )

    def free_port(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            return listener.getsockname()[1]

    def test_starts_from_an_unrelated_directory_with_unicode_and_spaces(self):
        port = str(self.free_port())
        result = self.invoke("-Port", port)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        probe = next(line for line in result.stdout.splitlines() if line.startswith("LAUNCHER_PROBE="))
        invocation = json.loads(probe.split("=", 1)[1])
        self.assertEqual(Path(invocation["cwd"]), self.project)
        self.assertEqual(invocation["args"], ["companion.main:app", "--app-dir", "backend",
                                              "--host", "127.0.0.1", "--port", port])
        self.assertFalse((self.project / "isolated-data").exists())

    def test_check_validates_without_starting_a_server(self):
        result = self.invoke("-Check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("http://127.0.0.1:8000", result.stdout)
        self.assertNotIn("LAUNCHER_PROBE=", result.stdout)
        self.assertFalse((self.project / "isolated-data").exists())

    def test_missing_python_is_reported_without_installing_anything(self):
        self.python.rename(self.python.with_suffix(".disabled"))
        result = self.invoke("-Check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Python environment is missing", result.stderr)
        self.assertNotIn("LAUNCHER_PROBE=", result.stdout)

    def test_missing_frontend_build_is_reported(self):
        (self.frontend / "index.html").rename(self.frontend / "index.disabled")
        result = self.invoke("-Check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Frontend build is missing", result.stderr)

    def test_busy_port_does_not_launch_or_stop_another_service(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            result = self.invoke("-Port", str(port))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"Port {port} is already in use", result.stderr)
            self.assertNotIn("LAUNCHER_PROBE=", result.stdout)
            self.assertEqual(listener.getsockname()[1], port)

    def test_server_failure_preserves_exit_code(self):
        self.env["SHIGUANG_TEST_EXIT"] = "7"
        result = self.invoke("-Port", str(self.free_port()))
        self.assertEqual(result.returncode, 7, result.stdout + result.stderr)

    def test_configured_frontend_directory_is_respected(self):
        (self.frontend / "index.html").rename(self.frontend / "index.disabled")
        alternate = self.project / "alternate build"
        alternate.mkdir()
        (alternate / "index.html").write_text("isolated", encoding="utf-8")
        self.env["COMPANION_FRONTEND_DIST"] = "alternate build"
        result = self.invoke("-Check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
