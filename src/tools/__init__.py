"""J.A.C. 基础工具的名称、结构化定义和执行入口。

注册范围限公网搜索、打开应用或网页、只读文件搜索和系统状态查询。
任务运行器还须按本次授权选择工具并核对参数。
"""
from .registry import get_tool_schemas, get_tool_names
from .executor import execute_tool

__all__ = ["get_tool_schemas", "get_tool_names", "execute_tool"]
