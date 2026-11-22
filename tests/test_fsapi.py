# -*- coding: utf-8 -*-
"""文件接口：根目录限制、读写、目录操作、大小限制。"""

import io
import os
import shutil
import tempfile
import unittest

from bridge.errors import ApiError
from bridge.fsapi import FileSystemApi


class FileSystemTestBase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="cnbridge-fs-")
        self.root = os.path.join(self.tmpdir, "root")
        self.outside = os.path.join(self.tmpdir, "outside")
        os.makedirs(self.root)
        os.makedirs(self.outside)
        self.fs = FileSystemApi([self.root], max_upload_bytes=1024 * 1024)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def write(self, relative, data=b"content"):
        path = os.path.join(self.root, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(path, mode) as stream:
            stream.write(data)
        return path


class TestResolve(FileSystemTestBase):
    def test_inside(self):
        path = self.write("a.txt")
        self.assertEqual(self.fs.resolve(path), os.path.realpath(path))

    def test_root_itself(self):
        self.assertEqual(self.fs.resolve(self.root), os.path.realpath(self.root))

    def test_outside_denied(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.resolve(os.path.join(self.outside, "x"))
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(ctx.exception.code, "path_not_allowed")

    def test_dotdot_traversal_denied(self):
        with self.assertRaises(ApiError):
            self.fs.resolve(os.path.join(self.root, "..", "outside", "x"))

    def test_nul_byte_denied(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.resolve(os.path.join(self.root, "a\x00b"))
        self.assertEqual(ctx.exception.code, "invalid_path")

    def test_disabled(self):
        fs = FileSystemApi([self.root], enabled=False)
        with self.assertRaises(ApiError) as ctx:
            fs.resolve(self.root)
        self.assertEqual(ctx.exception.code, "fs_disabled")

    def test_roots_display_expands_home(self):
        fs = FileSystemApi(["~"], enabled=True)
        self.assertIn("~", fs.roots_display())

    @unittest.skipIf(os.name == "nt", "Windows 需要额外权限创建符号链接")
    def test_symlink_escape_denied(self):
        link = os.path.join(self.root, "escape")
        os.symlink(self.outside, link)
        with self.assertRaises(ApiError):
            self.fs.resolve(os.path.join(link, "x"))


class TestListStat(FileSystemTestBase):
    def test_list(self):
        self.write("b.txt")
        os.makedirs(os.path.join(self.root, "adir"))
        result = self.fs.list_dir(self.root)
        names = [item["name"] for item in result["entries"]]
        self.assertEqual(names[0], "adir")  # 目录排在前面
        self.assertIn("b.txt", names)
        self.assertEqual(result["count"], 2)

    def test_list_hidden_filter(self):
        self.write(".hidden")
        visible = self.fs.list_dir(self.root, show_hidden=False)
        self.assertEqual(visible["count"], 0)

    def test_list_missing(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.list_dir(os.path.join(self.root, "nope"))
        self.assertEqual(ctx.exception.code, "path_not_found")

    def test_list_file(self):
        path = self.write("a.txt")
        with self.assertRaises(ApiError) as ctx:
            self.fs.list_dir(path)
        self.assertEqual(ctx.exception.code, "not_a_directory")

    def test_stat(self):
        path = self.write("a.txt", b"12345")
        result = self.fs.stat(path)
        self.assertEqual(result["type"], "file")
        self.assertEqual(result["size"], 5)
        self.assertTrue(result["readable"])

    def test_stat_dir_children(self):
        self.write("d/x.txt")
        result = self.fs.stat(os.path.join(self.root, "d"))
        self.assertEqual(result["type"], "dir")
        self.assertEqual(result["children"], 1)


class TestReadWrite(FileSystemTestBase):
    def test_save_and_read(self):
        target = os.path.join(self.root, "sub", "file.bin")
        result = self.fs.save_stream(target, io.BytesIO(b"hello").read, 5, mode=0o600, make_dirs=True)
        self.assertEqual(result["bytes"], 5)
        with open(target, "rb") as stream:
            self.assertEqual(stream.read(), b"hello")
        handle, size, real, mime = self.fs.open_read(target)
        try:
            self.assertEqual(size, 5)
            self.assertEqual(handle.read(), b"hello")
        finally:
            handle.close()
        if os.name == "posix":
            self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)

    def test_append(self):
        target = self.write("a.txt", b"abc")
        self.fs.save_stream(target, io.BytesIO(b"def").read, 3, append=True)
        with open(target, "rb") as stream:
            self.assertEqual(stream.read(), b"abcdef")

    def test_over_limit(self):
        fs = FileSystemApi([self.root], max_upload_bytes=1024)
        with self.assertRaises(ApiError) as ctx:
            fs.save_stream(
                os.path.join(self.root, "big.bin"), io.BytesIO(b"x" * 2048).read, 2048
            )
        self.assertEqual(ctx.exception.status, 413)

    def test_reader_overruns_declared_length(self):
        fs = FileSystemApi([self.root], max_upload_bytes=1024)
        with self.assertRaises(ApiError):
            fs.save_stream(os.path.join(self.root, "big2.bin"), io.BytesIO(b"x" * 4096).read, 5)

    def test_read_missing(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.open_read(os.path.join(self.root, "nope"))
        self.assertEqual(ctx.exception.code, "path_not_found")

    def test_read_directory(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.open_read(self.root)
        self.assertEqual(ctx.exception.code, "is_a_directory")

    def test_read_bytes_truncated(self):
        self.write("a.txt", b"0123456789")
        result = self.fs.read_bytes(os.path.join(self.root, "a.txt"), max_bytes=4)
        self.assertEqual(result["data"], "0123")
        self.assertTrue(result["truncated"])

    def test_save_too_large_content_length(self):
        fs = FileSystemApi([self.root], max_upload_bytes=1024)
        with self.assertRaises(ApiError):
            fs.save_stream(os.path.join(self.root, "x"), io.BytesIO(b"").read, 4096)

    def test_save_missing_parent(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.save_stream(os.path.join(self.root, "nope", "x.txt"), io.BytesIO(b"x").read, 1)
        self.assertEqual(ctx.exception.code, "parent_not_found")

    def test_exists(self):
        self.assertTrue(self.fs.exists(self.root))
        self.assertFalse(self.fs.exists(os.path.join(self.outside, "x")))


class TestDirectoryOps(FileSystemTestBase):
    def test_mkdir(self):
        target = os.path.join(self.root, "a", "b", "c")
        self.fs.mkdir(target, parents=True)
        self.assertTrue(os.path.isdir(target))

    def test_mkdir_exists(self):
        with self.assertRaises(ApiError):
            self.fs.mkdir(self.root, parents=False)

    def test_remove_file(self):
        path = self.write("a.txt")
        self.fs.remove(path)
        self.assertFalse(os.path.exists(path))

    def test_remove_dir_needs_recursive(self):
        self.write("d/a.txt")
        with self.assertRaises(ApiError):
            self.fs.remove(os.path.join(self.root, "d"))
        self.fs.remove(os.path.join(self.root, "d"), recursive=True)
        self.assertFalse(os.path.exists(os.path.join(self.root, "d")))

    def test_refuse_remove_root(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.remove(self.root, recursive=True)
        self.assertEqual(ctx.exception.code, "refuse_remove_root")

    def test_remove_missing(self):
        with self.assertRaises(ApiError) as ctx:
            self.fs.remove(os.path.join(self.root, "nope"))
        self.assertEqual(ctx.exception.code, "path_not_found")


if __name__ == "__main__":
    unittest.main()
