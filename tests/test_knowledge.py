# -*- coding: utf-8 -*-
"""国产系统知识库：家族/厂商识别、命令清单过滤、注意事项。"""

import unittest

from bridge import knowledge


UOS_RELEASE = {
    "ID": "uos",
    "NAME": "UnionTech OS Desktop 20 Pro",
    "PRETTY_NAME": "UnionTech OS Desktop 20 Pro",
    "VERSION": "20",
    "VERSION_ID": "20",
    "VERSION_CODENAME": "fuyu",
}
KYLIN_RELEASE = {
    "ID": "kylin",
    "ID_LIKE": "debian",
    "NAME": "Kylin",
    "PRETTY_NAME": "Kylin V10 SP1",
    "VERSION": "银河麒麟桌面操作系统（教育版）V10",
    "VERSION_ID": "v10",
    "KYLIN_RELEASE_ID": "2403",
}
NEOKYLIN_RELEASE = {
    "ID": "neokylin",
    "ID_LIKE": "rhel fedora",
    "NAME": "NeoKylin Linux Advanced Server",
    "PRETTY_NAME": "NeoKylin Linux Advanced Server V7Update6",
    "VERSION_ID": "7.6",
}
OPENKYLIN_RELEASE = {"ID": "openkylin", "NAME": "openKylin", "PRETTY_NAME": "openKylin 1.0"}


class TestDetect(unittest.TestCase):
    def test_family_from_tools_wins(self):
        self.assertEqual(knowledge.detect_family(UOS_RELEASE, {"apt", "dpkg"}), "debian")
        self.assertEqual(knowledge.detect_family(NEOKYLIN_RELEASE, {"yum", "rpm"}), "rpm")
        self.assertEqual(knowledge.detect_family({}, {"zypper"}), "suse")
        self.assertEqual(knowledge.detect_family({}, {"pacman"}), "arch")

    def test_family_both_tools_uses_id(self):
        self.assertEqual(knowledge.detect_family(KYLIN_RELEASE, {"apt", "dnf"}), "debian")
        self.assertEqual(knowledge.detect_family(NEOKYLIN_RELEASE, {"apt", "dnf"}), "rpm")

    def test_family_unknown(self):
        self.assertEqual(knowledge.detect_family({}, set()), "unknown")

    def test_kylin_without_debian_id_like(self):
        self.assertEqual(knowledge.detect_family({"ID": "kylin"}, set()), "debian")

    def test_vendor(self):
        self.assertEqual(knowledge.detect_vendor(UOS_RELEASE), "uos")
        self.assertEqual(knowledge.detect_vendor(KYLIN_RELEASE), "kylin")
        self.assertEqual(knowledge.detect_vendor(NEOKYLIN_RELEASE), "neokylin")
        self.assertEqual(knowledge.detect_vendor(OPENKYLIN_RELEASE), "openkylin")
        self.assertEqual(knowledge.detect_vendor({"ID": "deepin", "NAME": "Deepin 23"}), "deepin")
        self.assertEqual(knowledge.detect_vendor({"ID": "debian"}), "debian")

    def test_vendor_from_desktop_when_release_missing(self):
        self.assertEqual(knowledge.detect_vendor({}, desktop="DDE"), "deepin")
        self.assertEqual(knowledge.detect_vendor({}, desktop="UKUI"), "kylin")

    def test_desktop_from_env(self):
        self.assertEqual(knowledge.detect_desktop({"XDG_CURRENT_DESKTOP": "DDE"}), "DDE")
        self.assertEqual(knowledge.detect_desktop({"XDG_CURRENT_DESKTOP": "UKUI"}), "UKUI")
        self.assertEqual(knowledge.detect_desktop({"DESKTOP_SESSION": "gnome"}), "GNOME")
        self.assertEqual(knowledge.detect_desktop({}, {"ukui-control-center"}), "UKUI")
        self.assertEqual(knowledge.detect_desktop({}, {"dde-file-manager"}), "DDE")
        self.assertEqual(knowledge.detect_desktop({}), "UNKNOWN")

    def test_describe(self):
        described = knowledge.describe(UOS_RELEASE, {"apt", "dde-control-center"}, {"XDG_CURRENT_DESKTOP": "DDE"})
        self.assertEqual(described["family"], "debian")
        self.assertEqual(described["vendor"], "uos")
        self.assertEqual(described["desktop"], "DDE")
        self.assertEqual(described["package_manager"], "apt")
        self.assertIn("统信", described["vendor_label"])


