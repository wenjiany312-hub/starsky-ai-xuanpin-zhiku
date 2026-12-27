from pathlib import Path
from typing import List, Optional
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """
    系统全局配置类，基于 Pydantic BaseSettings 自动加载环境变量。
    用户在界面里改的设置（模型 Key、角色模型、数据源开关）不在这里，见 settings_store.py。
    """
    APP_NAME: str = "AI 选品智库"
    APP_VERSION: str = "5.0.0"
    API_V1_PREFIX: str = "/api/v1"
    BUNDLED_ONLY: bool = False  # 本机内测禁用外部知识库自动发现
    LOCAL_OFFLINE: bool = False  # 本机内测离线隔离：禁用外部探活与出站连接
    MCP_SCAN_HOME: str = ""  # 可选：显式只读扫描本机 Agent MCP 配置的根目录
    DEBUG: bool = False
    SERVER_HOST: str = "127.0.0.1"
    SERVER_PORT: int = 8006

    # 路径配置
    BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent.parent
    KNOWLEDGE_HUB_DIR: Path = BASE_DIR / "knowledge_hub"
    STORAGE_DIR: Path = BASE_DIR / "data_storage"
    RUNS_DIR: Path = BASE_DIR / "data_storage" / "runs"
    UPLOADS_DIR: Path = BASE_DIR / "data_storage" / "uploads"
    LOCAL_CONFIG_DIR: Path = BASE_DIR / "config" / "local"
    METHOD_PACKS_DIR: Path = BASE_DIR / "method_packs"

    # 星空 Agent 产物目录：导出时在 STARSKY_ROOT_DIR/<日期>_<标题>/ 下落一套 S1 标准文件。
    # 默认与星空 Codex/Claude 版一致（~/Starsky-Claude/product_runs）；
    # 有工作区时用 STARSKY_WORKSPACE 指向工作区根目录，会自动补 product_runs。
    STARSKY_ROOT_DIR: Path = Path.home() / "Starsky-Claude" / "product_runs"
    # 星空插件安装目录；留空则自动发现已安装的最新版本（用来读 workflow_state 模板）
    STARSKY_PLUGIN_DIR: str = ""

    # 可选外部知识库候选路径（通过环境变量、本地配置或同级目录自动发现，默认兜底内置 knowledge_hub）
    STARSKY_SELECTION_KB_PATH: str = ""
    STARSKY_ADS_KB_PATH: str = ""
    STARSKY_VOC_DATA_PATH: str = ""
    PRIMARY_SELECTION_KB_PATH: str = str((BASE_DIR.parent / "06-选品知识库").resolve())
    SECONDARY_SELECTION_KB_PATH: str = ""

    def _stored_path(self, key: str) -> str:
        try:
            from app.core.jsonio import read_json
            data = read_json(self.LOCAL_CONFIG_DIR / "settings.json", default={}) or {}
            paths = data.get("paths") if isinstance(data, dict) else {}
            return str((paths or {}).get(key) or "").strip()
        except Exception:
            return ""

    def resolve_selection_kb_paths(self) -> List[Path]:
        if self.BUNDLED_ONLY:
            return []
        raw = [
            self.STARSKY_SELECTION_KB_PATH.strip(),
            self._stored_path("selection_kb_path"),
            str(self.BASE_DIR.parent / "06-选品知识库"),
            self.PRIMARY_SELECTION_KB_PATH,
            self.SECONDARY_SELECTION_KB_PATH,
        ]
        out: List[Path] = []
        seen = set()
        for item in raw:
            if not item:
                continue
            p = Path(item).expanduser()
            key = str(p)
            if key not in seen:
                seen.add(key)
                out.append(p)
        return out

    def resolve_ads_kb_paths(self) -> List[Path]:
        if self.BUNDLED_ONLY:
            return []
        raw = [
            self.STARSKY_ADS_KB_PATH.strip(),
            self._stored_path("ads_kb_path"),
            str(self.BASE_DIR.parent / "04-广告知识库"),
        ]
        out: List[Path] = []
        seen = set()
        for item in raw:
            if not item:
                continue
            p = Path(item).expanduser()
            key = str(p)
            if key not in seen:
                seen.add(key)
                out.append(p)
        return out

    def resolve_voc_data_dir(self) -> Path:
        if self.BUNDLED_ONLY:
            return self.STORAGE_DIR / "voc"
        raw = [
            self.STARSKY_VOC_DATA_PATH.strip(),
            self._stored_path("voc_data_path"),
            str(self.BASE_DIR.parent / "voc-data"),
        ]
        for item in raw:
            if not item:
                continue
            p = Path(item).expanduser()
            if p.exists():
                return p
        return self.BASE_DIR.parent / "voc-data"

    # 模型网关（可被 config/local/settings.json 覆盖）
    DEEPSEEK_API_KEY: Optional[str] = None
    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com/v1"
    GLM_API_KEY: Optional[str] = None
    GLM_BASE_URL: str = "https://open.bigmodel.cn/api/paas/v4"
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OLLAMA_BASE_URL: str = "http://localhost:11434/v1"
    # MagPie 本地模型网关（OpenAI 兼容，自动路由到已配置的账号或 API，免 Key）
    MAGPIE_BASE_URL: str = "http://127.0.0.1:3425/v1"

    # 只允许本机前端访问（开发态 Vite 5173 + 一体化 8006）
    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8006",
        "http://127.0.0.1:8006",
    ]

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


settings = Settings()
