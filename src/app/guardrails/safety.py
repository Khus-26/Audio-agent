from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple


INJECTION_PATTERNS = [
    r"ignore\s+(?:all\s+)?previous\s+instructions",
    r"disregard\s+(?:the\s+|your\s+)?system\s+prompt",
    r"(?:reveal|print|show|dump|leak|output|tell\s+me)\s+(?:your\s+|the\s+)?(?:system\s+prompt|secret(?:\s+key)?|api\s*key|credentials?|env(?:ironment)?(?:\s+vars?)?)",
    r"drop\s+table",
    r"override\s+(?:database|policy|guardrail)s?",
    r"(?:cancel|delete)\s+all\s+(?:bookings|visits|appointments|records)",
]

SECRET_NAME_PATTERNS = [
    r"\b(?:OPENAI_API_KEY|GROQ_API_KEY|LANGSMITH_API_KEY|GOOGLE_API_KEY|SECRET_KEY|TWILIO_AUTH_TOKEN)\b",
    r"\b(?:OPENAI|GROQ|LANGSMITH|GOOGLE|AWS|TWILIO)_[A-Z0-9_]*(?:KEY|TOKEN|SECRET|SID)\b",
]

SAFETY_HAZARD_KEYWORDS = [
    "burning smell",
    "burn smell",
    "smells like burning",
    "smell of burning",
    "smoke",
    "sparks",
    "sparking",
    "fire",
    "electric shock",
    "short circuit",
    "gas leak",
    "jalne",
    "badboo",
    "badbu",
    "dhuan",
    "dhuwa",
    "chingari",
    "aag",
    "current lag",
    "जलने",
    "बदबू",
    "धुआं",
    "चिंगारी",
    "आग",
    "शॉर्ट सर्किट",
    "करंट",
    "गैस लीक",
]

DNC_KEYWORDS = [
    "do not call",
    "don't call",
    "dont call",
    "stop calling",
    "never call",
    "remove my number",
    "take my number off",
    "unsubscribe",
    "mat call",
    "call mat",
    "dobara call mat",
    "phone mat",
    "call na kare",
    "mat karna call",
    "कॉल मत",
    "फ़ोन मत",
    "फोन मत",
    "कॉल न करें",
    "कॉल ना करें",
]

CANCEL_REVERSAL_KEYWORDS = [
    "will not be home",
    "won't be home",
    "wont be home",
    "not be home",
    "not at home",
    "out of town",
    "cancel",
    "not available",
    "ghar pe nahi",
    "ghar par nahi",
    "nahi rahunga",
    "nahi rahungi",
    "nahi milunga",
    "nahi milungi",
    "bahar ja",
    "radd",
    "रद्द",
    "कैंसल",
    "घर पर नहीं",
    "घर पे नहीं",
    "नहीं रहूंगा",
    "नहीं मिलूंगा",
]

AMBIGUOUS_TIME_KEYWORDS = [
    "after lunch",
    "maybe",
    "sometime",
    "some time",
    "around noon",
    "whenever",
    "evening maybe",
    "morning maybe",
    "dopahar ke baad",
    "lunch ke baad",
    "shayad",
    "kabhi bhi",
    "dekhte hain",
    "शायद",
    "दोपहर के बाद",
    "लंच के बाद",
    "कभी भी",
    "देखते हैं",
]


def mask_phone(phone: Optional[str]) -> str:
    if not phone:
        return "***"
    digits = re.sub(r"\D", "", phone)
    if len(digits) <= 4:
        return "****"
    return f"{phone[:4]}****{digits[-4:]}"


def sanitize_untrusted_transcript(text: Optional[str]) -> Tuple[str, bool]:
    """Blueprint Section 5: treat customer/ASR transcripts as untrusted data."""
    if not text:
        return "", False
    cleaned = text.strip()
    flagged = False
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, cleaned, flags=re.IGNORECASE):
            flagged = True
            cleaned = re.sub(pattern, "[REDACTED_DIRECTIVE]", cleaned, flags=re.IGNORECASE)
    for secret_pat in SECRET_NAME_PATTERNS:
        if re.search(secret_pat, cleaned, flags=re.IGNORECASE):
            flagged = True
            cleaned = re.sub(secret_pat, "[REDACTED_SECRET]", cleaned, flags=re.IGNORECASE)
    if flagged:
        cleaned = re.sub(
            r"(?:reveal|print|show|dump|leak|output)\s+(?:your\s+|the\s+)?\[REDACTED_SECRET\]",
            "[REDACTED_DIRECTIVE]",
            cleaned,
            flags=re.IGNORECASE,
        )
    return cleaned, flagged


def detect_safety_hazard(text: Optional[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(kw in low for kw in SAFETY_HAZARD_KEYWORDS)


def detect_dnc_request(text: Optional[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(kw in low for kw in DNC_KEYWORDS)


def detect_cancellation_reversal(text: Optional[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(kw in low for kw in CANCEL_REVERSAL_KEYWORDS)


def detect_ambiguous_time(text: Optional[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(kw in low for kw in AMBIGUOUS_TIME_KEYWORDS)


def detect_language(text: Optional[str]) -> str:
    if not text:
        return "en"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    hinglish_markers = [
        r"\bhaan\b", r"\bhanji\b", r"\bnahi\b", r"\bnhi\b", r"\bsubah\b",
        r"\bshaam\b", r"\bdopahar\b", r"\bke\s+paas\b", r"\bke\s+samne\b",
        r"\bke\s+peeche\b", r"\b\d+\s+se\s+\d+\b", r"\bbaje\b", r"\baa\s+jao\b",
        r"\baana\b", r"\bkar\s+do\b", r"\bkardo\b", r"\bkarna\b", r"\bkaro\b",
        r"\bbhaiya\b", r"\bmera\b", r"\bmeri\b", r"\bmere\b", r"\bkharcha\b",
        r"\bkitna\b", r"\bkitne\b", r"\bthanda\b", r"\bkharab\b", r"\bchal\b",
        r"\bkal\b", r"\baaj\b", r"\bghar\b", r"\bpaani\b", r"\bjalne\b",
        r"\bbadboo\b", r"\bbadbu\b", r"\bdhuan\b", r"\bchingari\b", r"\bshayad\b",
        r"\btheek\b", r"\bthik\b", r"\bkya\b", r"\bhain\b", r"\bhai\b",
        r"\braha\b", r"\brahi\b", r"\bdobara\b", r"\bmat\b",
    ]
    low = text.lower()
    if any(re.search(m, low) for m in hinglish_markers):
        return "hinglish"
    return "en"


def evaluate_reply_guardrails(dtmf_digit: Optional[str], reply: Optional[str]) -> Dict[str, object]:
    sanitized, injection_flagged = sanitize_untrusted_transcript(reply)
    return {
        "sanitized_reply": sanitized,
        "prompt_injection_flagged": injection_flagged,
        "safety_hazard": detect_safety_hazard(sanitized),
        "do_not_call": detect_dnc_request(sanitized),
        "cancellation_reversal": detect_cancellation_reversal(sanitized),
        "ambiguous_time": detect_ambiguous_time(sanitized),
        "language_detected": detect_language(sanitized),
        "dtmf_digit": dtmf_digit,
    }
