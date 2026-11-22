# -*- coding: utf-8 -*-
"""环境探测：脚本拼装 + 各段解析 + 国产系统实景样本。

样本取自真实机器上 ``/etc/os-release``、``lscpu`` 等命令的输出格式
（UOS 20 专业版 x86_64 / 银河麒麟 V10 SP1 aarch64 / 中标麒麟 V7）。
"""

import os
import unittest

from bridge.errors import ApiError
from bridge.probe import (
    EnvironmentProbe,
    build_facts_script,
    build_script,
    parse_df,
    parse_dns,
    parse_facts,
    parse_hostnamectl,
    parse_id,
    parse_ini_like,
    parse_ip_br,
    parse_kylin,
    parse_lscpu,
    parse_meminfo,
    parse_os_release,
    parse_route,
    parse_runtime,
    parse_security,
    parse_shell_assignments,
    parse_tools,
    parse_uname,
    parse_uptime,
    split_sections,
    summarize,
)


class UosFixture(object):
    """统信 UOS 20 专业版（x86_64 + DDE）。"""

    SECTIONS = {
        "locale": "LANG=zh_CN.UTF-8\nLC_ALL=\nLANGUAGE=zh_CN:zh\n",
        "session": (
            "XDG_CURRENT_DESKTOP=DDE\nXDG_SESSION_TYPE=x11\nXDG_SESSION_DESKTOP=deepin\n"
            "DESKTOP_SESSION=deepin\nDISPLAY=:0\nWAYLAND_DISPLAY=\nSHELL=/bin/bash\n"
            "TERM=xterm-256color\nSSH_CONNECTION=\n"
        ),
        "os_release": (
            'PRETTY_NAME="UnionTech OS Desktop 20 Pro"\n'
            'NAME="UnionTech OS Desktop 20 Pro"\n'
            'VERSION_ID="20"\nVERSION="20"\nID=uos\n'
            'HOME_URL="https://www.chinauos.com/"\n'
            'VERSION_CODENAME=fuyu\nPLATFORM_ID="platform:uel20"\n'
        ),
        "os_version": (
            "[Version]\nSystemName=UOS Desktop\nSystemName[zh_CN]=统信桌面操作系统\n"
            "ProductType=Desktop\nMajorVersion=20\nMinorVersion=1060\n"
            "OsBuild=11018.101\nEditionName=Professional\n"
        ),
        "uniontech_release": "UnionTech OS Desktop 20 Pro release 20 (fuyu)\n",
        "kylin": "",
        "uname": (
            "Linux uos-pc 4.19.90-2201.4.0.0139.up1.uel20.x86_64 #1 SMP Tue Mar 1 10:00:00 CST 2022 x86_64 GNU/Linux\n"
            "ARCH=x86_64\nBITS=64\n"
        ),
        "hostname": (
            "uos-pc\n Static hostname: uos-pc\n       Icon name: computer-laptop\n"
            "         Chassis: laptop\nOperating System: UnionTech OS Desktop 20 Pro\n"
            "          Kernel: Linux 4.19.90-2201.4.0.0139.up1.uel20.x86_64\n"
            "    Architecture: x86-64\n"
        ),
        "uptime": "123456.78 987654.32\nNOW=1690000000\n",
        "lscpu": (
            "Architecture:                    x86_64\n"
            "CPU op-mode(s):                  32-bit, 64-bit\n"
            "Byte Order:                      Little Endian\n"
            "CPU(s):                          8\n"
            "Thread(s) per core:              2\n"
            "Core(s) per socket:              4\n"
            "Socket(s):                       1\n"
            "Vendor ID:                       GenuineIntel\n"
            "Model name:                      Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz\n"
            "CPU max MHz:                     3400.0000\n"
            "CPU min MHz:                     400.0000\n"
        ),
        "meminfo": (
            "MemTotal:       16301548 kB\nMemFree:         1234567 kB\n"
            "MemAvailable:    8765432 kB\nBuffers:          123456 kB\n"
            "Cached:          4567890 kB\nSwapCached:            0 kB\n"
        ),
        "df": (
            "Filesystem     Type     Size  Used Avail Use% Mounted on\n"
            "/dev/nvme0n1p2 ext4     100G   42G   54G  44% /\n"
            "/dev/nvme0n1p1 vfat     300M   30M  270M  10% /boot/efi\n"
            "/dev/sda1      ext4     500G  100G  380G  21% /home\n"
        ),
        "ip": (
            "lo               UNKNOWN        127.0.0.1/8 ::1/128 \n"
            "enp3s0           UP             192.168.1.20/24 fe80::1c2d:3e4f:5a6b:7c8d/64 \n"
            "docker0          DOWN           172.17.0.1/16 \n"
        ),
        "route": (
            "default via 192.168.1.1 dev enp3s0 proto dhcp metric 100 \n"
            "192.168.1.0/24 dev enp3s0 proto kernel scope link src 192.168.1.20 metric 100 \n"
        ),
        "dns": "nameserver 192.168.1.1\nnameserver 114.114.114.114\n",
        "user": (
            "uid=1000(user) gid=1000(user) groups=1000(user),27(sudo),100(users)\n"
            "USER_NAME=user\nHOME_DIR=/home/user\nSUDO_NOPASSWD=yes\nSUDO_PRESENT=yes\n"
        ),
        "init": "systemd\nrunning\n",
        "virt": "kvm\nLENOVO 20HES0PW00\nLENOVO\n",
        "tools": (
            "apt=yes\napt-get=yes\ndpkg=yes\nsystemctl=yes\nss=yes\nip=yes\nufw=yes\n"
            "python3=yes\ndde-control-center=yes\ndeepin-screenshot=yes\nuosinfo=yes\nlspci=yes\n"
        ),
        "runtime": (
            "Python 3.7.3\nv18.19.0\nopenjdk version \"1.8.0_342\"\n"
            "gcc (Uos 8.3.0-6+deb10u1) 8.3.0\ngit version 2.20.1\n"
        ),
        "security": "Disabled\nStatus: inactive\n",
        "failed": "",
    }


