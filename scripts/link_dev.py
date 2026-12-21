r"""把 SignFlow 多包仓库整仓联接进 AUTO-MAS 的 plugins 目录，供源码联调。

按插件规范（docs/plugin/testing-and-release.md），多包仓库（Monorepo）直接整仓
放在宿主 `plugins/<仓库目录>` 下，宿主发现、源码监视与
`plugin_compliance_check.py --dev` 会自动展开 `packages/<子包>`，无需为四个
子包逐个创建目录联接。本脚本据此只创建一条 `plugins/<仓库目录>` 联接。

用法：
    python scripts/link_dev.py --auto-mas D:\GitHub\AUTO-MAS
    python scripts/link_dev.py --auto-mas D:\GitHub\AUTO-MAS --unlink

AUTO-MAS 的 .gitignore 已忽略 /plugins/*，因此这个联接不会进入主仓版本控制。
早期版本按子包逐个联接（`plugins/signflow` 等）；本脚本在建立整仓联接前会
移除指向本仓库 `packages/<子包>` 的旧联接，避免同一插件被重复发现。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

PACKAGES = (
    "signflow",
    "signflow-notes",
    "signflow-gacha",
    "signflow-token",
)


def _is_link(path: Path) -> bool:
    """判断路径是否为符号链接或 Windows 目录联接（junction）。"""

    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction) and bool(is_junction())


def _link(source: Path, target: Path) -> None:
    """建立目录联接；Windows 优先用 junction，其他平台用软链接。

    `Path.exists()` 对断掉的联接返回 False，只看它会把残骸当成“不存在”，
    再建时被系统以「文件已存在」拒绝。这里用 lexists 判断占位。
    """

    if os.path.lexists(target):
        print(f"跳过已存在：{target}")
        return
    if sys.platform == "win32":
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(target), str(source)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise OSError(
                f"创建目录联接失败：{target}\n{result.stderr or result.stdout}"
            )
    else:
        os.symlink(source, target, target_is_directory=True)
    print(f"已联接：{target} -> {source}")


def _unlink(target: Path, source: Path) -> None:
    """只移除指向当前源码的联接，不触碰源目录内容。"""

    if not os.path.lexists(target):
        return
    if not _is_link(target):
        # 不是联接时按普通目录保留，避免误删源码或用户的真实拷贝。
        raise SystemExit(f"目标不是目录联接或符号链接，未删除：{target}")
    if target.resolve() != source.resolve():
        raise SystemExit(f"联接指向其他源码，未删除：{target}")
    if sys.platform == "win32" and not target.is_symlink():
        # junction 不是符号链接，rmdir 只卸联接，不会删源目录。
        result = subprocess.run(
            ["cmd", "/c", "rmdir", str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise SystemExit(
                f"移除目录联接失败：{target}\n{result.stderr or result.stdout}"
            )
    else:
        target.unlink()
    print(f"已移除：{target}")


def _remove_legacy_package_links(root: Path, plugins: Path) -> None:
    """移除旧脚本按子包创建、且指向本仓库 packages/<子包> 的联接。

    只处理符号链接/目录联接；真实目录或指向别处的联接一律保留并提示，
    防止误删用户自己复制进 plugins 的源码。
    """

    for name in PACKAGES:
        target = plugins / name
        if not os.path.lexists(target):
            continue
        source = root / "packages" / name
        if not _is_link(target):
            print(f"保留非联接目录（请确认是否重复）：{target}")
            continue
        try:
            resolved = target.resolve()
        except OSError:
            resolved = None
        if resolved == source.resolve():
            _unlink(target, source)
        else:
            print(f"保留指向其他位置的联接：{target}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="把 SignFlow 多包仓库整仓联接进 AUTO-MAS plugins 目录"
    )
    parser.add_argument("--auto-mas", required=True, help="AUTO-MAS 仓库根目录")
    parser.add_argument(
        "--unlink", action="store_true", help="撤销指向本仓库的整仓联接"
    )
    parser.add_argument(
        "--name",
        default=None,
        help="plugins 下的仓库目录名（默认使用本仓库目录名）",
    )
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    host = Path(args.auto_mas).resolve()
    plugins = host / "plugins"
    if not plugins.is_dir():
        raise SystemExit(
            f"未找到 AUTO-MAS plugins 目录：{plugins}\n"
            "`--auto-mas` 要指向宿主仓库根目录（该目录下应能看到 app/ 与 plugins/），"
            "不是本插件仓库。"
        )
    if not (host / "app").is_dir():
        raise SystemExit(
            f"{host} 看起来不是 AUTO-MAS 仓库根目录（缺少 app/）。"
            "请改指宿主仓库，而不是插件仓库或其它目录。"
        )
    for name in PACKAGES:
        source = root / "packages" / name
        if not (source / "pyproject.toml").is_file():
            raise SystemExit(f"缺少包工程：{source}")

    repo_name = args.name or root.name
    target = plugins / repo_name
    if args.unlink:
        _unlink(target, root)
        return 0
    if target.resolve() == root.resolve() or os.path.lexists(target):
        print(f"跳过已存在：{target}")
        return 0
    _remove_legacy_package_links(root, plugins)
    _link(root, target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
