"""把 SignFlow 的四个包联接进 AUTO-MAS 的 plugins 目录，供源码联调。

用法：
    python scripts/link_dev.py --auto-mas D:\\GitHub\\AUTO-MAS
    python scripts/link_dev.py --auto-mas D:\\GitHub\\AUTO-MAS --unlink

AUTO-MAS 的 .gitignore 已忽略 /plugins/*，因此这些联接不会进入主仓版本控制。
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


def _unlink(source: Path, target: Path) -> bool:
    """只卸下指向本项目包的符号链接或目录联接，不删除普通目录。"""

    if not os.path.lexists(target):
        return True
    if (
        not (target.is_symlink() or target.is_junction())
        or target.resolve() != source.resolve()
    ):
        print(f"目标不是本项目的目录联接，未删除：{target}", file=sys.stderr)
        return False
    if target.is_symlink():
        target.unlink()
    else:
        target.rmdir()
    print(f"已移除：{target}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(
        description="把 SignFlow 包联接进 AUTO-MAS plugins 目录"
    )
    parser.add_argument("--auto-mas", required=True, help="AUTO-MAS 仓库根目录")
    parser.add_argument("--unlink", action="store_true", help="撤销联接")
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

    success = True
    for name in PACKAGES:
        source = root / "packages" / name
        if not (source / "pyproject.toml").is_file():
            raise SystemExit(f"缺少包工程：{source}")
        target = plugins / name
        if args.unlink:
            if not _unlink(source, target):
                success = False
        else:
            _link(source, target)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
