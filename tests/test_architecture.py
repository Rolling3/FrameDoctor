"""Clean Architecture guard: dependencies must point inward only.

domain <- application <- infrastructure <- presentation

The domain layer must also stay free of I/O modules.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = "framedoctor"
SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / PACKAGE

LAYERS = ("domain", "application", "infrastructure", "presentation")

# A layer may import itself and every layer listed for it here.
ALLOWED = {
    "domain": {"domain"},
    "application": {"domain", "application"},
    "infrastructure": {"domain", "application", "infrastructure"},
    "presentation": {"domain", "application", "infrastructure", "presentation"},
}

# Modules that perform I/O or touch the operating system. The domain layer is pure.
DOMAIN_FORBIDDEN_MODULES = {
    "ctypes",
    "glob",
    "io",
    "os",
    "psutil",
    "pynvml",
    "shutil",
    "socket",
    "subprocess",
    "tempfile",
    "winreg",
}
# Pure paths do no I/O; everything else from pathlib (and "import pathlib") is forbidden.
PURE_PATH_NAMES = {"PurePath", "PureWindowsPath", "PurePosixPath"}


def _module_of(path: Path, root: Path) -> list[str]:
    rel = path.relative_to(root.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return parts


def _imports(path: Path, root: Path) -> list[tuple[str, str | None]]:
    """Return (absolute module, imported name or None) for every import in a file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    module_parts = _module_of(path, root)
    package_parts = module_parts if path.name == "__init__.py" else module_parts[:-1]
    found: list[tuple[str, str | None]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((alias.name, None) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package_parts[: len(package_parts) - (node.level - 1)]
                target = ".".join(base + ([node.module] if node.module else []))
            else:
                target = node.module or ""
            found.extend((target, alias.name) for alias in node.names)
    return found


def _layer_of(module: str) -> str | None:
    parts = module.split(".")
    if len(parts) >= 2 and parts[0] == PACKAGE and parts[1] in LAYERS:
        return parts[1]
    return None


def find_violations(root: Path) -> list[str]:
    violations: list[str] = []
    for layer in LAYERS:
        layer_dir = root / layer
        if not layer_dir.is_dir():
            continue
        for path in sorted(layer_dir.rglob("*.py")):
            rel = path.relative_to(root.parent)
            for module, name in _imports(path, root):
                # "from framedoctor import infrastructure" names the layer in the
                # imported name, not in the module, so check both spellings.
                candidates = [module] + ([f"{module}.{name}"] if name and name != "*" else [])
                for candidate in candidates:
                    target_layer = _layer_of(candidate)
                    if target_layer and target_layer not in ALLOWED[layer]:
                        violations.append(f"{rel}: {layer} imports {candidate}")
                        break
                if layer == "domain":
                    top = module.split(".")[0]
                    if top in DOMAIN_FORBIDDEN_MODULES:
                        violations.append(f"{rel}: domain imports I/O module {module}")
                    if module == "pathlib" and name not in PURE_PATH_NAMES:
                        violations.append(f"{rel}: domain imports I/O module pathlib")
    return violations


def test_real_source_tree_respects_layer_rules() -> None:
    assert SRC_ROOT.is_dir()
    assert find_violations(SRC_ROOT) == []


@pytest.mark.parametrize(
    ("layer", "source", "expected"),
    [
        ("domain", "from framedoctor.application import x\n", "domain imports framedoctor.application"),
        ("domain", "import subprocess\n", "domain imports I/O module subprocess"),
        ("domain", "from pathlib import Path\n", "domain imports I/O module pathlib"),
        ("domain", "from ..infrastructure import y\n", "domain imports framedoctor.infrastructure"),
        ("application", "from framedoctor.presentation.cli import main\n", "application imports"),
        ("infrastructure", "import framedoctor.presentation\n", "infrastructure imports"),
        ("domain", "from framedoctor import infrastructure\n", "domain imports framedoctor.infrastructure"),
        ("domain", "from .. import application\n", "domain imports framedoctor.application"),
        ("application", "def f():\n    from framedoctor.presentation import cli\n", "application imports"),
        ("domain", "import pathlib\n", "domain imports I/O module pathlib"),
    ],
)
def test_checker_reports_violations(tmp_path: Path, layer: str, source: str, expected: str) -> None:
    root = tmp_path / PACKAGE
    (root / layer).mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / layer / "__init__.py").write_text("", encoding="utf-8")
    (root / layer / "bad.py").write_text(source, encoding="utf-8")
    violations = find_violations(root)
    assert any(expected in v for v in violations), violations


@pytest.mark.parametrize(
    ("layer", "source"),
    [
        ("domain", "from pathlib import PurePath\nfrom dataclasses import dataclass\n"),
        ("application", "from framedoctor.domain import x\n"),
        ("infrastructure", "import subprocess\nfrom framedoctor.application import y\n"),
        ("presentation", "from framedoctor.infrastructure import z\n"),
    ],
)
def test_checker_accepts_inward_dependencies(tmp_path: Path, layer: str, source: str) -> None:
    root = tmp_path / PACKAGE
    (root / layer).mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / layer / "__init__.py").write_text("", encoding="utf-8")
    (root / layer / "ok.py").write_text(source, encoding="utf-8")
    assert find_violations(root) == []
