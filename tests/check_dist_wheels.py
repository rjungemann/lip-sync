"""Check the wheels bundled in per-platform extension packages.

Run with Blender's Python after ``blender --command extension build --split-platforms``:

    blender -b --factory-startup --python-exit-code 1 --python tests/check_dist_wheels.py -- dist/*.zip

Each package must hold at most one wheel per distribution and Python version (on macOS Blender installs
both an arch-specific and a ``universal2`` wheel, which then conflict), and the compiled dependencies must
exist for every Python version Blender ships: 3.11 for Blender 4.4 to 5.0, 3.13 for Blender 5.1 and later.
"""
import sys
import tomllib
import zipfile
from collections import defaultdict

NATIVE_DEPENDENCIES = ("cffi", "regex", "rpds_py")
PYTHON_TAGS = ("cp311", "cp313")

packages = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
errors = [] if packages else ["No packages given"]

for package in packages:
    with zipfile.ZipFile(package) as zf:
        manifest = tomllib.loads(zf.read("blender_manifest.toml").decode("utf-8"))
    generated = manifest["build"]["generated"]
    wheels = [wheel.rsplit("/", 1)[-1] for wheel in generated["wheels"]]

    by_dist_and_python = defaultdict(list)
    for wheel in wheels:
        dist, _version, *_build, python_tag, _abi, _platform = wheel[:-len(".whl")].split("-")
        by_dist_and_python[(dist.lower(), python_tag)].append(wheel)

    for (dist, python_tag), files in sorted(by_dist_and_python.items()):
        if len(files) > 1:
            errors.append(f"{package}: {len(files)} {python_tag} wheels for {dist}: {', '.join(files)}")
    for dist in NATIVE_DEPENDENCIES:
        for python_tag in PYTHON_TAGS:
            if (dist, python_tag) not in by_dist_and_python:
                errors.append(f"{package}: no {python_tag} wheel for {dist}")

    print(f"{package}: platforms={generated['platforms']} wheels={len(wheels)}", flush=True)

for error in errors:
    print(f"ERROR: {error}", flush=True)
sys.exit(1 if errors else 0)
