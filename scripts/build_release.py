"""Release build, packaging, cross-compilation, and provenance generator (Packet 15.4).

Produces reproducible artifacts in dist/:
1. Python source distribution (.tar.gz) and wheel (.whl) via uv build.
2. Go TUI client binaries cross-compiled for Windows, Linux, and macOS.
3. Cryptographic SHA-256 manifest (dist/SHA256SUMS.txt).
4. Validates semantic versioning consistency across package files.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = REPO_ROOT / "dist"
CLIENTS_TUI_DIR = REPO_ROOT / "clients" / "tui"
MIN_RELEASE_GO = (1, 27, 5)


def verify_release_go_version() -> None:
    """Require a patched compiler before building distributable binaries."""
    env = dict(os.environ, GOTOOLCHAIN="local")
    output = subprocess.check_output(
        ["go", "env", "GOVERSION"],  # noqa: S607
        cwd=CLIENTS_TUI_DIR,
        env=env,
        text=True,
    ).strip()
    version = re.fullmatch(r"go(\d+)\.(\d+)\.(\d+)", output)
    if version is None or tuple(map(int, version.groups())) < MIN_RELEASE_GO:
        raise RuntimeError(
            f"Release builds require Go 1.27.5 or newer (GO-2026-7038). Found {output}."
        )


def verify_version_consistency() -> str:
    """Ensure pyproject.toml, unsql.__version__, and unsql.cli.__version__ match."""
    pyproject_path = REPO_ROOT / "pyproject.toml"
    with open(pyproject_path, "rb") as f:
        data = tomllib.load(f)
    version = data["project"]["version"]

    cli_path = REPO_ROOT / "src" / "unsql" / "cli.py"
    cli_text = cli_path.read_text(encoding="utf-8")
    if f'__version__ = "{version}"' not in cli_text:
        msg = "CLI __version__ mismatch"
        raise ValueError(msg)

    init_path = REPO_ROOT / "src" / "unsql" / "__init__.py"
    if init_path.exists():
        init_text = init_path.read_text(encoding="utf-8")
        if "__version__" in init_text and f'__version__ = "{version}"' not in init_text:
            msg = "unsql.__init__ mismatch"
            raise ValueError(msg)

    return str(version)


def build_python_distribution() -> list[Path]:
    """Build Python wheel and sdist using uv build."""
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    cmd = ["uv", "build", "--out-dir", str(DIST_DIR)]
    res = subprocess.run(  # noqa: S603
        cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, check=False
    )
    if res.returncode != 0:
        sys.stderr.write(f"uv build failed: {res.stderr}\n")
        raise RuntimeError("Failed to build Python distribution")

    artifacts = []
    for f in DIST_DIR.iterdir():
        if f.suffix in (".whl", ".gz"):
            artifacts.append(f)
    return artifacts


def build_go_binaries() -> list[Path]:
    """Cross-compile the Go terminal UI client for supported platforms."""
    targets = [
        ("windows", "amd64", "unsql-tui.exe"),
        ("windows", "amd64", "unsql-tui-windows-amd64.exe"),
        ("linux", "amd64", "unsql-tui-linux-amd64"),
        ("darwin", "arm64", "unsql-tui-darwin-arm64"),
        ("darwin", "amd64", "unsql-tui-darwin-amd64"),
    ]
    built_paths = []
    env_base = dict(os.environ)
    env_base["GOTOOLCHAIN"] = "local"

    for goos, goarch, out_name in targets:
        out_path = DIST_DIR / out_name
        env = dict(env_base)
        env["GOOS"] = goos
        env["GOARCH"] = goarch
        cmd = ["go", "build", "-trimpath", "-ldflags=-s -w", "-o", str(out_path), "."]
        res = subprocess.run(  # noqa: S603
            cmd, cwd=str(CLIENTS_TUI_DIR), env=env, capture_output=True, text=True, check=False
        )
        if res.returncode != 0:
            sys.stderr.write(f"Go build failed for {goos}/{goarch}: {res.stderr}\n")
            raise RuntimeError(f"Failed to build Go binary for {goos}/{goarch}")
        built_paths.append(out_path)

    return built_paths


def generate_sha256_sums(artifacts: list[Path]) -> Path:
    """Generate SHA256SUMS.txt manifest for all release artifacts."""
    manifest_path = DIST_DIR / "SHA256SUMS.txt"
    lines = []
    # Deduplicate and sort by filename
    unique_artifacts = sorted({p.resolve(): p for p in artifacts}.values(), key=lambda p: p.name)
    for p in unique_artifacts:
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        lines.append(f"{h}  {p.name}")

    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_path


def main() -> None:
    verify_release_go_version()
    version = verify_version_consistency()
    print(f"Building UNSQL Release v{version}...")

    py_artifacts = build_python_distribution()
    print(f"Built {len(py_artifacts)} Python artifacts.")

    go_artifacts = build_go_binaries()
    print(f"Built {len(go_artifacts)} Go TUI binaries.")

    all_artifacts = [*py_artifacts, *go_artifacts]
    manifest = generate_sha256_sums(all_artifacts)
    print(f"Generated SHA256 manifest: {manifest}")
    print(manifest.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
