# common/exceptions.py
# 领域异常与 HTTP 异常映射


class BridgeException(Exception):
    """Bridge 领域异常基类"""
    http_status: int = 500
    error_code: str = "internal_error"

    def __init__(self, message: str = ""):
        super().__init__(message)
        self.message = message


class SessionNotFoundError(BridgeException):
    """Session 不存在异常"""
    http_status = 404
    error_code = "session_not_found"


class SessionConflictError(BridgeException):
    """Session 冲突异常（同 session_id 已有运行中任务）"""
    http_status = 409
    error_code = "session_already_running"


class MaxConcurrentError(BridgeException):
    """并发任务数超限异常"""
    http_status = 429
    error_code = "max_concurrent_tasks_exceeded"


class InvalidParameterError(BridgeException):
    """参数非法异常"""
    http_status = 400
    error_code = "invalid_parameter"


class WireHandshakeError(BridgeException):
    """Wire 协议握手失败异常"""
    http_status = 500
    error_code = "wire_protocol_handshake_failed"


class WireParseError(BridgeException):
    """Wire 协议解析异常"""
    http_status = 500
    error_code = "wire_protocol_parse_error"


class NoPendingApprovalError(BridgeException):
    """无挂起审批请求异常"""
    http_status = 400
    error_code = "no_pending_approval"


class SpawnFailedError(BridgeException):
    """子进程启动失败异常"""
    http_status = 500
    error_code = "spawn_failed"
