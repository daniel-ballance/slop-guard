"""Application configuration via pydantic-settings (sole owner of os.environ)."""

from refsvc.config.settings import Settings

__all__ = ["Settings"]
