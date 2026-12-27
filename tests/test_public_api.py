"""Public API completeness and annotation checks (standard library only)."""

import dataclasses
import importlib
import inspect

import pytest

PUBLIC_MODULES = [
    "fastenough",
    "fastenough.dom",
    "fastenough.dom.forms",
    "fastenough.dom.state",
    "fastenough.css",
    "fastenough.css.protocols",
    "fastenough.css.values",
    "fastenough.css.properties",
    "fastenough.css.media",
    "fastenough.css.supports",
    "fastenough.css.serialize",
    "fastenough.css.selectors",
    "fastenough.css.stylesheet",
    "fastenough.css.cascade",
    "fastenough.css.document",
    "fastenough.renderer",
    "fastenough.renderer.geometry",
    "fastenough.renderer.boxes",
    "fastenough.renderer.page",
    "fastenough.renderer.hit",
    "fastenough.renderer.cellwidth",
    "fastenough.renderer.colors",
    "fastenough.renderer.grid",
    "fastenough.renderer.terminal_safe",
    "fastenough.js",
    "fastenough.js.api",
    "fastenough.js.api.engine",
    "fastenough.js.api.errors",
    "fastenough.js.api.hooks",
    "fastenough.js.api.limits",
    "fastenough.js.api.strings",
    "fastenough.js.api.values",
    "fastenough.driver.navigator",
    "fastenough.driver.page",
    "fastenough.driver.pages",
    "fastenough.ui.dump",
    "fastenough.renderer.display_list",
    "fastenough.renderer.paint",
    "fastenough.renderer.fonts.metrics",
    "fastenough.renderer.fonts.bitmap",
    "fastenough.renderer.fonts.truetype",
    "fastenough.renderer.backends.text",
    "fastenough.renderer.backends.cellart",
    "fastenough.renderer.backends.raster",
    "fastenough.renderer.vector",
    "fastenough.renderer.images",
    "fastenough.renderer.images.bmp",
    "fastenough.renderer.images.decoder",
    "fastenough.renderer.images.frames",
    "fastenough.renderer.images.gif",
    "fastenough.renderer.images.png",
    "fastenough.renderer.terminal",
    "fastenough.net",
    "fastenough.sandbox",
    "fastenough.utils.data_url",
    "fastenough.utils.encoding",
    "fastenough.utils.forms",
    "fastenough.utils.microsyntax",
    "fastenough.utils.progress",
    "fastenough.utils.resource",
    "fastenough.utils.url",
]

_CHECKED_DUNDERS = frozenset(
    {
        "__init__",
        "__iter__",
        "__len__",
        "__contains__",
        "__getitem__",
        "__bool__",
        "__str__",
        "__repr__",
        "__eq__",
        "__hash__",
    }
)
_DATACLASS_DUNDERS = frozenset(
    {
        "__init__",
        "__repr__",
        "__eq__",
        "__hash__",
        "__lt__",
        "__le__",
        "__gt__",
        "__ge__",
    }
)


def _check_callable_annotations(qualname: str, fn: object, errors: list[str]) -> None:
    sig = inspect.signature(fn)  # type: ignore[arg-type]
    params = list(sig.parameters.values())
    if params and params[0].name in ("self", "cls"):
        params = params[1:]
    missing = [p.name for p in params if p.annotation is inspect.Parameter.empty]
    if sig.return_annotation is inspect.Signature.empty:
        missing.append("return")
    if missing:
        errors.append(f"{qualname}: missing annotations for {', '.join(missing)}")


@pytest.mark.parametrize("module_name", PUBLIC_MODULES)
def test_module_has_valid_all(module_name: str) -> None:
    mod = importlib.import_module(module_name)
    all_names = getattr(mod, "__all__", None)
    assert isinstance(all_names, list), f"{module_name} is missing __all__"
    missing = [name for name in all_names if not hasattr(mod, name)]
    assert not missing, f"{module_name}.__all__ lists missing names: {missing}"


@pytest.mark.parametrize("module_name", PUBLIC_MODULES)
def test_public_callables_are_annotated(module_name: str) -> None:
    mod = importlib.import_module(module_name)
    errors: list[str] = []

    for name in mod.__all__:
        obj = getattr(mod, name)
        if inspect.ismodule(obj):
            continue
        if inspect.isfunction(obj):
            _check_callable_annotations(f"{module_name}.{name}", obj, errors)
            continue
        if not inspect.isclass(obj):
            continue

        is_dc = dataclasses.is_dataclass(obj)
        for attr_name, raw in obj.__dict__.items():
            if attr_name.startswith("_") and attr_name not in _CHECKED_DUNDERS:
                continue
            if isinstance(raw, property):
                for part, prop_fn in (("fget", raw.fget), ("fset", raw.fset)):
                    if prop_fn is not None:
                        _check_callable_annotations(
                            f"{module_name}.{name}.{attr_name}({part})", prop_fn, errors
                        )
                continue
            if isinstance(raw, (classmethod, staticmethod)):
                fn = raw.__func__
            elif inspect.isfunction(raw):
                fn = raw
            else:
                continue
            if (
                is_dc
                and attr_name in _DATACLASS_DUNDERS
                and inspect.unwrap(fn).__code__.co_filename.startswith("<")
            ):
                continue
            if getattr(obj, "_is_protocol", False) and fn.__module__ == "typing":
                continue
            _check_callable_annotations(f"{module_name}.{name}.{attr_name}", fn, errors)

    assert not errors, "\n".join(errors)