class TestCheatsheet(unittest.TestCase):
    def test_debian_commands(self):
        sheet = knowledge.build_cheatsheet("debian", "uos", "DDE", {"apt", "dpkg", "systemctl"}, set())
        tasks = {task["id"]: task for task in sheet["tasks"]}
        install = tasks["install"]
        commands = [item["cmd"] for item in install["commands"]]
        self.assertTrue(any(cmd.startswith("sudo apt install") for cmd in commands))
        self.assertFalse(any("dnf" in cmd for cmd in commands))
        self.assertTrue(all(item["available"] for item in install["commands"]))

    def test_rpm_commands(self):
        sheet = knowledge.build_cheatsheet("rpm", "neokylin", "UKUI", {"dnf", "rpm", "systemctl"}, set())
        tasks = {task["id"]: task for task in sheet["tasks"]}
        commands = [item["cmd"] for item in tasks["install"]["commands"]]
        self.assertTrue(any("dnf install" in cmd for cmd in commands))
        self.assertFalse(any("apt" in cmd for cmd in commands))

    def test_vendor_specific_entries(self):
        uos = knowledge.build_cheatsheet("debian", "uos", "DDE", {"apt", "uosinfo"}, set())
        uos_cmds = [item["cmd"] for item in self._task(uos, "system-version")["commands"]]
        self.assertIn("cat /etc/os-version", uos_cmds)
        self.assertIn("uosinfo", uos_cmds)

        kylin = knowledge.build_cheatsheet("debian", "kylin", "UKUI", {"apt"}, set())
        kylin_cmds = [item["cmd"] for item in self._task(kylin, "system-version")["commands"]]
        self.assertIn("cat /etc/kylin-build", kylin_cmds)
        self.assertIn("cat /etc/.kyinfo", kylin_cmds)

    def test_availability_marked_when_tool_missing(self):
        sheet = knowledge.build_cheatsheet("debian", "uos", "DDE", {"apt"}, set())
        version = self._task(sheet, "system-version")
        uosinfo = [item for item in version["commands"] if item["cmd"] == "uosinfo"][0]
        self.assertFalse(uosinfo["available"])
        self.assertIn("uosinfo", uosinfo["missing"])

    def test_task_filter(self):
        sheet = knowledge.build_cheatsheet("debian", "uos", "DDE", {"apt"}, set(), task_id="disk")
        self.assertEqual(len(sheet["tasks"]), 1)
        self.assertEqual(sheet["tasks"][0]["id"], "disk")

    def test_unknown_task_filter(self):
        sheet = knowledge.build_cheatsheet("debian", "uos", "DDE", {"apt"}, set(), task_id="nope")
        self.assertEqual(sheet["tasks"], [])

    def test_all_tasks_wellformed(self):
        ids = set()
        for task in knowledge.TASKS:
            self.assertNotIn(task["id"], ids, "任务 id 重复")
            ids.add(task["id"])
            self.assertTrue(task["title"])
            self.assertTrue(task["keywords"])
            self.assertTrue(task["commands"])
            for group, commands in task["commands"].items():
                self.assertTrue(commands, "空命令组：{0}".format(group))
                for item in commands:
                    self.assertTrue(item["cmd"])
                    self.assertIn("requires_root", item)
                    self.assertIsInstance(item["tools"], list)

    def test_every_task_has_any_or_family_group(self):
        for task in knowledge.TASKS:
            groups = set(task["commands"].keys())
            self.assertTrue(
                groups & {"any", "debian", "rpm"},
                "{0} 缺少通用命令组，只有 {1}".format(task["id"], groups),
            )

    def test_placeholders_declared(self):
        for task in knowledge.TASKS:
            declared = set(task.get("placeholders") or [])
            for commands in task["commands"].values():
                for item in commands:
                    for match in __import__("re").findall(r"<([^>]+)>", item["cmd"]):
                        self.assertIn(match, declared, "{0} 的占位符 <{1}> 未声明".format(task["id"], match))

    def _task(self, sheet, task_id):
        return [task for task in sheet["tasks"] if task["id"] == task_id][0]


class TestNotes(unittest.TestCase):
    def test_debian_and_uos_notes(self):
        described = knowledge.describe(UOS_RELEASE, {"apt"}, {"XDG_CURRENT_DESKTOP": "DDE"})
        notes = knowledge.build_notes(described, UOS_RELEASE, "x86_64", {"is_root": False, "sudo_nopasswd": True})
        text = "\n".join(notes)
        self.assertIn("apt", text)
        self.assertIn("UOS", text)
        self.assertIn("DDE", text)
        self.assertIn("免密 sudo", text)

    def test_rpm_and_neokylin_notes(self):
        described = knowledge.describe(NEOKYLIN_RELEASE, {"yum"}, {})
        notes = knowledge.build_notes(described, NEOKYLIN_RELEASE, "x86_64", {"is_root": False, "sudo_nopasswd": False})
        text = "\n".join(notes)
        self.assertIn("dnf/yum", text)
        self.assertIn("中标麒麟", text)
        self.assertIn("sshd", text)
        self.assertIn("会话", text)

    def test_arm_and_loongarch_notes(self):
        described = knowledge.describe({}, {"apt"}, {})
        arm = "\n".join(knowledge.build_notes(described, {}, "aarch64", None))
        self.assertIn("ARM64", arm)
        loong = "\n".join(knowledge.build_notes(described, {}, "loongarch64", None))
        self.assertIn("LoongArch", loong)

    def test_root_note(self):
        described = knowledge.describe({}, {"apt"}, {})
        notes = "\n".join(knowledge.build_notes(described, {}, "x86_64", {"is_root": True}))
        self.assertIn("root", notes)


if __name__ == "__main__":
    unittest.main()
