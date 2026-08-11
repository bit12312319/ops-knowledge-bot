"""工具错误类型 -- 统一错误分类，供调用方做类型化处理"""


class ToolErrorCode:
    """错误码常量，注入到 _run() 返回的 JSON 的 error_type 字段"""
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"
    UNKNOWN = "unknown"


