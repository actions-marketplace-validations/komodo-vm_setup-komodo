import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import setup_komodo as setup


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.github_path = self.directory / "github-path"
        self.github_path.touch()
        self.releases = {}
        self.grants = []
        self.downloads = []
        self.licensed = True
        environment = {
            "GITHUB_PATH": str(self.github_path),
            "RUNNER_TEMP": temp.name,
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "runner",
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.actions.githubusercontent.com/id",
            "SETUP_KOMODO_CHANNEL": "dev",
        }
        for mock in (patch.dict(os.environ, environment), patch.object(setup, "request", self.respond)):
            mock.start()
            self.addCleanup(mock.stop)

    def publish(self, version, variant="default"):
        root = f"komodo-{version}-linux-amd64" + ("-substrate" if variant == "substrate" else "")
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
            for name in ("komodo", "komodoc"):
                script = f"#!/bin/sh\necho '{name} {version} {variant}'\n".encode()
                member = tarfile.TarInfo(root + "/" + name)
                member.mode = 0o755
                member.size = len(script)
                bundle.addfile(member, io.BytesIO(script))
        uri = f"{setup.FILES}/komodo/{version}/linux_x86_64"
        if variant == "substrate":
            uri += "/substrate"
        archive = archive.getvalue()
        sha = hashlib.sha256(archive).hexdigest()
        metadata = {"sha256": sha, "stripPrefix": root, "headers": {"Authorization": ["Bearer ticket"]}}
        self.releases[uri] = metadata, archive
        return uri

    def respond(self, url, bearer=None, data=None):
        if url.startswith("https://example.actions.githubusercontent.com/"):
            self.assertEqual(parse_qs(urlsplit(url).query)["audience"], [setup.AUTH])
            self.assertEqual(bearer, "runner")
            result = {"value": "identity"}
        elif url == setup.AUTH:
            self.assertEqual(parse_qs(data)[b"subject_token"], [b"identity"])
            result = {"access_token": "access"}
        elif data is not None:
            self.assertEqual(bearer, "access")
            self.grants.append(url)
            if not self.licensed or url not in self.releases:
                raise HTTPError(url, 403 if not self.licensed else 404, "denied", {}, None)
            result = self.releases[url][0]
        else:
            self.assertEqual(bearer, "ticket")
            self.downloads.append(url)
            return io.BytesIO(self.releases[url][1])
        return io.BytesIO(json.dumps(result).encode())

    def install(self, version, variant="default"):
        with patch.dict(os.environ, SETUP_KOMODO_VERSION=version, SETUP_KOMODO_VARIANT=variant):
            setup.main()

    def test_path_and_exact_version_selection(self):
        selections = [("0.1.39", "default"), ("0.2.1", "default"), ("0.2.1", "substrate")]
        uris = [self.publish(*selection) for selection in selections]
        for version, variant in selections + selections[:1]:
            self.install(version, variant)
            # The runner prepends each GITHUB_PATH entry for subsequent steps.
            env = dict(os.environ, PATH=os.pathsep.join(reversed(self.github_path.read_text().splitlines())))
            for name in ("komodo", "komodoc"):
                output = subprocess.check_output([name], env=env, text=True)
                self.assertEqual(output.strip(), f"{name} {version} {variant}")
        self.assertEqual(self.downloads, uris)
        self.assertEqual(self.grants, uris + uris[:1])

    def test_corrupt_cache_is_repaired(self):
        uri = self.publish("0.2.1")
        self.install("0.2.1")
        metadata, archive = self.releases[uri]
        cached = self.directory / "setup-komodo" / metadata["sha256"]
        cached.write_bytes(b"corrupt")
        self.install("0.2.1")
        self.assertEqual(cached.read_bytes(), archive)
        self.assertEqual(self.downloads, [uri, uri])

    def test_bad_download_is_never_installed(self):
        uri = self.publish("0.2.1")
        self.releases[uri] = self.releases[uri][0], b"bad download"
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.install("0.2.1")
        self.assertEqual(self.github_path.read_text(), "")
        self.assertEqual(list((self.directory / "setup-komodo").iterdir()), [])

    def test_license_required_on_cold_and_warm_cache(self):
        self.publish("0.2.1")
        for warm in (False, True):
            if warm:
                self.licensed = True
                self.install("0.2.1")
            before = self.github_path.read_text()
            self.licensed = False
            with self.assertRaises(HTTPError) as error:
                self.install("0.2.1")
            self.assertEqual(error.exception.code, 403)
            self.assertEqual(self.github_path.read_text(), before)
            self.assertEqual(len(self.downloads), int(warm))

    def test_unavailable_version_and_variant_do_not_fall_back(self):
        self.publish("0.2.1")
        for selection in [("0.2.2", "default"), ("0.2.1", "substrate")]:
            with self.assertRaises(HTTPError) as error:
                self.install(*selection)
            self.assertEqual(error.exception.code, 404)
        self.assertEqual(self.github_path.read_text(), "")
        self.assertFalse(self.downloads)
