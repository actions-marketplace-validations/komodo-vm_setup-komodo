"""Install an entitled Komodo bundle on a GitHub Actions runner."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import tarfile
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

AUTH = "https://auth.elide.cloud/token"
FILES = "https://api.elide.cloud/v1/bundles/files"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, bearer=None, data=None):
    headers = {"Authorization": "Bearer " + bearer} if bearer else {}
    return build_opener(NoRedirect()).open(Request(url, headers=headers, data=data), timeout=120)


def grant(uri):
    if not os.getenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN") or not os.getenv("ACTIONS_ID_TOKEN_REQUEST_URL"):
        raise ValueError("The job requires id-token: write.")
    endpoint = urlsplit(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"])
    if (endpoint.scheme != "https" or not (endpoint.hostname or "").endswith(".actions.githubusercontent.com")
            or endpoint.username or endpoint.password):
        raise ValueError("Unexpected GitHub OIDC endpoint.")
    query = dict(parse_qsl(endpoint.query), audience=AUTH)
    with request(endpoint._replace(query=urlencode(query)).geturl(), os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]) as r:
        identity = json.load(r)["value"]
    form = urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token_type": "urn:ietf:params:oauth:token-type:id_token",
        "subject_token": identity,
    }).encode()
    with request(AUTH, data=form) as r:
        token = json.load(r)["access_token"]
    with request(uri, token, data=b"") as r:
        return json.load(r)


def digest(file):
    h = hashlib.sha256()
    for chunk in iter(lambda: file.read(1024 * 1024), b""):
        h.update(chunk)
    file.seek(0)
    return h.hexdigest()


def unpack(file, stage, root):
    with tarfile.open(fileobj=file, mode="r:gz") as tar:
        for member in tar:
            path = Path(member.name)
            if not path.parts or path.parts[0] != root or ".." in path.parts:
                raise ValueError("Unexpected archive path.")
            dest = stage / path
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            elif member.isreg():
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out)
                dest.chmod(0o700 if member.mode & 0o111 else 0o600)
            else:
                raise ValueError("Unsupported archive entry.")
    home = stage / root
    for name in ("komodo", "komodoc"):
        if not (home / name).is_file() or not os.access(home / name, os.X_OK):
            raise ValueError("Missing executable " + name)
    return home


def install(version, channel, variant):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[.-][0-9A-Za-z.-]+)?", version) or len(version) > 128:
        raise ValueError("Specify an exact Komodo version.")
    if channel != "dev" or variant not in ("default", "substrate"):
        raise ValueError("Use channel dev and variant default or substrate.")
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise ValueError("The licensed catalog supports Linux x86-64 runners.")
    suffix = "/substrate" if variant == "substrate" else ""
    uri = f"{FILES}/komodo/{version}/linux_x86_64{suffix}"
    print(f"Authorizing Komodo {version} ({variant}) with Elide Cloud.", flush=True)
    metadata = grant(uri)
    sha = metadata["sha256"]
    root = metadata["stripPrefix"]
    if not re.fullmatch("[a-f0-9]{64}", sha) or root != f"komodo-{version}-linux-amd64{suffix.replace('/', '-')}":
        raise ValueError("Unexpected release metadata.")
    cache = Path(os.environ["RUNNER_TEMP"]) / "setup-komodo"
    cache.mkdir(mode=0o700, exist_ok=True)
    archive = cache / sha
    stage = Path(tempfile.mkdtemp(dir=cache))
    try:
        if archive.exists():
            with archive.open("rb") as file:
                if digest(file) == sha:
                    print("Using verified archive from the job cache.")
                    return unpack(file, stage, root)
            print("Cached archive failed verification. Downloading a fresh copy.")
        print("Downloading and verifying the release archive.")
        pending = stage / "download"
        with pending.open("x+b") as file:
            header, = metadata["headers"]["Authorization"]
            if not re.fullmatch(r"Bearer [A-Za-z0-9_.-]+", header):
                raise ValueError("Invalid artifact ticket.")
            with request(uri, header[7:]) as r:
                shutil.copyfileobj(r, file)
            file.seek(0)
            if digest(file) != sha:
                raise ValueError("Komodo archive SHA-256 mismatch.")
            home = unpack(file, stage, root)
        pending.replace(archive)
        return home
    except BaseException:
        shutil.rmtree(stage)
        raise


def main():
    home = install(*(os.environ["SETUP_KOMODO_" + key] for key in ("VERSION", "CHANNEL", "VARIANT")))
    with open(os.environ["GITHUB_PATH"], "a", encoding="utf-8") as path:
        print(home, file=path)
    print("Added komodo and komodoc to PATH for subsequent steps.")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as err:
        sys.exit(f"{urlsplit(err.url).hostname} returned HTTP {err.code}. Check the workload binding, license and release.")
    except (URLError, OSError, tarfile.TarError, KeyError, TypeError):
        sys.exit("Could not provision Komodo. Check runner connectivity and release configuration.")
    except ValueError as err:
        sys.exit(str(err))
