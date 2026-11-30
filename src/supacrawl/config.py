"""Typed configuration for supacrawl: a GUI-tunable settings schema, an env-only
secrets model, and a local TOML store.

This is the control-plane seam (#138). A separate observability/control-plane
dashboard consumes ``config_schema()`` to render a settings form, and reads or
writes the store through ``load_config()`` / ``save_config()`` — one load/save
API the CLI and a GUI share. The CLI manages it with ``supacrawl config``.

One model, ``Settings``, holds everything the process reads from its
environment; ``get_settings()`` resolves it once per environment and store state
and every module reads it from there. No other module touches ``os.environ``.

- ``SupacrawlConfig`` — the tunable scrape/search knobs, each annotated with
  ``x-ui`` metadata (``group`` / ``order`` / ``widget`` / ``help`` and an
  optional ``visible_when``). It is the TOML store's schema; no secret lives in it.
- ``Settings`` — ``SupacrawlConfig`` plus the environment-only keys: credentials
  (never stored, never dumped, never repr'd), guards, LLM endpoint, directories.
- ``SupacrawlSecrets`` — a presence view of the credentials; only whether each
  is set is ever returned.

Precedence, lowest to highest: model default < stored TOML < environment. A
caller's per-invocation argument (a CLI flag) overrides all three at the call
site. An invalid environment or stored value is dropped with a warning and the
default stands, so a typo never stops a scrape.
"""

from __future__ import annotations

import logging
import os
import tomllib
from pathlib import Path
from typing import Annotated, Any, Literal

import tomli_w
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, field_validator

_ENV_PREFIX = "SUPACRAWL_"
_DEFAULT_CONFIG_PATH = Path("~/.supacrawl/config.toml")
_LOGGER = logging.getLogger(__name__)


def _truthy(value: Any) -> Any:
    return value.strip().lower() in {"1", "true", "yes", "on"} if isinstance(value, str) else value


def _not_falsy(value: Any) -> Any:
    return value.strip().lower() not in {"0", "false", "no"} if isinstance(value, str) else value


def _non_negative(value: Any) -> Any:
    try:
        return max(0.0, float(value))
    except TypeError, ValueError:
        return value


Flag = Annotated[bool, BeforeValidator(_truthy)]


