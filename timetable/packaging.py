"""Packaging-time release-gate checks (docs/specs/FEAT-070.md §2.3).

Not part of the ordinary pytest suite's logic layer (validation/views/
operations/exports) -- a property check run at P7 packaging time, the
same way `flet pack` itself is a P7 action, not a per-commit one.
"""

from __future__ import annotations

import ast
from pathlib import Path

_FORBIDDEN_NETWORK_MODULES = {
    "requests",
    "urllib",
    "http",
    "socket",
    "smtplib",
    "ftplib",
    "websocket",
    "httpx",
}


def check_no_network_imports(package_dir: str) -> list[str]:
    """docs/specs/FEAT-070.md §2.3. Walks every .py file under package_dir,
    parses it with ast, and collects any top-level import naming a module
    in _FORBIDDEN_NETWORK_MODULES. Returns the list of violating module
    names found -- empty means clean. Exact top-level module-name
    comparison only, never substring matching, so e.g. a local module
    named `mysocket_utils` never false-positives against `socket`.
    """
    violations: list[str] = []
    for path in Path(package_dir).rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        imported_modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_modules.update(
                    alias.name.split(".")[0] for alias in node.names
                )
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.add(node.module.split(".")[0])
        violations.extend(sorted(imported_modules & _FORBIDDEN_NETWORK_MODULES))
    return violations
