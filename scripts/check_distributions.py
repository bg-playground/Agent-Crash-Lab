"""Check that release distributions contain only the intended files and metadata."""
from email.parser import BytesParser
from pathlib import Path
import sys
import tomllib
import tarfile
import zipfile

dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist")
root = Path(__file__).resolve().parents[1]
wheels = list(dist.glob("*.whl"))
sdists = list(dist.glob("*.tar.gz"))
assert len(wheels) == 1 and len(sdists) == 1, (wheels, sdists)

base = {f"crashlab/{p.name}" for p in (root / "crashlab").glob("*.py")}
bundled = (
    "campaign_evidence.py",
    "campaign_report.py",
    "m2_evidence.py",
    "reliability_stats.py",
)
expected = base | {f"crashlab/_bundled/{n}" for n in (*bundled, "__init__.py", "BUILD_COMMIT")}

with zipfile.ZipFile(wheels[0]) as z:
    names = set(z.namelist())
    package = {n for n in names if not n.split("/")[0].endswith(".dist-info")}
    assert package == expected, {"unexpected": sorted(package - expected), "missing": sorted(expected - package)}
    metadata_files = names - package
    allowed_meta = {"METADATA", "WHEEL", "RECORD", "entry_points.txt", "top_level.txt", "licenses/LICENSE"}
    assert {n.split("/", 1)[1] for n in metadata_files} <= allowed_meta, metadata_files
    meta_name = next(n for n in metadata_files if n.endswith("/METADATA"))
    raw = z.read(meta_name).decode("utf-8").replace("\r\n", "\n")
    header, _, description = raw.partition("\n\n")
    meta = BytesParser().parsebytes(header.encode("utf-8"))
    assert meta["Name"] == "agent-crash-lab"
    assert meta["Version"] == tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    assert meta["Requires-Python"] == ">=3.11"
    assert meta["License-Expression"] == "MIT"
    assert meta["Description-Content-Type"] == "text/markdown"
    assert description.strip() == (root / "README.md").read_text().strip()
    required = [d for d in meta.get_all("Requires-Dist", []) if "extra ==" not in d]
    assert not required, required
    for n in bundled:
        assert z.read(f"crashlab/_bundled/{n}") == (root / "projects/agent-crash-lab-m1" / n).read_bytes()
    entry = next(n for n in metadata_files if n.endswith("/entry_points.txt"))
    assert "crashlab = crashlab.cli:main" in z.read(entry).decode()

with tarfile.open(sdists[0]) as t:
    names = set()
    for member in t.getmembers():
        if member.isfile():
            names.add(member.name.split("/", 1)[1])
    allowed = expected | {
        "README.md", "LICENSE", "pyproject.toml", "MANIFEST.in", "_build_backend.py",
        "PKG-INFO", "setup.cfg",
        *{f"agent_crash_lab.egg-info/{n}" for n in (
            "PKG-INFO", "SOURCES.txt", "dependency_links.txt", "entry_points.txt",
            "requires.txt", "top_level.txt",
        )},
    }
    assert names <= allowed, {"unexpected": sorted(names - allowed)}
    assert expected <= names, {"missing": sorted(expected - names)}

for p in [*wheels, *sdists]:
    assert p.stat().st_size < 1_000_000, (p, p.stat().st_size)
    print(f"{p.name}: {p.stat().st_size:,} bytes")
print("Distribution contents and metadata are valid.")
