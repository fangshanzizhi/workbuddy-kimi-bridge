# common/sanitizer.py
# 日志脱敏：检测并掩码敏感信息

import re

# 敏感信息正则模式列表
_SENSITIVE_PATTERNS = [
    # OpenAI / Kimi / 通用 API Key
    (re.compile(r"(sk-[a-zA-Z0-9]{20,64})"), r"***"),
    # Bearer Token
    (re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\+\/=\.]+"), r"\1***"),
    # 阿里云 / 腾讯云 AccessKey
    (re.compile(r"(LTAI[a-zA-Z0-9]{12,20})"), r"***"),
    (re.compile(r"(AKID[a-zA-Z0-9]{32,})"), r"***"),
    # 密码字段
    (re.compile(r'("password"\s*[:=]\s*")[^"]*(")'), r"\1***\2"),
    # 私钥片段
    (re.compile(r"(-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----)"), r"***"),
]


def sanitize(text: str) -> str:
    """
    对输入文本进行敏感信息脱敏处理。

    Args:
        text: 原始文本

    Returns:
        脱敏后的文本
    """
    for pattern, repl in _SENSITIVE_PATTERNS:
        text = pattern.sub(repl, text)
    return text
