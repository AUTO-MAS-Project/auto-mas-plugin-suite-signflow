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
    original = Path(__file__).resolve().parents[1] / "scripts" / "link_dev.py"
    repo = tmp_path / "source"
    other = tmp_path / "other-source"
    for root in (repo, other):
        script = root / "scripts" / "link_dev.py"
        script.parent.mkdir(parents=True)
        shutil.copyfile(original, script)
        for name in PACKAGES:
            package = root / "packages" / name
            package.mkdir(parents=True)
            (package / "pyproject.toml").write_bytes(b"# fixture\n")

    host = tmp_path / "host"
    (host / "app").mkdir(parents=True)
    plugins = host / "plugins"
    plugins.mkdir()

    def run(*args, root=repo):
        return subprocess.run(
            [
                sys.executable,
                str(root / "scripts" / "link_dev.py"),
                "--auto-mas",
                str(host),
                *args,
            ],
            env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True,
            check=False,
        )

    return repo, other, plugins, run


@pytest.mark.parametrize("kind", ("directory", "file"))
def test_unlink_preserves_existing_repo_directory_or_file(layout, kind):
    repo, _, plugins, run = layout
    target = plugins / repo.name
    if kind == "directory":
        target.mkdir()
        marker = target / "my-edit.txt"
    else:
        marker = target
    marker.write_bytes(b"before")

    assert run("--unlink").returncode != 0
    assert marker.read_bytes() == b"before"


@pytest.mark.parametrize("args", ((), ("--name", "workbench")))
def test_unlink_removes_own_repo_link_but_not_sources(layout, args):
    repo, _, plugins, run = layout
    target = plugins / (args[1] if args else repo.name)
    assert run(*args).returncode == 0
    assert target.resolve() == repo
    assert run("--unlink", *args).returncode == 0
    assert not os.path.lexists(target)
    assert run("--unlink", *args).returncode == 0  # 多次撤销仍可安全退出。
    for name in PACKAGES:
        source = repo / "packages" / name / "pyproject.toml"
        assert source.read_bytes() == b"# fixture\n"


def test_unlink_preserves_other_worktree_link(layout):
    repo, other, plugins, run = layout
    target = plugins / repo.name
    # 用同一个公开命令在同名位置建另一个工作区的联接；Windows 使用真实 junction。
    assert run("--name", repo.name, root=other).returncode == 0
    assert target.resolve() == other

    result = run("--unlink")
    assert result.returncode != 0
    assert "指向其他源码" in result.stderr.decode("utf-8")
    assert target.resolve() == other
    assert (
        target / "packages" / "signflow" / "pyproject.toml"
    ).read_bytes() == b"# fixture\n"


def test_build_repo_link_removes_only_own_legacy_links(layout):
    repo, other, plugins, run = layout
    own = plugins / "signflow"
    foreign = plugins / "signflow-notes"
    existing = plugins / "signflow-gacha"
    existing.mkdir()
    marker = existing / "kept.txt"
    marker.write_bytes(b"before")
    for target, source in (
        (own, repo / "packages" / own.name),
        (foreign, other / "packages" / foreign.name),
    ):
        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(target), str(source)],
                capture_output=True,
                check=True,
            )
        else:
            target.symlink_to(source, target_is_directory=True)

    assert run().returncode == 0
    assert (plugins / repo.name).resolve() == repo
    assert not os.path.lexists(own)
    assert foreign.resolve() == other / "packages" / foreign.name
    assert marker.read_bytes() == b"before"
