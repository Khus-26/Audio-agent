"""Telephony transport adapters for passive voice webhooks."""

from app.adapters.telephony import (
    ExotelAdapter,
    TelephonyAdapter,
    TelephonyWebhookEvent,
    TwilioAdapter,
)

__all__ = [
    "TelephonyAdapter",
    "TelephonyWebhookEvent",
    "TwilioAdapter",
    "ExotelAdapter",
]
