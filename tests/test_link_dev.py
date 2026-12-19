"""真实源码联接操作只在临时测试数据目录中进行。"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGES = ("signflow", "signflow-notes", "signflow-gacha", "signflow-token")


@pytest.fixture
def layout(tmp_path):
    script = tmp_path / "source" / "scripts" / "link_dev.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts/link_dev.py", script)
    for name in PACKAGES:
        package = tmp_path / "source" / "packages" / name
        package.mkdir(parents=True)
        (package / "pyproject.toml").write_bytes(b"# fixture\n")

    host = tmp_path / "host"
    (host / "app").mkdir(parents=True)
    plugins = host / "plugins"
    plugins.mkdir()

    def run(*args):
        return subprocess.run(
            [sys.executable, str(script), "--auto-mas", str(host), *args],
            capture_output=True,
            check=False,
        )

    return plugins, run


def test_unlink_preserves_existing_plugin_and_removes_created_links(layout):
    plugins, run = layout
    local = plugins / "signflow"
    local.mkdir()
    marker = local / "my-edit.txt"
    marker.write_bytes(b"before")

    assert run().returncode == 0
    created = [plugins / name for name in PACKAGES[1:]]
    assert all((link / "pyproject.toml").is_file() for link in created)
    result = run("--unlink")
    assert marker.is_file() and marker.read_bytes() == b"before"
    assert all(not os.path.lexists(link) for link in created)
    assert result.returncode != 0  # 普通目录不是联接，应明确报告。


def test_unlink_removes_all_four_links_but_not_sources(layout, tmp_path):
    plugins, run = layout
    assert run().returncode == 0
    assert run("--unlink").returncode == 0
    assert not list(plugins.iterdir())
    for name in PACKAGES:
        source = tmp_path / "source" / "packages" / name / "pyproject.toml"
        assert source.read_bytes() == b"# fixture\n"
