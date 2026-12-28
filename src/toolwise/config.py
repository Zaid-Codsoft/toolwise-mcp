"""Configuration from ``[tool.toolwise]`` in pyproject.toml or a ``toolwise.toml`` file."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from toolwise.model import Severity

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


class ConfigError(Exception):
    """The configuration file is invalid."""


Preset = Literal["strict", "recommended", "minimal"]

# strict: fail on warnings, need a score of 85, and treat these rules as warnings
STRICT_MIN_SCORE = 85
STRICT_WARNINGS = ("TW103", "TW104", "TW402")
# minimal: rules that are errors by default, plus these
MINIMAL_EXTRA = frozenset({"TW401", "TW403"})


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    preset: Preset = "recommended"
    """Starting point the other settings refine. ``recommended`` is the default behaviour."""
    target: str | None = None
    select: list[str] = Field(default_factory=list)
    ignore: list[str] = Field(default_factory=list)
    min_score: int | None = Field(default=None, alias="min-score", ge=0, le=100)
    fail_on: Severity = Field(default=Severity.ERROR, alias="fail-on")
    severity: dict[str, Severity] = Field(default_factory=dict)
    """Per-rule severity overrides, e.g. ``severity = { TW302 = "info" }``."""
    description_length: dict[str, int] = Field(default_factory=dict, alias="description-length")
    token_budget: int | None = Field(default=None, alias="token-budget", gt=0)
    rule_options: dict[str, dict[str, Any]] = Field(default_factory=dict, alias="rule-options")
    """Options for any rule by id, e.g. ``[tool.toolwise.rule-options.EX002]``. Plugin rules read
    them from ``ctx.options``."""

    @field_validator("select", "ignore")
    @classmethod
    def _upper(cls, value: list[str]) -> list[str]:
        return [v.strip().upper() for v in value if v.strip()]

    @model_validator(mode="after")
    def _apply_preset(self) -> Config:
        """Fill in what the preset sets, unless the file sets it itself."""
        if self.preset == "strict":
            if "fail_on" not in self.model_fields_set:
                self.fail_on = Severity.WARNING
            if "min_score" not in self.model_fields_set:
                self.min_score = STRICT_MIN_SCORE
            self.severity = {
                **{rule: Severity.WARNING for rule in STRICT_WARNINGS},
                **self.severity,
            }
        return self

    def is_enabled(self, rule_id: str) -> bool:
        if self.preset == "minimal" and not self.select and not _minimal_rule(rule_id):
            return False
        selected = not self.select or any(rule_id.startswith(p) for p in self.select)
        ignored = any(rule_id.startswith(p) for p in self.ignore)
        return selected and not ignored

    def options_for(self, rule_id: str) -> dict[str, Any]:
        options: dict[str, Any] = dict(self.rule_options.get(rule_id, {}))
        if rule_id == "TW102":
            options.update(self.description_length)
        if rule_id == "TW304" and self.token_budget is not None:
            options["token-budget"] = self.token_budget
        if rule_id in self.severity:
            options["severity"] = self.severity[rule_id]
        return options


def _minimal_rule(rule_id: str) -> bool:
    """In the minimal preset: rules that are errors by default, plus TW401 and TW403."""
    from toolwise.rules import REGISTRY, all_rules

    if not REGISTRY:
        all_rules()
    rule = REGISTRY.get(rule_id)
    return rule_id in MINIMAL_EXTRA or (rule is not None and rule.severity == Severity.ERROR)


def load_config(explicit: Path | None = None, start: Path | None = None) -> Config:
    """Read the config file. Without ``explicit``, search upward from ``start``."""
    path = explicit or _find_config(start or Path.cwd())
    if path is None:
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Could not read {path}: {exc}") from exc
    if path.name == "pyproject.toml":
        data = data.get("tool", {}).get("toolwise", {})
    try:
        return Config.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Invalid toolwise config in {path}:\n{exc}") from exc


def _find_config(start: Path) -> Path | None:
    for folder in [start, *start.parents]:
        dedicated = folder / "toolwise.toml"
        if dedicated.is_file():
            return dedicated
        pyproject = folder / "pyproject.toml"
        if pyproject.is_file() and "[tool.toolwise" in pyproject.read_text(encoding="utf-8"):
            return pyproject
    return None
