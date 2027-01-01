#   SignFlow: AUTO-MAS 游戏社区核心插件
#   Copyright © 2025-2026 AUTO-MAS Team

#   This file is part of SignFlow.

#   SignFlow is free software: you can redistribute it and/or modify
#   it under the terms of the GNU Affero General Public License as
#   published by the Free Software Foundation, either version 3 of the
#   License, or (at your option) any later version.

"""验证码缺依赖时降级为可读的人工验证提示。"""

from __future__ import annotations

import builtins
from typing import Any

import pytest
from signflow_token.captcha import CaptchaError, slide, utils
from signflow_token.captcha.image import open_captcha_image


def _block_imports(monkeypatch: Any, prefixes: tuple[str, ...]) -> None:
    real_import = builtins.__import__

    def blocked(name: str, *args: Any, **kwargs: Any):
        if any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes):
            raise ModuleNotFoundError(f"No module named '{name}'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)


def test_missing_pycryptodome_in_geetest_m_raises_captcha_error(
    monkeypatch: Any,
) -> None:
    _block_imports(monkeypatch, ("Crypto",))

    with pytest.raises(CaptchaError) as info:
        utils.geetest_m({"setLeft": 10})

    assert "人工验证" in str(info.value)
    assert "pycryptodome" in str(info.value)


def test_missing_pycryptodome_in_rsa_encryption_raises_captcha_error(
    monkeypatch: Any,
) -> None:
    _block_imports(monkeypatch, ("Crypto",))

    with pytest.raises(CaptchaError) as info:
        utils.geetest_rsa_enc("key")

    assert "人工验证" in str(info.value)


def test_missing_pillow_in_image_open_and_icon_compose_raises_captcha_error(
    monkeypatch: Any,
) -> None:
    _block_imports(monkeypatch, ("PIL",))

    with pytest.raises(CaptchaError) as opened:
        with open_captcha_image(b"not-an-image"):
            pass
    with pytest.raises(CaptchaError) as composed:
        slide.compose_icons(b"background", [b"icon"])

    assert "人工验证" in str(opened.value)
    assert "Pillow" in str(opened.value)
    assert "人工验证" in str(composed.value)
    assert "Pillow" in str(composed.value)


def test_missing_slide_dependencies_is_reported_before_download(
    monkeypatch: Any,
) -> None:
    """依赖预检只检查模块可用性，不触发网络或云码请求。"""

    import importlib.util

    real_find_spec = importlib.util.find_spec

    def blocked_find_spec(name: str, *args: Any, **kwargs: Any):
        if name in {"cv2", "numpy", "PIL"}:
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", blocked_find_spec)

    with pytest.raises(CaptchaError) as info:
        slide.ensure_slide_dependencies()
    with pytest.raises(CaptchaError) as icons:
        slide.ensure_icon_dependencies()

    assert "人工验证" in str(info.value)
    assert "人工验证" in str(icons.value)
