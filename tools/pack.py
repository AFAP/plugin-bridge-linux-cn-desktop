#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打包：把目标机需要的东西装成一个 tar.gz，方便拷进内网/信创机器。

用法：

    python tools/pack.py                 # 产物在 dist/cn-desktop-bridge-<版本>.tar.gz
    python tools/pack.py --out D:/tmp    # 指定输出目录
    python tools/pack.py --no-archive    # 只生成目录，不压缩

包内布局（解压后就是一个可直接运行的目录）：

    cn-desktop-bridge-1.0.0/
    ├── bridge_server.py
    ├── bridge/                  服务端代码（纯标准库）
    ├── version.py
    ├── start.sh / start-bg.sh / stop.sh
    ├── install.sh / uninstall.sh
    ├── cn-desktop-bridge.desktop.in
    ├── icon.svg
    ├── 使用说明.txt
    └── LICENSE

tar 里会显式写入 0755/0644 权限，因此即使在没有可执行位概念的 Windows 上打包，
拷到 Linux 后脚本也是可执行的。
"""

import argparse
import os
import shutil
import sys
import tarfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")

INCLUDE_DIRS = ["bridge"]
INCLUDE_FILES = [
    "bridge_server.py",
    "version.py",
    "LICENSE",
]
LAUNCHER_FILES = [
    "start.sh",
    "install.sh",
    "uninstall.sh",
    "_find_python.sh",
    "cn-desktop-bridge.desktop.in",
    "icon.svg",
    "使用说明.txt",
]
EXECUTABLE = {
    "start.sh",
    "install.sh",
    "uninstall.sh",
    "bridge_server.py",
}
SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv", "tests", "runtime", "dist"}


def read_version():
    namespace = {}
    path = os.path.join(ROOT, "version.py")
    with open(path, "r", encoding="utf-8") as stream:
        exec(compile(stream.read(), path, "exec"), namespace)  # noqa: S102 - 本仓库自带文件
    return namespace.get("__version__", "0.0.0")


def copy_tree(src, dst):
    copied = 0
    for name in sorted(os.listdir(src)):
        if name in SKIP_DIRS or name.endswith(".pyc"):
            continue
        source = os.path.join(src, name)
        target = os.path.join(dst, name)
        if os.path.isdir(source):
            os.makedirs(target, exist_ok=True)
            copied += copy_tree(source, target)
        elif os.path.isfile(source):
            shutil.copy2(source, target)
            copied += 1
    return copied


def build_bundle(version, out_dir):
    out_dir = os.path.abspath(out_dir)
    bundle_name = "cn-desktop-bridge-{0}".format(version)
    bundle_dir = os.path.join(out_dir, bundle_name)
    if os.path.isdir(bundle_dir):
        shutil.rmtree(bundle_dir)
    os.makedirs(bundle_dir)

    count = 0
    for name in INCLUDE_DIRS:
        source = os.path.join(ROOT, name)
        if not os.path.isdir(source):
            raise SystemExit("缺少目录：{0}".format(source))
        target = os.path.join(bundle_dir, name)
        os.makedirs(target, exist_ok=True)
        count += copy_tree(source, target)

    for name in INCLUDE_FILES:
        source = os.path.join(ROOT, name)
        if not os.path.isfile(source):
            raise SystemExit("缺少文件：{0}".format(source))
        shutil.copy2(source, os.path.join(bundle_dir, name))
        count += 1

    launcher_dir = os.path.join(ROOT, "launcher")
    for name in LAUNCHER_FILES:
        source = os.path.join(launcher_dir, name)
        if not os.path.isfile(source):
            raise SystemExit("缺少启动器文件：{0}".format(source))
        shutil.copy2(source, os.path.join(bundle_dir, name))
        count += 1

    # 生成一个简短的 VERSION 文件，方便排查现场版本
    with open(os.path.join(bundle_dir, "VERSION"), "w", encoding="utf-8") as stream:
        stream.write(version + "\n")
        stream.write("built at {0}\n".format(time.strftime("%Y-%m-%d %H:%M:%S")))
    count += 1

    return bundle_dir, count


def archive(bundle_dir, out_dir):
    name = os.path.basename(bundle_dir) + ".tar.gz"
    path = os.path.join(out_dir, name)
    with tarfile.open(path, "w:gz") as tar:
        base = os.path.dirname(bundle_dir)
        root_name = os.path.basename(bundle_dir)
        for current, dirs, files in os.walk(bundle_dir):
            dirs.sort()
            rel_dir = os.path.relpath(current, base)
            info = tar.gettarinfo(current, arcname=rel_dir)
            info.mode = 0o755
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            tar.addfile(info)
            for filename in sorted(files):
                full = os.path.join(current, filename)
                rel = os.path.join(rel_dir, filename)
                info = tar.gettarinfo(full, arcname=rel)
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                if filename in EXECUTABLE or filename.endswith(".sh") or filename.endswith(".desktop.in"):
                    info.mode = 0o755
                else:
                    info.mode = 0o644
                with open(full, "rb") as stream:
                    tar.addfile(info, stream)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="打包目标机侧的分发包")
    parser.add_argument("--out", default=DIST, help="输出目录（默认 dist/）")
    parser.add_argument("--no-archive", action="store_true", help="只生成目录，不压缩")
    args = parser.parse_args(argv)

    version = read_version()
    os.makedirs(args.out, exist_ok=True)
    bundle_dir, count = build_bundle(version, args.out)
    print("已生成目录：{0}（{1} 个文件）".format(bundle_dir, count))
    if not args.no_archive:
        path = archive(bundle_dir, args.out)
        size = os.path.getsize(path)
        print("已生成压缩包：{0}（{1:.1f} KB）".format(path, size / 1024.0))
        print("")
        print("拷到目标机后：")
        print("  tar -xzf {0}".format(os.path.basename(path)))
        print("  cd {0} && sh install.sh".format(os.path.basename(bundle_dir)))
        print("  然后双击桌面上的「国产桌面 AI 桥接器」")
    return 0


if __name__ == "__main__":
    sys.exit(main())
