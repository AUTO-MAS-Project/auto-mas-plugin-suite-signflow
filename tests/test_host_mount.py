"""插件面板必须能被目标宿主的 ``MountedFrontend`` 按 panelApi 2 装载。

宿主只认包内 ``ui/manifest.json``；这里直接调用宿主的装载与资源分发逻辑，
避免两边契约漂移。旧宿主没有 panelApi 2 时直接失败，不能再跳过，
否则 beta.1 这类不兼容宿主会被误判为通过。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest
from app.plugin import calls, frontend

signflow = pytest.importorskip("signflow")

MountedFrontend = frontend.MountedFrontend
CallGate = calls.CallGate


def _package_dir() -> Path:
    return Path(signflow.__file__).resolve().parent


def _require_v2_panel_support(tmp_path: Path) -> None:
    """用宿主自己的装载行为确认它支持 panelApi 2，而不是检查源码字符串。

    旧宿主（只支持 panelApi 1 / 旧 manifest 结构）装载 v2 清单会产生诊断或缺少
    页面；这里构造一份 panelApi=1 的最小清单验证当前宿主确实会拒绝它。
    """

    package = tmp_path / "probe"
    ui = package / "ui"
    ui.mkdir(parents=True)
    (ui / "panel.js").write_text("console.log('probe');", encoding="utf-8")
    (ui / "manifest.json").write_text(
        json.dumps(
            {
                "manifestVersion": 1,
                "pages": {"workbench": {"web": {"entry": "panel.js", "panelApi": 1}}},
                "bindings": [{"surface": "tools", "page": "workbench"}],
            }
        ),
        encoding="utf-8",
    )
    probed = MountedFrontend.load(
        package,
        "probe",
        None,
        None,
        CallGate(),
        **(
            {"tool": True}
            if "tool" in inspect.signature(MountedFrontend.load).parameters
            else {}
        ),
    )

    assert probed is not None
    assert "workbench" not in probed.pages
    assert any("panelApi" in item for item in probed.diagnostics)


def test_panel_css_stays_inside_host_plugin_root() -> None:
    """面板样式只能在宿主插件根内生效，不能用裸通配规则碰宿主控件。

    规范红线 7 要求整份样式包在 @scope (.mas-plugin-root[data-plugin-id='signflow']) 内；
    同时不接受把根选择器拼在每个选择器前的旧前缀写法。
    """

    import re

    css = (_package_dir() / "ui" / "panel.css").read_text(encoding="utf-8")
    assert ".signflow-panel *" not in css
    assert "declarative-field-grid" not in css
    # 整份样式只有一个顶层 @scope 块，且作用域限定在宿主插件根。
    stripped = css.strip()
    assert stripped.startswith(
        "@scope (.mas-plugin-root[data-plugin-id='signflow']) {"
    ), "样式必须整份包在 @scope (.mas-plugin-root[data-plugin-id='signflow']) 内"
    assert stripped.endswith("}")
    # 不能用旧的长前缀写法把根选择器拼在每个选择器前。
    assert '.mas-plugin-root[data-plugin-id="signflow"] .signflow-panel' not in css
    # 禁止直接覆盖 :root/html/body；.ant-* 必须在 @scope 内且带插件根前缀。
    assert not re.search(r"(?:^|\n)\s*(?::root|html|body)\s*\{", stripped)


def test_manifest_loads_without_diagnostics(tmp_path: Path) -> None:
    _require_v2_panel_support(tmp_path)
    mounted = MountedFrontend.load(
        _package_dir(),
        "signflow",
        None,
        None,
        CallGate(),
        **(
            {"tool": True}
            if "tool" in inspect.signature(MountedFrontend.load).parameters
            else {}
        ),
    )

    assert mounted is not None
    assert mounted.diagnostics == []
    assert mounted.revision
    assert "workbench" in mounted.pages
    assert "settings" not in mounted.pages
    assert {"panel.js", "panel.css"} <= set(mounted._assets)
    # 日常便笺背景随包分发，由宿主按 ui/<revision>/<asset> 提供。
    for game in ("arknights", "endfield", "genshin", "star-rail", "zenless"):
        asset = f"assets/community-notes/{game}-background.webp"
        assert asset in mounted._assets, asset
    assert [binding.surface for binding in mounted.bindings] == ["tools"]


def test_page_served_at_canonical_url(tmp_path: Path) -> None:
    _require_v2_panel_support(tmp_path)
    from starlette.requests import Request

    mounted = MountedFrontend.load(
        _package_dir(),
        "signflow",
        None,
        None,
        CallGate(),
        **(
            {"tool": True}
            if "tool" in inspect.signature(MountedFrontend.load).parameters
            else {}
        ),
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
    assert b"panel.requestLocal" in script.body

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
