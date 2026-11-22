# -*- coding: utf-8 -*-
"""内置仪表盘：把 dashboard.html 渲染出来。

不需要 node、不需要外网 CDN，模板里只替换名称、版本、主机名三个占位符。
"""

import html
import os

_TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.html")

_FALLBACK = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>国产桌面 AI 桥接器</title></head>
<body style="font-family:sans-serif;padding:24px">
<h1>国产桌面 AI 桥接器 v{version}</h1>
<p>仪表盘模板缺失（dashboard.html 未随包分发），但 HTTP 接口本身正常。</p>
<p>健康检查：<a href="/health">/health</a></p>
</body></html>
"""


class Dashboard(object):
    """惰性加载并缓存模板。"""

    def __init__(self, name, version, hostname, template_path=None):
        self.name = name
        self.version = version
        self.hostname = hostname
        self.template_path = template_path or _TEMPLATE_PATH
        self._template = None

    def _load(self):
        if self._template is not None:
            return self._template
        try:
            with open(self.template_path, "r", encoding="utf-8") as stream:
                self._template = stream.read()
        except OSError:
            self._template = _FALLBACK
        return self._template

    def render(self):
        template = self._load()
        return (
            template.replace("{{NAME}}", html.escape(str(self.name)))
            .replace("{{VERSION}}", html.escape(str(self.version)))
            .replace("{{HOSTNAME}}", html.escape(str(self.hostname)))
        )


class Favicon(object):
    """一个 1x1 的 SVG 图标，避免浏览器请求 404。"""

    CONTENT_TYPE = "image/svg+xml"
    BODY = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="8" fill="#0e1116"/>'
        '<path d="M8 20l5-8 4 6 3-4 4 6z" fill="#4cc2ff"/>'
        "</svg>"
    ).encode("utf-8")