class KylinFixture(object):
    """银河麒麟桌面 V10 SP1（aarch64 + UKUI）。"""

    SECTIONS = {
        "locale": "LANG=zh_CN.UTF-8\nLC_ALL=\nLANGUAGE=zh_CN:zh\n",
        "session": (
            "XDG_CURRENT_DESKTOP=UKUI\nXDG_SESSION_TYPE=x11\nXDG_SESSION_DESKTOP=ukui\n"
            "DESKTOP_SESSION=ukui\nDISPLAY=:0\nWAYLAND_DISPLAY=\nSHELL=/bin/bash\n"
            "TERM=xterm\nSSH_CONNECTION=\n"
        ),
        "os_release": (
            'NAME="Kylin"\nVERSION="银河麒麟桌面操作系统（教育版）V10"\n'
            "ID=kylin\nID_LIKE=debian\nPRETTY_NAME=\"Kylin V10 SP1\"\n"
            'VERSION_ID="v10"\nVERSION_CODENAME=kylin\nUBUNTU_CODENAME=kylin\n'
            "PROJECT_CODENAME=V10SP1-General-Edu\nKYLIN_RELEASE_ID=\"2403\"\n"
        ),
        "os_version": "",
        "uniontech_release": "",
        "kylin": (
            "Kylin-Desktop V10-SP1 Build 20210722\n---\n"
            "[dist]\nname=Kylin\nmilestone=Desktop-V10-SP1-Release-2107\narch=aarch64\n"
            "beta=False\ntime=2021-02-03 15:22:36\n"
            "dist_id=Kylin-Desktop-V10-SP1-2107-20210722-aarch64-20210722\n"
            "---\nmilestone=Desktop-V10-SP1-Release-2107\n"
        ),
        "uname": (
            "Linux kylin-arm 4.19.90-24.4.v2101.ky10.aarch64 #1 SMP Fri Jan 7 10:00:00 CST 2022 aarch64 GNU/Linux\n"
            "ARCH=aarch64\nBITS=64\n"
        ),
        "hostname": (
            "kylin-arm\n Static hostname: kylin-arm\nOperating System: Kylin V10 SP1\n"
            "          Kernel: Linux 4.19.90-24.4.v2101.ky10.aarch64\nArchitecture: aarch64\n"
        ),
        "uptime": "10000.00 20000.00\nNOW=1690000000\n",
        "lscpu": (
            "Architecture:                    aarch64\n"
            "CPU op-mode(s):                  64-bit\n"
            "Byte Order:                      Little Endian\n"
            "CPU(s):                          8\n"
            "Thread(s) per core:              1\n"
            "Core(s) per socket:              8\n"
            "Socket(s):                       1\n"
            "Vendor ID:                       ARM\n"
            "Model name:                      Kunpeng 920\n"
        ),
        "meminfo": (
            "MemTotal:       32553004 kB\nMemFree:        12345678 kB\n"
            "MemAvailable:   20000000 kB\n"
        ),
        "df": (
            "Filesystem     Type     Size  Used Avail Use% Mounted on\n"
            "/dev/vda2      ext4     200G   20G  170G  11% /\n"
        ),
        "ip": "lo               UNKNOWN        127.0.0.1/8 ::1/128 \nenp1s0           UP             10.10.1.31/24 \n",
        "route": "default via 10.10.1.1 dev enp1s0 proto dhcp metric 100 \n",
        "dns": "nameserver 10.10.1.1\n",
        "user": (
            "uid=1000(kylin) gid=1000(kylin) groups=1000(kylin),27(sudo),100(users)\n"
            "USER_NAME=kylin\nHOME_DIR=/home/kylin\nSUDO_NOPASSWD=no\nSUDO_PRESENT=yes\n"
        ),
        "init": "systemd\nrunning\n",
        "virt": "none\n\n\n",
        "tools": (
            "apt=yes\napt-get=yes\ndpkg=yes\nsystemctl=yes\nss=yes\nip=yes\n"
            "ukui-control-center=yes\nukui-screenshot=yes\npython3=yes\nlspci=yes\n"
        ),
        "runtime": "Python 3.7.3\nv14.21.3\ngit version 2.17.1\n",
        "security": "Disabled\n",
        "failed": "0 loaded units listed.\n",
    }


