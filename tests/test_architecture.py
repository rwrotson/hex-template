import sys
from typing import Final

import grimp
import pytest

PACKAGE: Final[str] = "app"
FEATURES: Final[frozenset[str]] = frozenset({"todos"})
COMPOSITION: Final[str] = "app.bootstrap"
PURE_LAYERS: Final[tuple[str, ...]] = ("app.domain", "app.application")


@pytest.fixture(scope="module")
def graph() -> grimp.ImportGraph:
    return grimp.build_graph(PACKAGE, include_external_packages=True)


def is_feature(module: str) -> bool:
    """A module belongs to a feature when a package or module in its path is named after it.

    A name such as `todos_history` (the feature name and an underscore suffix) counts as well.
    """
    return any(
        part == feature or part.startswith(f"{feature}_")
        for part in module.split(".")
        for feature in FEATURES
    )


def is_composition(module: str) -> bool:
    return module == COMPOSITION or module.startswith(f"{COMPOSITION}.")


def test_platform_modules_do_not_import_features(graph: grimp.ImportGraph) -> None:
    violations = sorted(
        f"{module} imports {imported}"
        for module in graph.modules
        if module.startswith(f"{PACKAGE}.")
        and not is_feature(module)
        and not is_composition(module)
        for imported in graph.find_modules_directly_imported_by(module)
        if imported.startswith(f"{PACKAGE}.") and is_feature(imported)
    )

    assert violations == []


@pytest.mark.parametrize("layer", PURE_LAYERS)
def test_inner_layers_import_only_the_standard_library(
    graph: grimp.ImportGraph, layer: str
) -> None:
    external = sorted(
        f"{module} imports {imported}"
        for module in graph.find_children(layer) | graph.find_descendants(layer)
        for imported in graph.find_modules_directly_imported_by(module)
        if not imported.startswith(f"{PACKAGE}.")
        and imported.split(".")[0] not in sys.stdlib_module_names
    )

    assert external == []
