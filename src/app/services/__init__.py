from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.campaign import CampaignService
    from app.services.webhook_dispatcher import OutboundWebhookDispatcher

__all__ = ["CampaignService", "OutboundWebhookDispatcher"]


def __getattr__(name: str):
    if name == "CampaignService":
        from app.services.campaign import CampaignService

        return CampaignService
    if name == "OutboundWebhookDispatcher":
        from app.services.webhook_dispatcher import OutboundWebhookDispatcher

        return OutboundWebhookDispatcher
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
