# -*- coding: utf-8 -*-
"""文件接口：列表、读取、上传、下载、建目录、删除。

安全边界：**所有路径必须落在配置的 ``fs_roots`` 之内**（默认 ``~``、``/tmp``、
``/var/tmp``）。判断用 ``realpath``，因此 ``..` 穿越和指向外部的软链接都会被拒绝。
国产生态里经常要传驱动包、deb/rpm、日志，这组接口替代了「没有 scp 就传不了文件」的尴尬。
"""

import mimetypes
import os
import shutil
import stat as stat_module
import tempfile

from .errors import bad_request, forbidden, not_found, payload_too_large, unavailable
from .util import disk_free_bytes, ensure_dir, human_bytes, now_iso

_WRITE_CHUNK = 262144


class FileSystemApi(object):
    """受限根目录下的文件操作。"""

    def __init__(self, roots, max_upload_bytes=64 * 1024 * 1024, enabled=True, logger=None):
        self.enabled = bool(enabled)
        self.max_upload_bytes = max(1024, int(max_upload_bytes))
        self.logger = logger
        self.roots = []
        for item in roots or []:
            expanded = os.path.realpath(os.path.expanduser(os.path.expandvars(str(item))))
            if os.path.isdir(expanded) and expanded not in self.roots:
                self.roots.append(expanded)
        if not self.roots:
            self.roots = [os.path.realpath(os.path.expanduser("~"))]

    # -- 路径解析 ---------------------------------------------------------

    def _check_enabled(self):
        if not self.enabled:
            raise unavailable(
                "文件接口已关闭",
                code="fs_disabled",
                hint="把配置里的 fs_enabled 改为 true 后重启服务",
            )

    def resolve(self, path, default="~"):
        """把用户给的路径解析成真实绝对路径，并校验在允许的根目录内。"""
        self._check_enabled()
        raw = (path or default or "~").strip() if isinstance(path or default, str) else "~"
        if "\x00" in raw:
            raise bad_request("路径包含非法字符", code="invalid_path")
        expanded = os.path.expanduser(os.path.expandvars(raw))
        if not os.path.isabs(expanded):
            expanded = os.path.abspath(expanded)
        real = os.path.realpath(expanded)
        if not self._inside(real):
            raise forbidden(
                "路径不在允许的根目录内：{0}".format(raw),
                code="path_not_allowed",
                hint="允许的根目录：{0}；可在配置 fs_roots 中追加".format(
                    "、".join(self.roots)
                ),
            )
        return real

    def _inside(self, real_path):
        for root in self.roots:
            if real_path == root:
                return True
            prefix = root if root.endswith(os.sep) else root + os.sep
            if real_path.startswith(prefix):
                return True
        return False

    def roots_display(self):
        home = os.path.realpath(os.path.expanduser("~"))
        shown = []
        for item in self.roots:
            if item == home:
                shown.append("~")
            elif item.startswith(home + os.sep):
                shown.append("~" + item[len(home):])
            else:
                shown.append(item)
        return shown

    # -- 查询 -------------------------------------------------------------

    def list_dir(self, path="~", show_hidden=True, limit=2000):
        real = self.resolve(path, "~")
        if not os.path.exists(real):
            raise not_found("目录不存在：{0}".format(path), code="path_not_found")
        if not os.path.isdir(real):
            raise bad_request("不是目录：{0}".format(path), code="not_a_directory")
        entries = []
        try:
            names = os.listdir(real)
        except OSError as exc:
            raise forbidden("无法读取目录：{0}".format(exc), code="read_dir_failed")
        for name in sorted(names):
            if not show_hidden and name.startswith("."):
                continue
            full = os.path.join(real, name)
            entry = {"name": name, "path": full}
            try:
                info = os.lstat(full)
                mode = info.st_mode
                entry["type"] = _type_name(mode)
                entry["size"] = info.st_size
                entry["mtime"] = now_iso(info.st_mtime)
                entry["mode"] = oct(stat_module.S_IMODE(mode))
                if stat_module.S_ISLNK(mode):
                    try:
                        entry["target"] = os.readlink(full)
                    except OSError:
                        entry["target"] = None
            except OSError as exc:
                entry["type"] = "unknown"
                entry["error"] = str(exc)
            entries.append(entry)
            if len(entries) >= max(1, int(limit)):
                break
        entries.sort(key=lambda item: (item.get("type") != "dir", item.get("name") or ""))
        return {
            "path": real,
            "parent": os.path.dirname(real) if real != os.path.sep else None,
            "count": len(entries),
            "entries": entries,
        }

    def stat(self, path):
        real = self.resolve(path, "~")
        try:
            info = os.lstat(real)
        except OSError:
            raise not_found("路径不存在：{0}".format(path), code="path_not_found")
        result = {
            "path": real,
            "name": os.path.basename(real.rstrip(os.sep)) or real,
            "type": _type_name(info.st_mode),
            "size": info.st_size,
            "mode": oct(stat_module.S_IMODE(info.st_mode)),
            "uid": info.st_uid,
            "gid": info.st_gid,
            "mtime": now_iso(info.st_mtime),
            "atime": now_iso(info.st_atime),
            "readable": os.access(real, os.R_OK),
            "writable": os.access(real, os.W_OK),
            "executable": os.access(real, os.X_OK),
        }
        if stat_module.S_ISLNK(info.st_mode):
            result["target"] = os.readlink(real)
        elif stat_module.S_ISDIR(info.st_mode):
            try:
                result["children"] = len(os.listdir(real))
            except OSError:
                result["children"] = None
        return result

    def exists(self, path):
        try:
            real = self.resolve(path, "~")
        except Exception:  # noqa: BLE001 - 越界与不存在都算「不可用」
            return False
        return os.path.exists(real)

    # -- 读文件 -----------------------------------------------------------

    def open_read(self, path):
        """返回 ``(文件对象, 大小, 绝对路径, 内容类型)``。"""
        real = self.resolve(path, "~")
        if not os.path.exists(real):
            raise not_found("文件不存在：{0}".format(path), code="path_not_found")
        if os.path.isdir(real):
            raise bad_request("目标是目录，请用 /fs/list", code="is_a_directory")
        try:
            size = os.path.getsize(real)
            handle = open(real, "rb")
        except OSError as exc:
            raise forbidden("无法读取文件：{0}".format(exc), code="read_failed")
        mime = mimetypes.guess_type(real)[0] or "application/octet-stream"
        return handle, size, real, mime

    def read_bytes(self, path, max_bytes=1048576):
        """小文件直接读进内存（给仪表盘预览用）。"""
        handle, size, real, mime = self.open_read(path)
        try:
            data = handle.read(max(1, int(max_bytes)))
        finally:
            handle.close()
        return {
            "path": real,
            "size": size,
            "mime": mime,
            "data": data.decode("utf-8", errors="replace"),
            "truncated": size > len(data),
        }

    # -- 写文件 -----------------------------------------------------------

    def save_stream(self, path, reader, length, mode=0o644, make_dirs=False, append=False):
        """把请求体流式写入文件。

        先写同目录临时文件再 ``os.replace``，保证不会出现半截文件；
        超过上限立即中止并删除临时文件。
        """
        self._check_enabled()
        real = self.resolve(path, "~")
        if os.path.isdir(real):
            raise bad_request("目标是目录：{0}".format(path), code="is_a_directory")
        total = int(length or 0)
        if total > self.max_upload_bytes:
            raise payload_too_large(
                "上传内容过大（{0}），上限 {1}".format(human_bytes(total), human_bytes(self.max_upload_bytes)),
                code="upload_too_large",
                hint="调大配置 fs_max_upload_bytes，或改用 shell 命令分片传输",
            )
        free = disk_free_bytes(os.path.dirname(real) or "/")
        if free is not None and total and free < total + 1024 * 1024:
            raise unavailable(
                "目标分区剩余空间不足（剩余 {0}，需要 {1}）".format(human_bytes(free), human_bytes(total)),
                code="insufficient_storage",
            )
        directory = os.path.dirname(real) or os.sep
        if make_dirs:
            ensure_dir(directory, 0o755)
        if not os.path.isdir(directory):
            raise not_found("目标目录不存在：{0}".format(directory), code="parent_not_found")

        written = 0
        temp_path = None
        try:
            if append:
                with open(real, "ab") as handle:
                    written = _pump(reader, handle, self.max_upload_bytes)
            else:
                fd, temp_path = tempfile.mkstemp(prefix=".cnbridge-", dir=directory)
                with os.fdopen(fd, "wb") as handle:
                    written = _pump(reader, handle, self.max_upload_bytes)
                    handle.flush()
                    os.fsync(handle.fileno())
                try:
                    os.chmod(temp_path, int(mode))
                except (OSError, ValueError, TypeError):
                    pass
                os.replace(temp_path, real)
                temp_path = None
        except OSError as exc:
            raise bad_request("写入失败：{0}".format(exc), code="write_failed")
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
        return {"path": real, "bytes": written, "append": bool(append)}

    # -- 目录/删除 ---------------------------------------------------------

    def mkdir(self, path, parents=True, mode=0o755):
        real = self.resolve(path, "~")
        try:
            if parents:
                ensure_dir(real, int(mode))
            else:
                os.mkdir(real, int(mode))
        except OSError as exc:
            raise bad_request("创建目录失败：{0}".format(exc), code="mkdir_failed")
        return {"path": real, "created": True}

    def remove(self, path, recursive=False):
        real = self.resolve(path, "~")
        if real in self.roots:
            raise forbidden("拒绝删除根目录本身", code="refuse_remove_root")
        if not os.path.exists(real) and not os.path.islink(real):
            raise not_found("路径不存在：{0}".format(path), code="path_not_found")
        try:
            if os.path.isdir(real) and not os.path.islink(real):
                if recursive:
                    shutil.rmtree(real)
                else:
                    os.rmdir(real)
            else:
                os.remove(real)
        except OSError as exc:
            raise bad_request("删除失败：{0}".format(exc), code="remove_failed")
        return {"path": real, "removed": True}


def _pump(reader, handle, limit):
    total = 0
    while True:
        chunk = reader(_WRITE_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise payload_too_large(
                "上传内容超过上限 {0}".format(human_bytes(limit)),
                code="upload_too_large",
            )
        handle.write(chunk)
    return total


def _type_name(mode):
    if stat_module.S_ISDIR(mode):
        return "dir"
    if stat_module.S_ISLNK(mode):
        return "symlink"
    if stat_module.S_ISREG(mode):
        return "file"
    if stat_module.S_ISFIFO(mode):
        return "fifo"
    if stat_module.S_ISSOCK(mode):
        return "socket"
    if stat_module.S_ISCHR(mode):
        return "char"
    if stat_module.S_ISBLK(mode):
        return "block"
    return "other"