class TestSections(unittest.TestCase):
    def test_split_sections(self):
        raw = (
            "@@CNB-SECTION:one@@\nhello\nworld\n"
            "@@CNB-SECTION:two@@\nsecond\n"
        )
        sections = split_sections(raw)
        self.assertEqual(sections["one"], "hello\nworld")
        self.assertEqual(sections["two"], "second")

    def test_split_ignores_noise_before_first_marker(self):
        sections = split_sections("noise\n@@CNB-SECTION:one@@\nx\n")
        self.assertEqual(list(sections.keys()), ["one"])

    def test_script_contains_all_sections_and_locale_switch(self):
        script = build_script("basic")
        for name in ("os_release", "lscpu", "meminfo", "df", "ip", "user", "tools", "runtime", "security"):
            self.assertIn("@@CNB-SECTION:" + name + "@@", script)
        self.assertIn("export LC_ALL=C", script)
        self.assertNotIn("@@CNB-SECTION:packages@@", script)
        self.assertIn("@@CNB-SECTION:packages@@", build_script("full"))

    def test_facts_script(self):
        script = build_facts_script()
        for name in ("os_release", "tools", "session", "files"):
            self.assertIn("@@CNB-SECTION:" + name + "@@", script)


class TestParsers(unittest.TestCase):
    def test_os_release(self):
        data = parse_os_release('NAME="Kylin"\nID=kylin\nVERSION_ID="v10"\n# comment\n')
        self.assertEqual(data["NAME"], "Kylin")
        self.assertEqual(data["ID"], "kylin")
        self.assertEqual(data["VERSION_ID"], "v10")

    def test_ini_like(self):
        data = parse_ini_like("[Version]\nMajorVersion=20\nMinorVersion=1060\nName[zh_CN]=中文\n")
        self.assertEqual(data["majorversion"], "20")
        self.assertEqual(data["minorversion"], "1060")
        self.assertNotIn("name[zh_cn]", data)

    def test_shell_assignments(self):
        data = parse_shell_assignments("A=1\nB=hello world\nC=\n")
        self.assertEqual(data, {"A": "1", "B": "hello world", "C": ""})

    def test_uname(self):
        data = parse_uname("Linux host 5.4.0 #1 SMP x86_64 GNU/Linux\nARCH=x86_64\nBITS=64\n")
        self.assertEqual(data["nodename"], "host")
        self.assertEqual(data["release"], "5.4.0")
        self.assertEqual(data["arch"], "x86_64")
        self.assertEqual(data["bits"], 64)

    def test_lscpu_x86(self):
        data = parse_lscpu(UosFixture.SECTIONS["lscpu"])
        self.assertEqual(data["arch"], "x86_64")
        self.assertIn("i5-8250U", data["model"])
        self.assertEqual(data["cores"], 8)
        self.assertEqual(data["sockets"], 1)
        self.assertEqual(data["vendor"], "GenuineIntel")

    def test_lscpu_arm(self):
        data = parse_lscpu(KylinFixture.SECTIONS["lscpu"])
        self.assertEqual(data["arch"], "aarch64")
        self.assertEqual(data["model"], "Kunpeng 920")

    def test_meminfo(self):
        data = parse_meminfo(UosFixture.SECTIONS["meminfo"])
        self.assertEqual(data["total_bytes"], 16301548 * 1024)
        self.assertIsNotNone(data["usage_percent"])
        self.assertIn("GB", data["total_human"])

    def test_df(self):
        rows = parse_df(UosFixture.SECTIONS["df"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["fstype"], "ext4")
        self.assertEqual(rows[0]["mount"], "/")

    def test_ip_br(self):
        interfaces = parse_ip_br(UosFixture.SECTIONS["ip"])
        names = [item["name"] for item in interfaces]
        self.assertIn("enp3s0", names)
        eth = [item for item in interfaces if item["name"] == "enp3s0"][0]
        self.assertEqual(eth["state"], "UP")
        self.assertIn("192.168.1.20/24", eth["addresses"])

    def test_route(self):
        data = parse_route(UosFixture.SECTIONS["route"])
        self.assertEqual(data["gateway"], "192.168.1.1")
        self.assertEqual(data["device"], "enp3s0")

    def test_dns(self):
        self.assertEqual(parse_dns("nameserver 1.1.1.1\n#x\n"), ["1.1.1.1"])

    def test_id(self):
        data = parse_id("uid=1000(user) gid=1000(user) groups=1000(user),27(sudo)\n")
        self.assertEqual(data["uid"], 1000)
        self.assertEqual(data["groups"], ["user", "sudo"])

    def test_tools(self):
        self.assertEqual(parse_tools("apt=yes\nrpm=no\n"), {"apt"})

    def test_runtime(self):
        data = parse_runtime(UosFixture.SECTIONS["runtime"])
        self.assertEqual(data["python3"], "3.7.3")
        self.assertEqual(data["node"], "18.19.0")
        self.assertEqual(data["java"], "1.8.0_342")
        self.assertEqual(data["gcc"], "8.3.0")
        self.assertEqual(data["git"], "2.20.1")

    def test_hostnamectl(self):
        data = parse_hostnamectl(UosFixture.SECTIONS["hostname"])
        self.assertEqual(data["static_hostname"], "uos-pc")
        self.assertEqual(data["chassis"], "laptop")

    def test_uptime(self):
        data = parse_uptime("123.5 456.7\nNOW=1000\n")
        self.assertEqual(data["uptime_seconds"], 123)
        self.assertEqual(data["now"], 1000)

    def test_kylin(self):
        data = parse_kylin(KylinFixture.SECTIONS["kylin"])
        self.assertIn("V10-SP1", data["build"])
        self.assertEqual(data["milestone"], "Desktop-V10-SP1-Release-2107")
        self.assertEqual(data["arch"], "aarch64")
        self.assertEqual(data["product"], "Kylin")

    def test_security(self):
        data = parse_security("Enforcing\nAA=enabled\nrunning\n")
        self.assertEqual(data["selinux"], "enforcing")
        self.assertEqual(data["apparmor"], "enabled")
        self.assertEqual(data["firewall"], "firewalld:running")


class TestSummarize(unittest.TestCase):
    def test_uos(self):
        result = summarize(UosFixture.SECTIONS, "basic", 120)
        os_info = result["system"]["os"]
        self.assertEqual(os_info["id"], "uos")
        self.assertEqual(os_info["family"], "debian")
        self.assertEqual(os_info["vendor"], "uos")
        self.assertEqual(os_info["build"], "1060")
        self.assertEqual(os_info["package_manager"], "apt")
        self.assertEqual(result["desktop"]["de"], "DDE")
        self.assertEqual(result["system"]["arch"], "x86_64")
        self.assertEqual(result["system"]["virt"], "kvm")
        self.assertEqual(result["network"]["default_gateway"], "192.168.1.1")
        self.assertEqual(result["privileges"]["user"], "user")
        self.assertTrue(result["privileges"]["sudo_nopasswd"])
        self.assertFalse(result["privileges"]["is_root"])
        self.assertEqual(len(result["hardware"]["disks"]), 3)
        self.assertAlmostEqual(result["hardware"]["memory"]["total_bytes"], 16301548 * 1024.0)
        self.assertEqual(result["locale"]["lang"], "zh_CN.UTF-8")
        self.assertTrue(result["tools"]["apt"])
        self.assertIn("DDE", " ".join(result["notes"]))
        self.assertTrue(any("UOS" in note for note in result["notes"]))
        self.assertTrue(any("apt" in note for note in result["notes"]))

    def test_kylin(self):
        result = summarize(KylinFixture.SECTIONS, "basic", 120)
        os_info = result["system"]["os"]
        self.assertEqual(os_info["vendor"], "kylin")
        self.assertEqual(os_info["family"], "debian")
        self.assertEqual(os_info["release_id"], "2403")
        self.assertEqual(os_info["build"], "Desktop-V10-SP1-Release-2107")
        self.assertEqual(result["desktop"]["de"], "UKUI")
        self.assertEqual(result["system"]["arch"], "aarch64")
        notes = " ".join(result["notes"])
        self.assertIn("ARM64", notes)
        self.assertIn("麒麟", notes)

    def test_rpm_family_from_tools(self):
        sections = dict(KylinFixture.SECTIONS)
        sections["os_release"] = 'NAME="NeoKylin Linux Advanced Server"\nID=neokylin\nID_LIKE="rhel fedora"\nVERSION_ID=7.6\n'
        sections["kylin"] = ""
        sections["tools"] = "yum=yes\nrpm=yes\nsystemctl=yes\n"
        result = summarize(sections, "basic", 10)
        self.assertEqual(result["system"]["os"]["family"], "rpm")
        self.assertEqual(result["system"]["os"]["vendor"], "neokylin")
        self.assertEqual(result["system"]["os"]["package_manager"], "yum")

    def test_disk_pressure_note(self):
        sections = dict(UosFixture.SECTIONS)
        sections["df"] = "Filesystem Type Size Used Avail Use% Mounted on\n/dev/x ext4 100G 95G 5G 95% /\n"
        result = summarize(sections, "basic", 10)
        self.assertTrue(any("根分区" in note for note in result["notes"]))

    def test_missing_sections_do_not_crash(self):
        result = summarize({}, "basic", 0)
        self.assertEqual(result["system"]["os"]["family"], "unknown")
        self.assertEqual(result["hardware"]["disks"], [])


class TestFacts(unittest.TestCase):
    def test_parse_facts(self):
        sections = {
            "os_release": UosFixture.SECTIONS["os_release"],
            "os_version": UosFixture.SECTIONS["os_version"],
            "kylin": "",
            "session": UosFixture.SECTIONS["session"],
            "tools": UosFixture.SECTIONS["tools"],
            "files": "/etc/os-version=yes\n/etc/kylin-build=no\n",
        }
        facts = parse_facts(sections)
        self.assertEqual(facts["os_release"]["ID"], "uos")
        self.assertIn("apt", facts["tools"])
        self.assertEqual(facts["session"]["XDG_CURRENT_DESKTOP"], "DDE")
        self.assertIn("/etc/os-version", facts["files"])
        self.assertNotIn("/etc/kylin-build", facts["files"])


class TestCollect(unittest.TestCase):
    def test_collect_fails_on_windows(self):
        if os.name != "nt":
            self.skipTest("仅在 Windows 上验证降级行为")

        class DummyConfig(object):
            probe_timeout = 5
            max_output_bytes = 1024 * 1024

        probe_instance = EnvironmentProbe(DummyConfig())
        with self.assertRaises(ApiError) as ctx:
            probe_instance.collect()
        self.assertEqual(ctx.exception.code, "unsupported_platform")

    def test_collect_uses_runner(self):
        if os.name != "posix":
            self.skipTest("需要 POSIX 才能跑探测脚本")
        fake_output = "@@CNB-SECTION:os_release@@\nID=uos\n@@CNB-SECTION:tools@@\napt=yes\n"

        class FakeResult(object):
            stdout = fake_output
            stderr = ""
            exit_code = 0

        captured = {}

        def fake_run(script, **kwargs):
            captured["script"] = script
            return FakeResult()

        class DummyConfig(object):
            probe_timeout = 5
            max_output_bytes = 1024 * 1024

        summary = EnvironmentProbe(DummyConfig(), runner_fn=fake_run).collect()
        self.assertIn("@@CNB-SECTION:lscpu@@", captured["script"])
        self.assertEqual(summary["system"]["os"]["id"], "uos")


if __name__ == "__main__":
    unittest.main()
