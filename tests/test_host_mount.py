"""插件面板必须能被目标宿主的 ``MountedFrontend`` 按 panelApi 2 装载。

宿主只认包内 ``ui/manifest.json``；这里直接调用宿主的装载与资源分发逻辑，
避免两边契约漂移。旧宿主没有 panelApi 2 时直接失败，不能再跳过，
否则 beta.1 这类不兼容宿主会被误判为通过。
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from app.plugin import calls, frontend

signflow = pytest.importorskip("signflow")

MountedFrontend = frontend.MountedFrontend
CallGate = calls.CallGate


def _package_dir() -> Path:
    return Path(signflow.__file__).resolve().parent


def _require_v2_panel_support() -> None:
    """宿主必须已经提供 panelApi 2，否则本插件的面板契约不成立。"""

    source = inspect.getsource(MountedFrontend._read_pages)
    if "panelApi != 2" not in source:
        pytest.fail("宿主仍使用 panelApi=1 的 HTML 面板，不能安装本插件的 v2 面板")


def test_panel_css_stays_inside_host_plugin_root() -> None:
    """面板样式只能在宿主插件根内生效，不能用裸通配规则碰宿主控件。"""

    css = (_package_dir() / "ui" / "panel.css").read_text(encoding="utf-8")
    assert ".signflow-panel *" not in css
    assert "declarative-field-grid" not in css
    unprefixed = css.replace(
        '.mas-plugin-root[data-plugin-id="signflow"] .signflow-panel',
        "",
    )
    assert ".signflow-panel" not in unprefixed


def test_manifest_loads_without_diagnostics() -> None:
    _require_v2_panel_support()
    mounted = MountedFrontend.load(
        _package_dir(), "signflow", None, None, CallGate(), tool=True
    )

    assert mounted is not None
    assert mounted.diagnostics == []
    assert mounted.revision
    assert "workbench" in mounted.pages
    assert "settings" not in mounted.pages
    assert {"panel.js", "panel.css"} <= set(mounted._assets)
    assert [binding.surface for binding in mounted.bindings] == ["tools"]


def test_page_served_at_canonical_url() -> None:
    _require_v2_panel_support()
    from starlette.requests import Request

    mounted = MountedFrontend.load(
        _package_dir(), "signflow", None, None, CallGate(), tool=True
    )
    prefix = "/api/plugin/signflow"
    revision = mounted.revision

    def request_for(path: str) -> Request:
        return Request(
            {
                "type": "http",
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "server": ("127.0.0.1", 36164),
                "client": ("127.0.0.1", 1234),
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "headers": [],
            }
        )

    script_path = f"{prefix}/ui/{revision}/panel.js"
    script = mounted.asset_response(
        revision=revision,
        asset="panel.js",
        prefix=prefix,
        request=request_for(script_path),
    )
    assert script.status_code == 200
    assert b"__AUTO_MAS_PLUGIN_MODULE__" in script.body
    assert b"panel.request" in script.body

    style_path = f"{prefix}/ui/{revision}/panel.css"
    style = mounted.asset_response(
        revision=revision,
        asset="panel.css",
        prefix=prefix,
        request=request_for(style_path),
    )
    assert style.status_code == 200
    assert b".signflow-panel" in style.body

    assert (
        mounted.asset_response(
            revision="stale",
            asset="panel.js",
            prefix=prefix,
            request=request_for(script_path),
        ).status_code
        == 404
    )
