# tests/test_common.py
# common 模块单元测试

import pytest
from common.exceptions import (
    BridgeException,
    SessionNotFoundError,
    SessionConflictError,
    MaxConcurrentError,
    InvalidParameterError,
    WireHandshakeError,
    WireParseError,
    NoPendingApprovalError,
)
from common.sanitizer import sanitize


class TestExceptions:
    def test_bridge_exception_defaults(self):
        exc = BridgeException("oops")
        assert exc.http_status == 500
        assert exc.error_code == "internal_error"
        assert str(exc) == "oops"

    def test_session_not_found(self):
        exc = SessionNotFoundError("missing")
        assert exc.http_status == 404
        assert exc.error_code == "session_not_found"

    def test_session_conflict(self):
        exc = SessionConflictError("conflict")
        assert exc.http_status == 409

    def test_max_concurrent(self):
        exc = MaxConcurrentError("max")
        assert exc.http_status == 429

    def test_invalid_parameter(self):
        exc = InvalidParameterError("bad")
        assert exc.http_status == 400

    def test_wire_handshake(self):
        exc = WireHandshakeError("fail")
        assert exc.http_status == 500

    def test_wire_parse(self):
        exc = WireParseError("parse")
        assert exc.http_status == 500

    def test_no_pending_approval(self):
        exc = NoPendingApprovalError("none")
        assert exc.http_status == 400


class TestSanitizer:
    def test_api_key_mask(self):
        raw = "key is sk-" + "a" * 48 + " end"
        out = sanitize(raw)
        assert "sk-" + "a" * 48 not in out
        assert "***" in out

    def test_bearer_token_mask(self):
        raw = "Authorization: Bearer abc123.def456"
        out = sanitize(raw)
        assert "abc123.def456" not in out
        assert "Bearer ***" in out

    def test_password_mask(self):
        raw = '{"password": "secret123"}'
        out = sanitize(raw)
        assert "secret123" not in out
        assert '"password": "***"' in out

    def test_no_sensitive(self):
        raw = "hello world"
        assert sanitize(raw) == raw

    def test_private_key_mask(self):
        raw = "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"
        out = sanitize(raw)
        assert "-----BEGIN PRIVATE KEY-----" not in out
        assert "***" in out
