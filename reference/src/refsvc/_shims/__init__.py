"""Quarantined compatibility shims for upstream gaps.

Every module here isolates a single upstream limitation and declares a `SHIM(<pkg>):`
tag plus a verifiable `Remove when:` condition in its docstring.
"""

from refsvc._shims.pydantic_sentinel import UNSET_WIRE

__all__ = ["UNSET_WIRE"]
