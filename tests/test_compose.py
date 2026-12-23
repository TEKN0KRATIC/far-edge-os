"""The ports docker-compose.yml passes to the installer. Needs docker compose; skipped without it."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def has_compose():
    docker = shutil.which("docker")
    return bool(docker) and subprocess.run([docker, "compose", "version"], capture_output=True, timeout=60).returncode == 0


@unittest.skipUnless(has_compose(), "docker compose is not installed")
class PortsTest(unittest.TestCase):
    def ports(self, **settings):
        env = {k: v for k, v in os.environ.items() if k not in ("HTTPS_PORT", "PUBLIC_HTTPS_PORT", "COMPOSE_FILE")}
        run = subprocess.run([shutil.which("docker"), "compose", "--env-file", os.devnull, "-f", "docker-compose.yml",
                              "config", "--format", "json"],
                             cwd=ROOT, env={**env, **settings}, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        server = json.loads(run.stdout)["services"]["server"]
        return server["environment"]["PUBLIC_HTTPS_PORT"], next(p["published"] for p in server["ports"] if p["target"] == 443)

    def test_browsers_are_sent_to_the_published_port_unless_told_otherwise(self):
        self.assertEqual(self.ports(), ("8444", "8444"))
        self.assertEqual(self.ports(HTTPS_PORT="9443"), ("9443", "9443"))
        self.assertEqual(self.ports(HTTPS_PORT="8444", PUBLIC_HTTPS_PORT="443"), ("443", "8444"))

    def test_the_example_model_server_address_works_on_linux(self):
        run = subprocess.run([shutil.which("docker"), "compose", "--env-file", os.devnull, "-f", "docker-compose.yml",
                              "config", "--format", "json"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertIn("host.docker.internal", str(json.loads(run.stdout)["services"]["server"].get("extra_hosts")))


if __name__ == "__main__":
    unittest.main()
