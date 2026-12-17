"""Inbound delivery interfaces."""

from refsvc.interfaces.api import build_router
from refsvc.interfaces.web import build_web_router

__all__ = ["build_router", "build_web_router"]
