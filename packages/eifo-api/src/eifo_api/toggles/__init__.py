"""mifal feature toggles: the ``/__mifal/`` contract, ``is_on`` and the public feature list.

See docs/toggles.md. Handlers import ``is_on`` from here.
"""

from eifo_api.toggles.config import ToggleConfig, client_ip
from eifo_api.toggles.router import features_router, router
from eifo_api.toggles.service import features_on, is_on, mint_session

__all__ = [
    "ToggleConfig",
    "client_ip",
    "features_on",
    "features_router",
    "is_on",
    "mint_session",
    "router",
]
