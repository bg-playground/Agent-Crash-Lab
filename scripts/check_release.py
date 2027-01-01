"""Validate release tags and detect duplicate publication of the same release."""
from pathlib import Path
import io
import json
import os
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zipfile


def wheel_commit(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("crashlab/_bundled/BUILD_COMMIT").decode("utf-8").strip()


def main():
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    ref_type = os.environ.get("GITHUB_REF_TYPE", "")
    releasing = event == "release" or (event == "push" and ref_type == "tag")

    if sys.argv[1] == "tag":
        if not releasing:
            print("Build-only run; nothing will be published.")
            return
        tag = os.environ.get("RELEASE_TAG", "")
        expected = "v" + project["version"]
        if tag != expected:
            raise SystemExit(f"Release tag {tag!r} does not match package version; expected {expected!r}.")
        print(f"Release tag {tag} matches package version.")
        return

    if sys.argv[1] == "duplicate":
        wheel = next(Path("dist").glob("*.whl"))
        local = wheel_commit(wheel.read_bytes())
        url = f"https://pypi.org/pypi/{project['name']}/{project['version']}/json"
        already = False
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                info = json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            info = None

        if info is not None:
            files = [f for f in info.get("urls", []) if f.get("filename") == wheel.name]
            if not files:
                raise SystemExit("This version already exists on PyPI without the expected wheel; refusing to publish.")
            download = files[0]["url"]
            parsed = urllib.parse.urlparse(download)
            if parsed.scheme != "https" or parsed.hostname != "files.pythonhosted.org":
                raise SystemExit("Unexpected PyPI download URL.")
            with urllib.request.urlopen(download, timeout=30) as response:
                existing = wheel_commit(response.read())
            if not local or local.endswith("-dirty") or existing != local:
                raise SystemExit(
                    f"Version {project['version']} already exists on PyPI from a different or dirty build. "
                    "Use a new version and tag."
                )
            already = True
            print(f"Version {project['version']} from the same commit is already on PyPI; skipping duplicate publication.")

        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write(f"publish={'false' if already else 'true'}" + chr(10))
        return

    raise SystemExit("Usage: check_release.py tag|duplicate")


if __name__ == "__main__":
    main()
