"""
Provider-layer configuration, loaded from config/providers.json.

The file is OPTIONAL and holds NO secrets (keys come from environment variables
only). A missing file, unreadable file, bad JSON or a wrongly-typed field never
raises: each bad field falls back to its default and a note is appended to
`ProviderConfig.warnings` so the problem is visible without breaking startup.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = ROOT / "config" / "providers.json"
DEFAULT_USAGE_LOG = ROOT / "logs" / "provider_usage.jsonl"
DEFAULT_BUDGET_STATE = ROOT / "logs" / "provider_budget.json"

PROVIDER_NAMES = ("gemini", "anthropic", "openai")
MODES = ("manual", "auto", "rotation", "fallback")

DEFAULT_COOLDOWNS = {"quota": 300.0, "unavailable": 30.0, "auth": 600.0}
DEFAULT_TIMEOUTS = {"default": 30.0}


@dataclass
class ProviderConfig:
    mode: str = "fallback"
    manual_provider: Optional[str] = None
    order: list[str] = field(default_factory=lambda: list(PROVIDER_NAMES))
    enabled: dict[str, bool] = field(default_factory=dict)       # missing => True
    models: dict[str, str] = field(default_factory=dict)         # provider -> model id
    fallback_models: dict[str, list] = field(default_factory=dict)  # provider -> same-vendor fallbacks
    prices: dict[str, dict[str, list]] = field(default_factory=dict)  # provider -> model -> [in,out]
    rotation: list[str] = field(default_factory=list)            # empty => use `order`
    daily_budget_usd: Optional[float] = 2.0                      # None disables the cap
    max_attempts: int = 3
    timeouts: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_TIMEOUTS))
    cooldowns: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_COOLDOWNS))
    # Route the agent stack's LLM calls (planner, goals) via the router instead
    # of core.gemini. None = automatic (Phase 3 / P3.8): on when two or more
    # providers have a key (failover + independent judge), else off. An
    # explicit true/false in config/providers.json always wins.
    use_router_for_agents: Optional[bool] = None
    warnings: list[str] = field(default_factory=list)

    def is_enabled(self, name: str) -> bool:
        return self.enabled.get(name, True)

    def timeout_for(self, name: str) -> float:
        return self.timeouts.get(name, self.timeouts.get("default", 30.0))

    def rotation_list(self) -> list[str]:
        return list(self.rotation or self.order)


def _str_list(val: Any, warn: list[str], key: str) -> Optional[list[str]]:
    if isinstance(val, list) and all(isinstance(v, str) for v in val):
        return [v.strip().lower() for v in val if v.strip()]
    warn.append(f"{key}: expected a list of strings; using default")
    return None


def _num_map(val: Any, warn: list[str], key: str, defaults: dict) -> dict[str, float]:
    out = dict(defaults)
    if not isinstance(val, dict):
        warn.append(f"{key}: expected an object; using default")
        return out
    for k, v in val.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            out[str(k)] = float(v)
        else:
            warn.append(f"{key}.{k}: expected a positive number; ignored")
    return out


def parse_config(data: Any) -> ProviderConfig:
    """Build a ProviderConfig from decoded JSON, tolerating bad fields."""
    cfg = ProviderConfig()
    warn = cfg.warnings
    if not isinstance(data, dict):
        warn.append("top level must be a JSON object; using defaults")
        return cfg

    mode = data.get("mode")
    if mode is not None:
        if isinstance(mode, str) and mode.lower() in MODES:
            cfg.mode = mode.lower()
        else:
            warn.append(f"mode: must be one of {MODES}; using {cfg.mode!r}")

    mp = data.get("manual_provider")
    if isinstance(mp, str) and mp.strip():
        cfg.manual_provider = mp.strip().lower()
    elif mp is not None:
        warn.append("manual_provider: expected a string; ignored")

    for key in ("order", "rotation"):
        if key in data:
            lst = _str_list(data[key], warn, key)
            if lst is not None:
                setattr(cfg, key, lst)

    if "enabled" in data:
        en = data["enabled"]
        if isinstance(en, dict) and all(isinstance(v, bool) for v in en.values()):
            cfg.enabled = {str(k).lower(): v for k, v in en.items()}
        else:
            warn.append("enabled: expected {provider: bool}; using default")

    if "models" in data:
        mo = data["models"]
        if isinstance(mo, dict) and all(isinstance(v, str) and v.strip() for v in mo.values()):
            cfg.models = {str(k).lower(): v.strip() for k, v in mo.items()}
        else:
            warn.append("models: expected {provider: model-id}; using default")

    if "fallback_models" in data:
        fm = data["fallback_models"]
        if isinstance(fm, dict) and all(isinstance(v, list) and all(isinstance(x, str) for x in v)
                                        for v in fm.values()):
            cfg.fallback_models = {str(k).lower(): [x.strip() for x in v if x.strip()][:3]
                                   for k, v in fm.items()}
        else:
            warn.append("fallback_models: expected {provider: [model-id, ...]}; ignored")

    if "prices" in data:
        pr = data["prices"]
        ok = isinstance(pr, dict)
        clean: dict = {}
        if ok:
            for prov, table in pr.items():
                if not isinstance(table, dict):
                    ok = False
                    break
                clean[str(prov).lower()] = {
                    m: tuple(float(x) for x in p) for m, p in table.items()
                    if isinstance(p, list) and len(p) == 2
                    and all(isinstance(x, (int, float)) and x >= 0 for x in p)}
        if ok:
            cfg.prices = clean
        else:
            warn.append("prices: expected {provider: {model: [in, out]}}; ignored")

    if "daily_budget_usd" in data:
        b = data["daily_budget_usd"]
        if b is None:
            cfg.daily_budget_usd = None
        elif isinstance(b, (int, float)) and not isinstance(b, bool) and b >= 0:
            cfg.daily_budget_usd = float(b)
        else:
            warn.append("daily_budget_usd: expected a number >= 0 or null; using default")

    if "max_attempts" in data:
        ma = data["max_attempts"]
        if isinstance(ma, int) and not isinstance(ma, bool) and 1 <= ma <= 10:
            cfg.max_attempts = ma
        else:
            warn.append("max_attempts: expected an integer 1..10; using default")

    if "use_router_for_agents" in data:
        flag = data["use_router_for_agents"]
        if isinstance(flag, bool):
            cfg.use_router_for_agents = flag
        else:
            warn.append("use_router_for_agents: expected true/false; using default")

    if "timeouts" in data:
        cfg.timeouts = _num_map(data["timeouts"], warn, "timeouts", DEFAULT_TIMEOUTS)
    if "cooldowns" in data:
        cfg.cooldowns = _num_map(data["cooldowns"], warn, "cooldowns", DEFAULT_COOLDOWNS)
    return cfg


def load_config(path: Optional[Path | str] = None) -> ProviderConfig:
    """Load config; a missing/invalid file yields safe defaults, never an error."""
    p = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not p.exists():
        return ProviderConfig()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        cfg = ProviderConfig()
        cfg.warnings.append(f"could not read {p.name}: {type(exc).__name__}; using defaults")
        return cfg
    return parse_config(data)
