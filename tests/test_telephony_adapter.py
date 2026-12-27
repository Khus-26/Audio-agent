from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path
import pytest

SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from app.adapters.telephony import (
    ExotelAdapter,
    TelephonyAdapter,
    TelephonyWebhookEvent,
    TwilioAdapter,
)


def test_twilio_parse_voice_webhook_extracts_all_fields():
    adapter = TwilioAdapter()
    assert isinstance(adapter, TelephonyAdapter)

    event = adapter.parse_voice_webhook(
        {
            "CallSid": "CA1234567890abcdef",
            "visit_id": "V009",
            "From": "+919876543210",
            "Digits": "1",
            "SpeechResult": "AC cooling low near Metro Pillar 42",
            "CallStatus": "in-progress",
        }
    )

    assert isinstance(event, TelephonyWebhookEvent)
    assert event.call_sid == "CA1234567890abcdef"
    assert event.visit_id == "V009"
    assert event.from_number == "+919876543210"
    assert event.digits == "1"
    assert event.speech_result == "AC cooling low near Metro Pillar 42"
    assert event.call_status == "in-progress"


def test_twilio_parse_voice_webhook_handles_optional_fields():
    adapter = TwilioAdapter()
    event = adapter.parse_voice_webhook({"CallSid": "CA999", "visit_id": "V001"})

    assert event.call_sid == "CA999"
    assert event.visit_id == "V001"
    assert event.from_number is None
    assert event.digits is None
    assert event.speech_result is None
    assert event.call_status is None


def test_twilio_render_gather_twiml_valid_xml_and_escaped():
    adapter = TwilioAdapter()
    prompt = 'Press 1 to confirm tomorrow\'s visit & AC <check>, "or 2 to cancel".'
    action_url = "/webhooks/telephony/dtmf?visit_id=V009&turn=1"

    xml_str = adapter.render_gather_twiml(
        prompt=prompt,
        action_url=action_url,
        num_digits=1,
        speech_timeout="auto",
    )

    assert "<Response>" in xml_str
    assert "<Gather" in xml_str
    assert "<Say" in xml_str
    assert "&amp;" in xml_str
    assert "&lt;check&gt;" in xml_str

    root = ET.fromstring(xml_str)
    assert root.tag == "Response"
    gather = root.find("Gather")
    assert gather is not None
    assert gather.attrib["action"] == action_url
    assert gather.attrib["numDigits"] == "1"
    assert gather.attrib["speechTimeout"] == "auto"
    assert "dtmf" in gather.attrib["input"]
    assert "speech" in gather.attrib["input"]

    say = gather.find("Say")
    assert say is not None
    assert say.text == prompt


def test_twilio_render_final_twiml_with_and_without_hangup():
    adapter = TwilioAdapter()
    msg = "Thank you & goodbye <verified>."

    xml_hangup = adapter.render_final_twiml(msg, hangup=True)
    root = ET.fromstring(xml_hangup)
    assert root.tag == "Response"
    say = root.find("Say")
    assert say is not None
    assert say.text == msg
    assert root.find("Hangup") is not None
    assert "<Hangup/>" in xml_hangup or "<Hangup />" in xml_hangup

    xml_no_hangup = adapter.render_final_twiml(msg, hangup=False)
    root_no_hangup = ET.fromstring(xml_no_hangup)
    assert root_no_hangup.find("Say") is not None
    assert root_no_hangup.find("Hangup") is None


def test_exotel_adapter_subclasses_abc_and_documents_passthru_schema():
    adapter = ExotelAdapter()
    assert isinstance(adapter, TelephonyAdapter)
    assert "Passthru" in (ExotelAdapter.parse_voice_webhook.__doc__ or "")

    with pytest.raises(NotImplementedError) as exc_parse:
        adapter.parse_voice_webhook({"CallSid": "EX123", "From": "+919876543210"})
    msg_parse = str(exc_parse.value)
    assert "Exotel" in msg_parse
    assert "Passthru" in msg_parse or "Applet" in msg_parse
    assert "CallSid" in msg_parse

    with pytest.raises(NotImplementedError):
        adapter.render_gather_twiml("Hello", "/webhooks/exotel/dtmf")

    with pytest.raises(NotImplementedError):
        adapter.render_final_twiml("Goodbye", hangup=True)
