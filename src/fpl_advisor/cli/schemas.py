"""CLI output schemas for JSON format."""
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass
class GwContext:
    review_gw: Optional[int]
    decision_gw: Optional[int]
    live_gw: Optional[int]
    reason: str
    status: str
    deadline_utc: Optional[str]
    season: str


@dataclass
class BaseOutput:
    schema_version: str
    command: str
    gw_context: GwContext
    data_as_of: Dict[str, Optional[str]]
    model_version: str
    reasons: List[str]
    warnings: List[str]
    result: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def create_base_output(
    command: str,
    gw_context: GwContext,
    data_as_of: Dict[str, Optional[str]],
    model_version: str,
    result: Dict[str, Any],
    reasons: Optional[List[str]] = None,
    warnings: Optional[List[str]] = None,
) -> BaseOutput:
    """Create base output structure."""
    return BaseOutput(
        schema_version="1.0",
        command=command,
        gw_context=gw_context,
        data_as_of=data_as_of,
        model_version=model_version,
        reasons=reasons or [],
        warnings=warnings or [],
        result=result,
    )