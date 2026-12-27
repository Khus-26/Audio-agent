from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Mapping, Optional
from xml.sax.saxutils import escape

from pydantic import BaseModel, Field


def _clean_optional_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _escape_xml_attr(value: str) -> str:
    return escape(value, {'"': "&quot;", "'": "&apos;"})


class TelephonyWebhookEvent(BaseModel):
    """Normalized inbound telephony webhook payload across providers."""

    call_sid: Optional[str] = Field(default=None, description="Provider unique call identifier.")
    visit_id: Optional[str] = Field(default=None, description="Associated repair visit ID.")
    from_number: Optional[str] = Field(default=None, description="Caller phone number in E.164 or local format.")
    digits: Optional[str] = Field(default=None, description="DTMF keypad digits pressed by the customer.")
    speech_result: Optional[str] = Field(default=None, description="Provider ASR transcript for spoken input.")
    call_status: Optional[str] = Field(default=None, description="Provider call lifecycle status.")
    provider: str = Field(default="twilio", description="Telephony provider identifier.")


class TelephonyAdapter(ABC):
    """Abstract transport adapter separating telephony XML/webhooks from LangGraph orchestration."""

    @abstractmethod
    def parse_voice_webhook(self, form_data: Mapping[str, Any]) -> TelephonyWebhookEvent:
        """Parse provider-specific webhook form/query parameters into a TelephonyWebhookEvent."""

    @abstractmethod
    def render_gather_twiml(
        self,
        prompt: str,
        action_url: str,
        num_digits: int = 1,
        speech_timeout: str = "auto",
    ) -> str:
        """Render provider markup that plays a prompt and collects DTMF/speech input."""

    @abstractmethod
    def render_final_twiml(self, message: str, hangup: bool = True) -> str:
        """Render provider markup for a terminal message with optional hangup."""


class TwilioAdapter(TelephonyAdapter):
    """Passive Twilio TwiML webhook adapter for voice confirmation and gather loops."""

    def parse_voice_webhook(self, form_data: Mapping[str, Any]) -> TelephonyWebhookEvent:
        return TelephonyWebhookEvent(
            call_sid=_clean_optional_str(form_data.get("CallSid") or form_data.get("call_sid")),
            visit_id=_clean_optional_str(form_data.get("visit_id") or form_data.get("VisitId")),
            from_number=_clean_optional_str(form_data.get("From") or form_data.get("from_number")),
            digits=_clean_optional_str(form_data.get("Digits") or form_data.get("digits")),
            speech_result=_clean_optional_str(
                form_data.get("SpeechResult") or form_data.get("speech_result")
            ),
            call_status=_clean_optional_str(
                form_data.get("CallStatus") or form_data.get("call_status")
            ),
            provider="twilio",
        )

    def render_gather_twiml(
        self,
        prompt: str,
        action_url: str,
        num_digits: int = 1,
        speech_timeout: str = "auto",
    ) -> str:
        escaped_prompt = escape(prompt)
        escaped_action = _escape_xml_attr(action_url)
        escaped_timeout = _escape_xml_attr(str(speech_timeout))
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response>\n"
            f'  <Gather input="dtmf speech" action="{escaped_action}" method="POST" '
            f'numDigits="{int(num_digits)}" speechTimeout="{escaped_timeout}">\n'
            f"    <Say>{escaped_prompt}</Say>\n"
            "  </Gather>\n"
            "</Response>"
        )

    def render_final_twiml(self, message: str, hangup: bool = True) -> str:
        escaped_message = escape(message)
        hangup_tag = "\n  <Hangup/>" if hangup else ""
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            "<Response>\n"
            f"  <Say>{escaped_message}</Say>{hangup_tag}\n"
            "</Response>"
        )


class ExotelAdapter(TelephonyAdapter):
    """Interface stub for Exotel Passthru / Gather Applet webhook integration.

    Exotel Passthru/Applet webhook mapping (expected GET/POST form fields):
      - `CallSid` -> `call_sid` (unique Exotel call SID)
      - `CustomField` (or `visit_id`) -> `visit_id` (repair visit correlation ID)
      - `From` -> `from_number` (caller number)
      - `digits` (or `Digits` from IVR Gather Applet) -> `digits` (pressed DTMF, often quoted)
      - `SpeechResult` / external ASR stream -> `speech_result` (Exotel requires external STT or Voicebot Applet)
      - `Status` / `CallStatus` -> `call_status` (e.g., `in-progress`, `completed`, `no-answer`)
    """

    def parse_voice_webhook(self, form_data: Mapping[str, Any]) -> TelephonyWebhookEvent:
        """Documented schema for Exotel Passthru/Applet webhook mapping.

        Expected Exotel Passthru/Applet payload keys:
          - `CallSid`: string (mapped to `call_sid`)
          - `CustomField` or `visit_id`: string (mapped to `visit_id`)
          - `From`: string (mapped to `from_number`)
          - `digits`: string (mapped to `digits`, stripping Exotel surrounding quotes if present)
          - `SpeechResult`: optional string from Voicebot/STT bridge (mapped to `speech_result`)
          - `Status` or `CallStatus`: string (mapped to `call_status`)
        """
        raise NotImplementedError(
            "ExotelAdapter.parse_voice_webhook is an interface stub. "
            "Map Exotel Passthru/Applet webhook fields "
            "(CallSid -> call_sid, CustomField/visit_id -> visit_id, From -> from_number, "
            "digits -> digits, SpeechResult -> speech_result, Status/CallStatus -> call_status) "
            "when enabling Exotel Applet/Voicebot transport."
        )

    def render_gather_twiml(
        self,
        prompt: str,
        action_url: str,
        num_digits: int = 1,
        speech_timeout: str = "auto",
    ) -> str:
        raise NotImplementedError(
            "ExotelAdapter.render_gather_twiml is an interface stub. "
            "Exotel Gather/Passthru Applets return JSON/HTTP status codes (200/302) "
            "or Voicebot WebSocket frames rather than Twilio TwiML."
        )

    def render_final_twiml(self, message: str, hangup: bool = True) -> str:
        raise NotImplementedError(
            "ExotelAdapter.render_final_twiml is an interface stub. "
            "Use Exotel Applet terminal transition or Voicebot end-of-call JSON instead of TwiML."
        )
