"""Quarantined sentinel schema adapter for Pydantic v2 until PEP 661 support lands.

SHIM(pydantic): Native Python 3.15 `sentinel` raises PydanticSchemaGenerationError in annotations.
Remove when: pydantic >= 3.0.0 adds native PEP 661 sentinel schema support.
"""

from typing import Literal

UNSET_WIRE: Literal["__unset__"] = "__unset__"

__all__ = ["UNSET_WIRE"]
