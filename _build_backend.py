"""Setuptools build backend that bundles the canonical evidence modules."""

from pathlib import Path
import shutil
import subprocess

from setuptools import build_meta as _setuptools

ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT / "crashlab" / "_bundled"
MODULES = (
    "campaign_evidence.py",
    "campaign_report.py",
    "m2_evidence.py",
    "reliability_stats.py",
)


def _git(*args):
    return subprocess.run(
        ["git", "-C", str(ROOT), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout.strip()


def _prepare():
    source = ROOT / "projects" / "agent-crash-lab-m1"
    if (source / "campaign_evidence.py").is_file():
        BUNDLE.mkdir(parents=True, exist_ok=True)
        with (BUNDLE / "__init__.py").open("w", encoding="utf-8") as init:
            print("# Evidence and reporting modules copied at build time.", file=init)
        for name in MODULES:
            shutil.copyfile(source / name, BUNDLE / name)

        commit = ""
        try:
            if Path(_git("rev-parse", "--show-toplevel")).resolve() == ROOT:
                commit = _git("rev-parse", "HEAD")
                if _git("status", "--porcelain", "--untracked-files=no"):
                    commit += "-dirty"
        except (OSError, subprocess.SubprocessError):
            commit = ""
        (BUNDLE / "BUILD_COMMIT").write_text(commit, encoding="utf-8")

    missing = [name for name in MODULES if not (BUNDLE / name).is_file()]
    if missing:
        raise FileNotFoundError("Missing evidence modules: " + ", ".join(missing))


def _hook(name):
    delegate = getattr(_setuptools, name)

    def call(*args, **kwargs):
        _prepare()
        if name in ("build_wheel", "build_editable"):
            # Do not carry files left over from a previous setuptools build.
            previous = ROOT / "build" / "lib"
            if previous.exists():
                shutil.rmtree(previous)
        return delegate(*args, **kwargs)

    call.__name__ = name
    return call


for _name in (
    "build_sdist",
    "build_wheel",
    "build_editable",
    "prepare_metadata_for_build_wheel",
    "prepare_metadata_for_build_editable",
    "get_requires_for_build_wheel",
    "get_requires_for_build_sdist",
    "get_requires_for_build_editable",
):
    globals()[_name] = _hook(_name)
