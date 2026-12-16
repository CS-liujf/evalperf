# Copyright (c) Alibaba, Inc. and its affiliates.
"""EvalScope Flask Service."""

from typing import Any

__all__ = ['create_app', 'run_service']


def __getattr__(name: str) -> Any:
    if name in ('create_app', 'run_service'):
        from . import app

        return getattr(app, name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
