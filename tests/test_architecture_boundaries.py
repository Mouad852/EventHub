"""Static checks for framework-independent domain modules."""
import ast
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SERVICES = ("orders", "availability", "payments", "tickets", "identity", "dashboard", "notifications")
DISALLOWED_STDLIB = {"http", "socket", "sqlite3", "subprocess", "urllib"}


def domain_files():
    for service in SERVICES:
        app = ROOT / "services" / service / "app"
        module = app / "domain.py"
        directory = app / "domain"
        if module.exists():
            yield module
        if directory.is_dir():
            yield from sorted(directory.rglob("*.py"))


def application_files():
    for service in SERVICES:
        directory = ROOT / "services" / service / "app" / "application"
        if directory.is_dir():
            yield from sorted(directory.rglob("*.py"))


def assert_inward_imports(path, allowed_layers):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                assert node.level == 1, f"{path}: domain must not import from a parent layer"
                continue
            modules = [node.module or ""]
        else:
            continue
        for module in modules:
            top_level = module.split(".", 1)[0]
            assert (any(module == layer or module.startswith(layer + ".") for layer in allowed_layers) or
                    (top_level in sys.stdlib_module_names and top_level not in DISALLOWED_STDLIB)), (
                f"{path}: import {module!r} crosses an architecture boundary"
            )


@pytest.mark.parametrize("path", list(domain_files()), ids=lambda path: str(path.relative_to(ROOT)))
def test_domain_imports_do_not_depend_on_external_adapters(path):
    assert_inward_imports(path, ("app.domain",))


@pytest.mark.parametrize("path", list(application_files()), ids=lambda path: str(path.relative_to(ROOT)))
def test_application_imports_do_not_depend_on_external_adapters(path):
    assert_inward_imports(path, ("app.domain", "app.application"))


def test_every_service_has_a_domain_module():
    paths = list(domain_files())
    for service in SERVICES:
        assert any(path.is_relative_to(ROOT / "services" / service / "app") for path in paths), service


def test_every_service_has_application_modules():
    paths = list(application_files())
    for service in SERVICES:
        assert any(path.is_relative_to(ROOT / "services" / service / "app") for path in paths), service
