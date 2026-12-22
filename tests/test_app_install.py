#!/usr/bin/env python3
"""What /ambertile:dashboard prints, and when /ambertile:app refuses to install. The system's own tools are faked."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from plugin_paths import PLUGIN

OFFER = "Run `/ambertile:app`"


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = os.path.join(temp.name, "home")
        self.bin = os.path.join(temp.name, "bin")
        self.calls = os.path.join(temp.name, "calls")
        os.makedirs(self.home)
        os.makedirs(self.bin)

    def fake(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as file:
            file.write(f'#!/bin/bash\necho {name} >> "{self.calls}"\n{body}\n')
        os.chmod(path, 0o755)

    def run_script(self, *path):
        env = {**os.environ, "HOME": self.home, "PATH": self.bin + os.pathsep + os.environ["PATH"]}
        return subprocess.run(["bash", os.path.join(PLUGIN, *path)], env=env, capture_output=True, text=True)

    def called(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as file:
            return file.read().split()


class TestDashboardLink(Base):
    def link(self, system):
        self.fake("uname", f"echo {system}")
        lines = self.run_script("scripts", "dashboard-link.sh").stdout.splitlines()
        self.assertEqual(lines[0], Path(self.home, ".claude", "ambertile-data", "index.html").as_uri())
        return "\n".join(lines[1:])

    @unittest.skipIf(os.path.isdir("/Applications/Ambertile.app"), "the app is installed here")
    def test_offers_the_app_on_a_mac(self):
        self.assertIn(OFFER, self.link("Darwin"))

    def test_does_not_offer_an_app_that_is_there(self):
        os.makedirs(os.path.join(self.home, "Applications", "Ambertile.app"))
        self.assertEqual(self.link("Darwin"), "")

    def test_the_link_works_from_any_home(self):
        self.home = os.path.join(os.path.dirname(self.home), "Zoë Smith")
        os.makedirs(self.home)
        self.assertNotIn("Smith ", self.link("Linux"))
        self.assertIn("Zo%C3%AB%20Smith", self.run_script("scripts", "dashboard-link.sh").stdout)

    def test_does_not_offer_it_elsewhere(self):
        self.assertEqual(self.link("Linux"), "")


class TestInstall(Base):
    def setUp(self):
        super().setUp()
        self.fake("uname", "echo Darwin")
        self.fake("sw_vers", "echo 14.5")
        self.fake("xcode-select", "exit 0")
        for name in ("swiftc", "pgrep", "pkill", "open"):
            self.fake(name, "exit 1")

    def refuses(self, text):
        done = self.run_script("app", "install.sh")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(text, done.stderr)
        for name in ("pkill", "open"):
            self.assertNotIn(name, self.called())

    def test_needs_a_mac(self):
        self.fake("uname", "echo Linux")
        self.refuses("only for macOS")

    def test_needs_macos_14_5(self):
        for version in ("13.7.1", "14", "14.4.1"):
            with self.subTest(version=version):
                self.fake("sw_vers", "echo " + version)
                self.refuses("macOS 14.5")

    def test_needs_the_command_line_tools(self):
        self.fake("xcode-select", "exit 2")
        self.refuses("xcode-select --install")
        self.assertNotIn("swiftc", self.called())

    def test_a_failed_build_leaves_the_old_app_running(self):
        self.refuses("")
        self.assertIn("swiftc", self.called())


class TestSwap(Base):
    """install.sh with a build that takes no time, in place of an app that is there and running."""

    def setUp(self):
        super().setUp()
        root = os.path.dirname(self.home)
        self.source, self.applications = os.path.join(root, "app"), os.path.join(root, "Applications")
        self.app = os.path.join(self.applications, "Ambertile.app")
        self.running = os.path.join(root, "running")
        os.makedirs(self.source)
        shutil.copy(os.path.join(PLUGIN, "app", "install.sh"), self.source)
        build = os.path.join(self.source, "build.sh")
        with open(build, "w") as file:
            file.write('#!/bin/bash\nmkdir -p "$1/Ambertile.app"\necho new > "$1/Ambertile.app/version"\n')
        os.chmod(build, 0o755)
        os.makedirs(self.app)
        with open(os.path.join(self.app, "version"), "w") as file:
            file.write("old\n")
        open(self.running, "w").close()
        self.fake("uname", "echo Darwin")
        self.fake("sw_vers", "echo 26.0")
        self.fake("xcode-select", "exit 0")
        self.fake("plutil", "echo 1.0")
        self.fake("sleep", "exit 0")
        self.fake("pgrep", f'[ -e "{self.running}" ]')
        self.fake("pkill", f'rm "{self.running}"')
        self.fake("open", f'[ -d "$1" ] && touch "{self.running}"')

    def install(self):
        env = {**os.environ, "HOME": self.home, "PATH": self.bin + os.pathsep + os.environ["PATH"]}
        return subprocess.run(["bash", os.path.join(self.source, "install.sh"), self.applications],
                              env=env, capture_output=True, text=True)

    def version(self):
        with open(os.path.join(self.app, "version")) as file:
            return file.read().strip()

    def check(self, version):
        """That one is there and running, and nothing else is left in the folder."""
        self.assertEqual((self.version(), os.path.exists(self.running)), (version, True))
        self.assertEqual(os.listdir(self.applications), ["Ambertile.app"])

    def fail_move(self, number):
        count = os.path.join(os.path.dirname(self.home), "moves")
        self.fake("mv", f'echo >> "{count}"; [ "$(wc -l < "{count}")" -ne {number} ] || exit 1\n'
                        f'exec {shutil.which("mv")} "$@"')

    def test_replaces_the_old_one(self):
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.check("new")

    def test_puts_the_first_one_there(self):
        shutil.rmtree(self.applications)
        os.remove(self.running)
        done = self.install()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.check("new")
        self.assertNotIn("pkill", self.called())

    def test_whichever_move_fails_the_old_one_is_back(self):
        for number in (1, 2, 3):
            with self.subTest(move=number):
                moves = os.path.join(os.path.dirname(self.home), "moves")
                if os.path.exists(moves):
                    os.remove(moves)
                self.fail_move(number)
                self.assertNotEqual(self.install().returncode, 0)
                self.check("old")

    def test_an_app_that_does_not_quit_is_left_alone(self):
        self.fake("pkill", "exit 0")
        done = self.install()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("didn't quit", done.stderr)
        self.check("old")

    def test_repairs_a_swap_that_was_cut_short(self):
        os.rename(self.app, os.path.join(self.applications, ".Ambertile.old.app"))
        self.assertEqual(self.install().returncode, 0)
        self.check("new")


if __name__ == "__main__":
    unittest.main()
