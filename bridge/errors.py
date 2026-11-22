# -*- coding: utf-8 -*-
"""统一的 API 错误类型。

所有错误最终都会被 HTTP 层翻译成：

    {"ok": false, "error": {"code": "...", "message": "...", "hint": "..."}}
"""


class ApiError(Exception):
    """带 HTTP 状态码与机器可读错误码的异常。"""

    def __init__(self, status, code, message, hint=None, details=None):
        Exception.__init__(self, message)
        self.status = int(status)
        self.code = str(code)
        self.message = str(message)
        self.hint = hint
        self.details = details or {}

    def to_dict(self):
        payload = {"code": self.code, "message": self.message}
        if self.hint:
            payload["hint"] = self.hint
        if self.details:
            payload["details"] = self.details
        return payload

    def __repr__(self):
        return "ApiError({0}, {1!r})".format(self.status, self.code)


def bad_request(message, code="bad_request", hint=None, details=None):
    return ApiError(400, code, message, hint, details)


def unauthorized(message, code="unauthorized", hint=None):
    return ApiError(401, code, message, hint)


def forbidden(message, code="forbidden", hint=None):
    return ApiError(403, code, message, hint)


def not_found(message, code="not_found", hint=None):
    return ApiError(404, code, message, hint)


def method_not_allowed(message="该路径不支持此 HTTP 方法", code="method_not_allowed"):
    return ApiError(405, code, message)


def conflict(message, code="conflict", hint=None):
    return ApiError(409, code, message, hint)


def payload_too_large(message, code="payload_too_large", hint=None):
    return ApiError(413, code, message, hint)


def too_many_requests(message, code="too_many_requests", hint=None):
    return ApiError(429, code, message, hint)


def internal(message="服务端内部错误", code="internal_error", hint=None):
    return ApiError(500, code, message, hint)


def unavailable(message, code="unavailable", hint=None):
    return ApiError(503, code, message, hint)


def timeout_error(message="操作超时", code="timeout", hint=None):
    return ApiError(504, code, message, hint)
