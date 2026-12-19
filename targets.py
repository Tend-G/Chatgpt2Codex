"""Read-only snapshot of a Codex destination. Never persist credentials or live settings."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import tomllib
from urllib.parse import urlsplit


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:32]


def current_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().resolve()


def read_file(path, parser):
    try:
        return parser(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise ValueError(f"无法读取 {path.name}，请检查权限和格式后刷新。") from None


def cc_selection(home):
    # CC Switch can change the upstream without changing the loopback URL.
    # Do not open its provider database, which contains credentials.
    settings = read_file(Path.home() / ".cc-switch/settings.json", json.loads)
    managed = settings.get("codexConfigDir") or Path.home() / ".codex"
    if home != Path(managed).expanduser().resolve():
        return ""
    return settings.get("currentProviderCodex") or ""


def endpoint_label(url):
    if not url:
        return "默认接口"
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host or parsed.scheme not in ("http", "https"):
            raise ValueError
        port = f":{parsed.port}" if parsed.port else ""
    except ValueError:
        raise ValueError("接口地址无效，请检查 Codex 配置。") from None
    return f"{parsed.scheme}://{'[' + host + ']' if ':' in host else host}{port}"


@dataclass(frozen=True)
class Target:
    home: Path
    override: str
    provider: str
    providers: tuple[str, ...]
    model: str
    endpoint: str
    auth: str
    cc: str
    scope: str
    route: str
    isolation: str

    @property
    def summary(self):
        cc = f" · CC Switch 选择 {self.cc}" if self.cc else ""
        return f"{self.provider} · {self.model} · {self.endpoint} · {self.auth}{cc}"

    def check(self):
        if read_target(self.home, self.override, self.isolation) != self:
            raise ValueError("目标环境已变化，请刷新并重新确认。")


def route_signature(provider, cfg):
    spec = (cfg.get("model_providers") or {}).get(provider) or {}
    url = spec.get("base_url")
    if provider == "openai":
        url = cfg.get("openai_base_url") or os.environ.get("OPENAI_BASE_URL")
    return url, digest(url, spec.get("name"), spec.get("env_key"))


def read_target(home=None, override="", isolation=""):
    home = Path(home).resolve() if home else current_home()
    if not home.is_dir():
        raise ValueError("请选择已存在的 Codex 数据目录（CODEX_HOME）。")
    try:
        return _read_target(home, override, isolation.strip())
    except (AttributeError, TypeError, KeyError):
        raise ValueError("目标配置格式异常，请检查 Codex 和 CC Switch 设置。") from None


def _read_target(home, override, isolation):
    cfg = read_file(home / "config.toml", tomllib.loads)
    if cfg.get("profile"):
        profile = cfg.get("profiles", {}).get(cfg["profile"], {})
        cfg = {**cfg, **profile}
    active = cfg.get("model_provider") or "openai"
    specs = cfg.get("model_providers", {})
    providers = tuple(dict.fromkeys([active, "openai", *specs]))
    provider = override or active
    if provider not in providers or not re.fullmatch(r"[a-zA-Z0-9_.-]+", provider):
        raise ValueError("所选服务商不存在或标识无效，请刷新。")
    spec = specs.get(provider, {})
    url, route = route_signature(provider, cfg)
    # An explicitly selected local proxy can still be managed by CC Switch
    # even when a different provider is configured as the default.
    endpoint = endpoint_label(url)
    local = url and urlsplit(url).hostname in ("127.0.0.1", "localhost", "::1")
    cc = cc_selection(home) if provider == active or local else ""
    # Distinguish API key changes without putting any credential in the target,
    # UI, command line or transcript. Ignore rotating OAuth access/refresh tokens.
    auth = read_file(home / "auth.json", json.loads)
    account = (auth.get("tokens") or {}).get("account_id")
    env_key = spec.get("env_key")
    key = spec.get("experimental_bearer_token") or (os.getenv(env_key) if env_key else None)
    if key or env_key:
        mode = "API Key" if key else "API 环境变量未设置"
    elif spec.get("auth") or spec.get("gateway_oauth"):
        mode = "网关认证"
    elif account:
        mode = "ChatGPT 缓存 " + digest(account)[:8]
    else:
        key = auth.get("OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY")
        mode = "API Key" if key else "认证未确认"
    headers = [os.getenv(name) for name in (spec.get("env_http_headers") or {}).values()]
    scope = digest(os.path.normcase(str(home)), provider, spec, url, cc, account, key, headers,
                   auth.get("auth_mode"), auth.get("OPENAI_API_KEY"), isolation)
    return Target(home, override, provider, providers, cfg.get("model") or "默认模型",
                  endpoint, mode, digest(cc)[:8] if cc else "", scope, route, isolation)
