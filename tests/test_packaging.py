"""Every folder the installer copies from has to reach the box, whichever way the project is delivered."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def text(name):
    return (ROOT / name).read_text(encoding="utf-8")


class PackagingTest(unittest.TestCase):
    def setUp(self):
        self.folders = set(re.findall(r'\$SRC_DIR"?/([a-z]+)/', text("install.sh")))
        self.assertGreaterEqual(self.folders, {"admin", "ask", "files", "maps", "reader", "brand"})

    def test_containers_mount_and_copy_every_folder(self):
        for name in ("docker-compose.yml", "docker-compose.sim.yml"):
            self.assertEqual(self.folders - set(re.findall(r"\./([a-z]+):/src/\1:ro", text(name))), set(), name)
        entry = text("sim/entrypoint.sh")
        self.assertEqual(self.folders - set(re.findall(r'cp -R .*', entry) and re.findall(r'"\$SRC/([a-z]+)"', entry)), set())
        self.assertEqual(self.folders - set(re.findall(r"-d \$SRC/([a-z]+)", entry)), set())

    def test_the_image_holds_every_folder(self):
        self.assertEqual(self.folders - set(re.findall(r"^COPY ([a-z]+)/ /src/\1/$", text("Dockerfile"), re.M)), set())
        self.assertEqual(self.folders - set(re.findall(r"^!([a-z]+)/$", text(".dockerignore"), re.M)), set())

    def test_a_release_holds_every_file_the_installer_names(self):
        files = re.search(r"^files=\((.*)\)$", text("scripts/release.sh"), re.M).group(1)
        specs = [f.strip("'") for f in files.split()]
        listed = subprocess.run(["git", "ls-files", "--", *specs], cwd=ROOT, capture_output=True, text=True, check=False)   # noqa: S607
        held = set(listed.stdout.split("\n"))
        if listed.returncode:
            self.skipTest("not a git checkout")
        named = set(re.findall(r'\$SRC_DIR/([a-z]+/[a-z_.-]+\.[a-z]+)"', text("install.sh")))
        self.assertGreater(len(named), 15)
        self.assertEqual(named - held, set())


if __name__ == "__main__":
    unittest.main()
