"""Pytest configuration and Starlette/HTTPX compatibility shim."""

import inspect
import httpx

if "app" not in inspect.signature(httpx.Client.__init__).parameters:
    _orig_client_init = httpx.Client.__init__

    def _compat_client_init(self, *args, **kwargs):
        kwargs.pop("app", None)
        return _orig_client_init(self, *args, **kwargs)

    httpx.Client.__init__ = _compat_client_init
