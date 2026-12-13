"""百炼业务空间及密钥仅保存在本机，不读写通用 GUI 配置或进程环境。"""

from dataclasses import dataclass
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


MODEL = "qwen3.8-omni-flash-realtime"
CONFIG_PATH = Path(__file__).resolve().parents[2] / "secrets/bailian.json"
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.(?:cn-beijing|ap-southeast-1)\.maas\.aliyuncs\.com")


@dataclass(frozen=True, repr=False)
class BailianConfig:
    """独立于应用通用设置，实例和字段均不在异常或调试表示中输出凭据。"""

    api_host: str = ""
    api_key: str = ""

    @classmethod
    def load(cls):
        """仅显式配置或启动百炼时读取，允许新机器尚未创建本机文件。"""
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError):
            raise ValueError("无法读取 secrets/bailian.json，请检查文件权限和 JSON 格式") from None
        if not isinstance(data, dict) or any(not isinstance(data.get(k, ""), str) for k in ("api_host", "api_key")):
            raise ValueError("secrets/bailian.json 的 api_host 和 api_key 必须为字符串")
        return cls(data.get("api_host", "").strip().lower(), data.get("api_key", "").strip())

    def validate(self):
        """只向指定地域的百炼业务空间发送合法的单行 Bearer 凭据。"""
        if not self.api_key or not self.api_host:
            raise ValueError("请在「百炼配置」或 secrets/bailian.json 填写 API Host 和 API Key")
        if (not _HOST.fullmatch(self.api_host) or self.api_host.startswith(("trial.", "workspaceid.", "sk-"))):
            raise ValueError("请填写北京或新加坡业务空间的 API Host，不含协议、端口和路径")
        if not re.fullmatch(r"[!-~]{1,1024}", self.api_key):
            raise ValueError("API Key 格式错误，请检查空格、换行或非英文字符")

    def save(self):
        """原子替换单独的凭据文件，临时文件同样只允许当前用户访问。"""
        self.validate()
        CONFIG_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle = NamedTemporaryFile(mode="w", dir=CONFIG_PATH.parent, encoding="utf-8", delete=False)
        temp = Path(handle.name)
        try:
            with handle:
                json.dump({"api_host": self.api_host, "api_key": self.api_key}, handle, indent=2)
                handle.write("\n")
            temp.replace(CONFIG_PATH)
        finally:
            temp.unlink(missing_ok=True)
