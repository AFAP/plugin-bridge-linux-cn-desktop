# -*- coding: utf-8 -*-
"""国产桌面 AI 桥接器 —— 目标机侧服务。

模块划分：

* ``config``     配置读写、令牌生成与校验
* ``console``    控制台/文件日志
* ``audit``      审计日志（JSONL，可按大小滚动）
* ``runner``     一次性命令执行（带超时、输出上限、进程组回收）
* ``sessions``   持久 PTY 会话（交互式 shell、sudo、TUI 程序）
* ``probe``      环境探测（发行版/架构/桌面/运行时/工具链）
* ``knowledge``  国产系统命令知识库（apt/rpm 分支 + 厂商差异）
* ``fsapi``      受限于白名单根目录的文件读写
* ``security``   令牌鉴权、来源 IP 策略、限流
* ``discovery``  局域网 UDP 广播发现
* ``web``        内置仪表盘页面
* ``server``     HTTP 路由与请求处理

所有模块只依赖 Python 标准库，最低支持 Python 3.6。
"""

import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:  # 保证 ``from version import __version__`` 永远可解析
    sys.path.insert(0, _ROOT)

from version import __version__  # noqa: E402,F401  (对外暴露版本号)

__all__ = ["__version__"]