def _ui(
    *,
    group: str,
    order: int,
    widget: str,
    help: str,
    visible_when: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the ``json_schema_extra`` carrying GUI render metadata for one field.

    Mirrors the sister-project (ragify) ``x-ui`` convention so a dashboard can
    render a settings form directly from the emitted JSON schema.

    Args:
        group: Logical group the field belongs to (form section).
        order: Sort order within the group (gaps of 10 leave room to insert).
        widget: Suggested control — ``toggle`` / ``slider`` / ``number`` /
            ``dropdown`` / ``text`` / ``tags`` / ``path``.
        help: User-facing help text.
        visible_when: Optional conditional-visibility rule, e.g.
            ``{"metrics": True}``.

    Returns:
        A dict suitable for a Pydantic ``Field(json_schema_extra=...)``.
    """
    ui: dict[str, Any] = {"group": group, "order": order, "widget": widget, "help": help}
    if visible_when is not None:
        ui["visible_when"] = visible_when
    return {"x-ui": ui}


class SupacrawlConfig(BaseModel):
    """GUI-tunable scrape and search defaults, annotated for a settings form.

    Every field carries ``x-ui`` metadata. No secrets — credentials live in
    ``SupacrawlSecrets``. These are standing defaults; a per-request CLI flag or
    API argument still overrides them at the call site.
    """

    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    # --- Browser ---------------------------------------------------------
    timeout: int = Field(
        default=60000,
        ge=1000,
        le=300000,
        title="Page timeout (ms)",
        json_schema_extra=_ui(
            group="browser",
            order=10,
            widget="slider",
            help="How long to wait for a page to load before giving up, in milliseconds.",
        ),
    )
    headless: Flag = Field(
        default=True,
        title="Headless",
        json_schema_extra=_ui(
            group="browser",
            order=20,
            widget="toggle",
            help="Run the browser without a visible window. Turn off only for debugging.",
        ),
    )
    wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] = Field(
        default="domcontentloaded",
        title="Wait until",
        json_schema_extra=_ui(
            group="browser",
            order=30,
            widget="dropdown",
            help="Page readiness signal to wait for. 'networkidle' is the most thorough but the slowest.",
        ),
    )
    user_agent: str | None = Field(
        default=None,
        title="User agent",
        json_schema_extra=_ui(
            group="browser",
            order=40,
            widget="text",
            help="Override the browser User-Agent string. Leave blank to use the engine default.",
        ),
    )

    # --- Locale ----------------------------------------------------------
    locale: str = Field(
        default="en-US",
        title="Locale",
        json_schema_extra=_ui(
            group="locale",
            order=10,
            widget="text",
            help="Browser locale, e.g. en-AU or de-DE. Maps to the Accept-Language header.",
        ),
    )
    timezone: str = Field(
        default="UTC",
        title="Timezone",
        json_schema_extra=_ui(
            group="locale",
            order=20,
            widget="text",
            help="Browser timezone, e.g. Australia/Brisbane or Europe/Berlin.",
        ),
    )

    # --- Anti-bot --------------------------------------------------------
    engine: Literal["playwright", "patchright", "camoufox"] | None = Field(
        default=None,
        title="Engine",
        json_schema_extra=_ui(
            group="anti_bot",
            order=10,
            widget="dropdown",
            help="Pin a browser engine. Leave unset to let supacrawl auto-escalate from the cheapest that works.",
        ),
    )
    stealth: bool = Field(
        default=False,
        title="Stealth",
        json_schema_extra=_ui(
            group="anti_bot",
            order=20,
            widget="toggle",
            help="Start with enhanced anti-bot evasion (Patchright). Usually unnecessary — escalation handles it.",
        ),
    )
    escalate: bool = Field(
        default=True,
        title="Auto-escalate",
        json_schema_extra=_ui(
            group="anti_bot",
            order=30,
            widget="toggle",
            help="Automatically climb the stealth/engine ladder when a result looks blocked or thin.",
        ),
    )
    solve_captcha: bool = Field(
        default=False,
        title="Solve CAPTCHAs",
        json_schema_extra=_ui(
            group="anti_bot",
            order=40,
            widget="toggle",
            help="Attempt CAPTCHA solving (needs a CAPTCHA API key). Each solve costs money.",
        ),
    )

    # --- Content ---------------------------------------------------------
    only_main_content: bool = Field(
        default=True,
        title="Main content only",
        json_schema_extra=_ui(
            group="content",
            order=10,
            widget="toggle",
            help="Strip navigation, headers, and footers, keeping the main article body.",
        ),
    )

    # --- Search ----------------------------------------------------------
    search_providers: str | None = Field(
        default=None,
        title="Search providers",
        json_schema_extra=_ui(
            group="search",
            order=10,
            widget="tags",
            help="Ordered, comma-separated provider fallback chain, e.g. brave,tavily,serper,duckduckgo.",
        ),
    )
    search_provider: Literal["duckduckgo", "brave"] = Field(
        default="brave",
        title="Legacy single provider",
        json_schema_extra=_ui(
            group="search",
            order=20,
            widget="dropdown",
            help="Single provider used when no fallback chain is set. Prefer the providers chain above.",
        ),
    )
    search_rate_limit: float | None = Field(
        default=None,
        ge=0.1,
        le=100.0,
        title="Search rate limit (req/s)",
        json_schema_extra=_ui(
            group="search",
            order=30,
            widget="number",
            help="Throttle search requests per second. Leave blank to use each provider's default.",
        ),
    )

    # --- Memory ----------------------------------------------------------
    strategy_memory: bool = Field(
        default=True,
        title="Per-domain memory",
        json_schema_extra=_ui(
            group="memory",
            order=10,
            widget="toggle",
            help="Remember the cheapest working strategy per domain and seed the next visit with it.",
        ),
    )

    # --- Telemetry -------------------------------------------------------
    metrics: bool = Field(
        default=True,
        title="Field telemetry",
        json_schema_extra=_ui(
            group="telemetry",
            order=10,
            widget="toggle",
            help="Record one quality/usage event per scrape and search to a local log.",
        ),
    )
    metrics_full_url: bool = Field(
        default=False,
        title="Log full URLs",
        json_schema_extra=_ui(
            group="telemetry",
            order=20,
            widget="toggle",
            visible_when={"metrics": True},
            help="Log full URLs and search queries instead of just the registrable domain. Off by default for privacy.",
        ),
    )
    # --- Cache -----------------------------------------------------------
    cache_dir: str | None = Field(
        default=None,
        title="Cache directory",
        json_schema_extra=_ui(
            group="cache",
            order=10,
            widget="path",
            help="Directory for cached scraped content. Leave blank to use the default location.",
        ),
    )


# The credential names supacrawl honours, mapped to their environment variable.
# Kept out of SupacrawlConfig so they never enter the GUI schema or the store.
_SECRET_ENV: dict[str, str] = {
    "captcha_api_key": "CAPTCHA_API_KEY",
    "brave_api_key": "BRAVE_API_KEY",
    "tavily_api_key": "TAVILY_API_KEY",
    "serper_api_key": "SERPER_API_KEY",
    "serpapi_api_key": "SERPAPI_API_KEY",
    "exa_api_key": "EXA_API_KEY",
    "searxng_username": "SEARXNG_USERNAME",
    "searxng_password": "SEARXNG_PASSWORD",
    "openai_api_key": "OPENAI_API_KEY",
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "proxy": "SUPACRAWL_PROXY",
}


class SupacrawlSecrets(BaseModel):
    """Credentials, read from the environment only. Never rendered, never stored.

    This model deliberately carries no ``x-ui`` metadata, so it is invisible to
    the GUI settings schema. Use :meth:`configured` to report which secrets are
    present without ever returning a value.
    """

    model_config = ConfigDict(extra="ignore")

    captcha_api_key: str | None = None
    brave_api_key: str | None = None
    tavily_api_key: str | None = None
    serper_api_key: str | None = None
    serpapi_api_key: str | None = None
    exa_api_key: str | None = None
    searxng_username: str | None = None
    searxng_password: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    proxy: str | None = None

    @classmethod
    def from_env(cls) -> SupacrawlSecrets:
        """Build from the resolved settings."""
        settings = get_settings()
        return cls(**{field: getattr(settings, field) for field in _SECRET_ENV})

    def configured(self) -> dict[str, bool]:
        """Report which secrets are set, by name, without exposing any value.

        Safe for a dashboard to surface; the values themselves never leave this
        process through this method.
        """
        return {field: getattr(self, field) is not None for field in _SECRET_ENV}


def _secret() -> Any:
    return Field(default=None, repr=False, exclude=True)


# Environment names that do not follow ``SUPACRAWL_<FIELD>``; credentials are in ``_SECRET_ENV``.
_ENV_NAMES: dict[str, str] = {
    **_SECRET_ENV,
    "api_key": "SUPACRAWL_API_KEY",
    "captcha_timeout": "CAPTCHA_TIMEOUT",
    "searxng_url": "SEARXNG_URL",
    "searxng_portcullis_credential": "SEARXNG_PORTCULLIS_CREDENTIAL",
    "ollama_host": "OLLAMA_HOST",
    "openai_base_url": "OPENAI_BASE_URL",
    "playwright_browsers_path": "PLAYWRIGHT_BROWSERS_PATH",
    "localappdata": "LOCALAPPDATA",
    "display": "DISPLAY",
    "wayland_display": "WAYLAND_DISPLAY",
}


class Settings(SupacrawlConfig):
    """Everything the process reads from its environment, in one object.

    The tunable knobs are inherited from ``SupacrawlConfig``. The fields below
    are environment-only: credentials (excluded from dumps and reprs), the
    untrusted-caller guards, the LLM endpoint, state directories and platform
    facts. Blank string values read as unset, except ``api_key``.
    """

    # Credentials, and URLs or header lists that may carry one
    captcha_api_key: str | None = _secret()
    brave_api_key: str | None = _secret()
    tavily_api_key: str | None = _secret()
    serper_api_key: str | None = _secret()
    serpapi_api_key: str | None = _secret()
    exa_api_key: str | None = _secret()
    searxng_username: str | None = _secret()
    searxng_password: str | None = _secret()
    openai_api_key: str | None = _secret()
    anthropic_api_key: str | None = _secret()
    proxy: str | None = _secret()
    api_key: str | None = _secret()

    # Guards
    block_private_networks: Flag = False
    block_page_scripts: Flag = False
    search_strict_providers: Flag = False
    search_public_fallback: Flag = False
    captcha_fail_fast: Annotated[bool, BeforeValidator(_not_falsy)] = True

    # Search
    searxng_url: str | None = _secret()
    searxng_portcullis_credential: str | None = None

    # LLM
    llm_provider: str | None = None
    llm_model: str | None = None
    llm_base_url: str | None = _secret()
    ollama_host: str | None = _secret()
    openai_base_url: str | None = _secret()

    # Behaviour
    search_rate_limit: float | None = Field(default=None, gt=0)
    captcha_timeout: int = 120
    browser_close_timeout: Annotated[float, BeforeValidator(_non_negative)] = 3.0
    renderer_budget: Annotated[float, BeforeValidator(_non_negative)] = 15.0
    disable_dev_shm: Annotated[bool | None, BeforeValidator(_truthy)] = None
    camoufox_libs: str | None = None
    api_max_jobs: int = 3
    api_job_ttl: int = 86_400
    headers: str | None = _secret()

    # Directories
    strategy_dir: str | None = None
    metrics_dir: str | None = None

    # Platform
    playwright_browsers_path: str | None = None
    localappdata: str | None = None
    display: str | None = None
    wayland_display: str | None = None

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: Any, info: Any) -> Any:
        return None if value == "" and info.field_name != "api_key" else value

    def explicit(self, name: str) -> Any:
        """The value of ``name`` when the environment or store set it, else ``None``."""
        return getattr(self, name) if name in self.model_fields_set else None


def _env_name(field: str) -> str:
    return _ENV_NAMES.get(field) or f"{_ENV_PREFIX}{field.upper()}"


def config_path(path: str | Path | None = None) -> Path:
    """Resolve the config file path.

    Args:
        path: Explicit path override. When ``None``, uses
            ``SUPACRAWL_CONFIG_PATH`` if set, else ``~/.supacrawl/config.toml``.

    Returns:
        The expanded, absolute config file path.
    """
    if path is not None:
        return Path(path).expanduser()
    env_override = os.environ.get(f"{_ENV_PREFIX}CONFIG_PATH")
    if env_override:
        return Path(env_override).expanduser()
    return _DEFAULT_CONFIG_PATH.expanduser()


def _read_stored(path: str | Path | None = None) -> dict[str, Any]:
    """Read the stored TOML config, or an empty dict when none exists.

    Fail-safe: a missing, unreadable, or malformed file degrades to defaults
    rather than crashing a scrape — config resolution runs on every command.
    """
    p = config_path(path)
    if not p.exists():
        return {}
    try:
        with p.open("rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        logging.getLogger(__name__).warning("Ignoring unreadable config %s: %s", p, exc)
        return {}


def _env_overrides(model: type[SupacrawlConfig] = SupacrawlConfig) -> dict[str, str]:
    """Collect the environment values set for ``model``'s fields.

    Only known fields are read, and only when the variable is present, so an
    unset variable falls through to the stored value or the model default.
    """
    overrides: dict[str, str] = {}
    for name in model.model_fields:
        value = os.environ.get(_env_name(name))
        if value is not None:
            overrides[name] = value
    return overrides


def load_config(path: str | Path | None = None) -> SupacrawlConfig:
    """Resolve the effective config: model default < stored TOML < environment.

    Args:
        path: Optional config file path override.

    Returns:
        A validated ``SupacrawlConfig`` with environment overriding the stored
        file overriding the built-in defaults. Pydantic coerces string values
        (from TOML or the environment) to each field's type.
    """
    merged = {**_read_stored(path), **_env_overrides()}
    return SupacrawlConfig.model_validate(merged)


def load_settings(path: str | Path | None = None) -> Settings:
    """Resolve every setting: default < stored TOML < environment.

    A value that fails validation is dropped with a warning and the default
    stands. Credentials are only ever read from the environment.
    """
    stored = {k: v for k, v in _read_stored(path).items() if k in SupacrawlConfig.model_fields}
    merged: dict[str, Any] = {**stored, **_env_overrides(Settings)}
    while True:
        try:
            return Settings.model_validate(merged)
        except ValidationError as exc:
            bad = {str(e["loc"][0]) for e in exc.errors(include_input=False) if e["loc"]} & merged.keys()
            if not bad:
                raise
            _LOGGER.warning("Ignoring invalid setting(s): %s", ", ".join(sorted(bad)))
            merged = {k: v for k, v in merged.items() if k not in bad}


_SNAPSHOT_ENV = tuple(sorted({_env_name(f) for f in Settings.model_fields} | {f"{_ENV_PREFIX}CONFIG_PATH"}))
_resolved: tuple[tuple[Any, ...], Settings] | None = None


def get_settings() -> Settings:
    """The process's settings, re-resolved only when the environment or the store file changes."""
    global _resolved
    path = config_path()
    try:
        mtime: int | None = path.stat().st_mtime_ns
    except OSError:
        mtime = None
    key = (path, mtime, *(os.environ.get(name) for name in _SNAPSHOT_ENV))
    if _resolved is None or _resolved[0] != key:
        _resolved = (key, load_settings(path))
    return _resolved[1]


def load_env_file(env_path: Path | None = None) -> None:
    """Load ``KEY=value`` lines from a ``.env`` (the working directory's by default) into the environment.

    A key already in the environment wins.
    """
    env_path = env_path or Path.cwd() / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def stored_config(path: str | Path | None = None) -> SupacrawlConfig:
    """Resolve config from defaults and the stored file only, ignoring the env.

    This is the layer the CLI mutates: ``config set`` persists into it without
    baking in transient environment overrides.
    """
    return SupacrawlConfig.model_validate(_read_stored(path))


def save_config(config: SupacrawlConfig, path: str | Path | None = None) -> Path:
    """Persist a config to the TOML store, writing only non-default values.

    Args:
        config: The config to persist.
        path: Optional config file path override.

    Returns:
        The path written.
    """
    p = config_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in config.model_dump(exclude_defaults=True, mode="json").items() if v is not None}
    with p.open("wb") as f:
        tomli_w.dump(data, f)
    return p


def set_config_value(key: str, value: Any, path: str | Path | None = None) -> SupacrawlConfig:
    """Set one stored config value, validating it, and persist the stored layer.

    Operates on the stored layer only (defaults + file), so the environment is
    not baked into the file.

    Args:
        key: A field name of ``SupacrawlConfig``.
        value: The new value (a string is coerced to the field's type).
        path: Optional config file path override.

    Returns:
        The resulting stored ``SupacrawlConfig``.

    Raises:
        KeyError: When ``key`` is not a known config field.
        pydantic.ValidationError: When ``value`` is invalid for the field.
    """
    if key not in SupacrawlConfig.model_fields:
        raise KeyError(key)
    stored = _read_stored(path)
    # Validate the new value in context to coerce it and reject bad input.
    probe = SupacrawlConfig.model_validate({**stored, key: value})
    stored[key] = getattr(probe, key)
    config = SupacrawlConfig.model_validate(stored)
    save_config(config, path)
    return config


def config_schema() -> dict[str, Any]:
    """Return the JSON schema a GUI renders the settings form from.

    The ``x-ui`` metadata on each field survives verbatim into the schema. Only
    ``SupacrawlConfig`` is introspected, so no secret appears here.
    """
    return SupacrawlConfig.model_json_schema()
