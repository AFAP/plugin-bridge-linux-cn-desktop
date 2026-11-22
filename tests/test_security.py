# -*- coding: utf-8 -*-
"""访问控制：IP 策略、限流、命令黑名单（服务不做鉴权）。"""

import time
import unittest

from bridge.security import (
    CommandGuard,
    IpPolicy,
    RateLimiter,
    client_ip,
    parse_client_rules,
)


class TestIpPolicy(unittest.TestCase):
    def test_loopback_always_allowed(self):
        policy = IpPolicy([], allow_public=False)
        self.assertTrue(policy.check("127.0.0.1")[0])
        self.assertTrue(policy.check("::1")[0])

    def test_private_allowed_by_default(self):
        policy = IpPolicy([], allow_public=False)
        self.assertTrue(policy.check("192.168.1.20")[0])
        self.assertTrue(policy.check("10.1.2.3")[0])
        self.assertTrue(policy.check("172.16.5.5")[0])

    def test_public_denied_by_default(self):
        policy = IpPolicy([], allow_public=False)
        allowed, reason = policy.check("8.8.8.8")
        self.assertFalse(allowed)
        self.assertIn("内网", reason)

    def test_allow_public_switch(self):
        self.assertTrue(IpPolicy([], allow_public=True).check("8.8.8.8")[0])

    def test_whitelist_restricts(self):
        policy = IpPolicy(["192.168.1.0/24"], allow_public=False)
        self.assertTrue(policy.check("192.168.1.5")[0])
        self.assertFalse(policy.check("192.168.2.5")[0])
        # 本机调试永远放行
        self.assertTrue(policy.check("127.0.0.1")[0])

    def test_wildcard(self):
        self.assertTrue(IpPolicy(["*"], allow_public=False).check("8.8.8.8")[0])

    def test_invalid_rules_reported(self):
        parsed, invalid = parse_client_rules(["192.168.1.0/24", "not-an-ip"])
        self.assertEqual(len(parsed), 1)
        self.assertEqual(invalid, ["not-an-ip"])

    def test_invalid_client_ip(self):
        allowed, _ = IpPolicy([], allow_public=True).check("not-an-ip")
        self.assertFalse(allowed)


class TestRateLimiter(unittest.TestCase):
    def test_limit_and_reset(self):
        limiter = RateLimiter(2, window_seconds=60)
        self.assertTrue(limiter.check("a")[0])
        self.assertTrue(limiter.check("a")[0])
        allowed, retry, remaining = limiter.check("a")
        self.assertFalse(allowed)
        self.assertGreaterEqual(retry, 1)
        self.assertEqual(remaining, 0)
        # 不同 key 互不影响
        self.assertTrue(limiter.check("b")[0])
        limiter.reset("a")
        self.assertTrue(limiter.check("a")[0])

    def test_zero_means_unlimited(self):
        limiter = RateLimiter(0)
        for _ in range(50):
            self.assertTrue(limiter.check("a")[0])

    def test_window_expiry(self):
        limiter = RateLimiter(1, window_seconds=0.15)
        self.assertTrue(limiter.check("a")[0])
        self.assertFalse(limiter.check("a")[0])
        time.sleep(0.2)
        self.assertTrue(limiter.check("a")[0])


class TestCommandGuard(unittest.TestCase):
    def test_no_patterns_allows_everything(self):
        guard = CommandGuard([])
        self.assertIsNone(guard.check("rm -rf /"))

    def test_pattern_hit(self):
        guard = CommandGuard([r"rm\s+-rf", r"mkfs\."])
        self.assertEqual(guard.check("rm -rf /tmp/x"), r"rm\s+-rf")
        self.assertEqual(guard.check("MKFS.ext4 /dev/sda1"), r"mkfs\.")
        self.assertIsNone(guard.check("ls -la"))

    def test_invalid_pattern_ignored(self):
        guard = CommandGuard(["[unclosed"])
        self.assertEqual(guard.patterns, [])


class TestClientIp(unittest.TestCase):
    def test_peer_used_by_default(self):
        self.assertEqual(client_ip("192.168.1.5", {"X-Forwarded-For": "1.1.1.1"}), "192.168.1.5")

    def test_forwarded_when_trusted(self):
        headers = {"X-Forwarded-For": "10.0.0.9, 192.168.1.5"}
        self.assertEqual(client_ip("192.168.1.5", headers, trust_forwarded_for=True), "10.0.0.9")

    def test_invalid_forwarded_falls_back(self):
        headers = {"X-Forwarded-For": "spoof"}
        self.assertEqual(client_ip("192.168.1.5", headers, trust_forwarded_for=True), "192.168.1.5")


if __name__ == "__main__":
    unittest.main()
