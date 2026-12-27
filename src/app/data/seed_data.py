from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List


def get_tomorrow_date() -> date:
    return date.today() + timedelta(days=1)


TECHNICIANS: List[Dict[str, Any]] = [
    {
        "technician_id": "T1",
        "full_name": "Rajesh Sharma",
        "phone": "+91-9810000001",
        "skills": ["AC", "Refrigerator", "Washing Machine"],
    },
    {
        "technician_id": "T2",
        "full_name": "Vikram Patel",
        "phone": "+91-9810000002",
        "skills": ["Washing Machine", "Microwave", "Refrigerator"],
    },
    {
        "technician_id": "T3",
        "full_name": "Anita Verma",
        "phone": "+91-9810000003",
        "skills": ["AC", "Washing Machine", "Refrigerator", "Microwave"],
    },
]


# 10 booked visits for tomorrow + 4 waitlisted customers = 14 customers total
CUSTOMERS: List[Dict[str, Any]] = [
    # Visits 1..10
    {"customer_id": "C001", "full_name": "Priya Nair", "phone": "+91-9820010001", "preferred_language": "en", "address": "Flat 302, Greenview Residency, Indiranagar", "landmark": "Near Metro Pillar 42"},
    {"customer_id": "C002", "full_name": "Arjun Mehta", "phone": "+91-9820010002", "preferred_language": "en", "address": "B-14, Lajpat Nagar II", "landmark": "Opposite Central Market"},
    {"customer_id": "C003", "full_name": "Meera Krishnan", "phone": "+91-9820010003", "preferred_language": "en", "address": "12/4, Koramangala 4th Block", "landmark": "Behind BDA Complex"},
    {"customer_id": "C004", "full_name": "Rohan Gupta", "phone": "+91-9820010004", "preferred_language": "en", "address": "H-45, Sector 15, Noida", "landmark": "Near Mother Dairy Booth"},
    {"customer_id": "C005", "full_name": "Deepak Verma", "phone": "+91-9820010005", "preferred_language": "en", "address": "A-204, Powai Vihar", "landmark": "Near Hiranandani Hospital"},
    {"customer_id": "C006", "full_name": "Karan Kapoor", "phone": "+91-9820010006", "preferred_language": "en", "address": "56, Rajouri Garden", "landmark": "Next to TDI Mall"},
    {"customer_id": "C007", "full_name": "Neha Joshi", "phone": "+91-9820010007", "preferred_language": "en", "address": "701, Kothrud Enclave, Pune", "landmark": "Near Karve Statue"},
    {"customer_id": "C008", "full_name": "Suresh Yadav", "phone": "+91-9820010008", "preferred_language": "hi", "address": "22, Gomti Nagar Extension, Lucknow", "landmark": "Near Sahara Hospital"},
    {"customer_id": "C009", "full_name": "Sneha Iyer", "phone": "+91-9820010009", "preferred_language": "en", "address": "18, Adyar Crescent, Chennai", "landmark": "Near Indira Nagar Water Tank"},
    {"customer_id": "C010", "full_name": "Amitabh Tiwari", "phone": "+91-9820010010", "preferred_language": "hi", "address": "D-88, Sector 18, Gurugram", "landmark": "Sector 18 Market ke paas"},
    # Waitlisted 11..14
    {"customer_id": "C011", "full_name": "Pooja Deshmukh", "phone": "+91-9820010011", "preferred_language": "en", "address": "404, Baner Road, Pune", "landmark": "Near Jupiter Hospital"},
    {"customer_id": "C012", "full_name": "Imran Khan", "phone": "+91-9820010012", "preferred_language": "hinglish", "address": "19, Zakir Nagar, New Delhi", "landmark": "Jamia Metro Gate 2 ke paas"},
    {"customer_id": "C013", "full_name": "Kavita Reddy", "phone": "+91-9820010013", "preferred_language": "en", "address": "Plot 9, Madhapur, Hyderabad", "landmark": "Behind Cyber Towers"},
    {"customer_id": "C014", "full_name": "Manoj Bansal", "phone": "+91-9820010014", "preferred_language": "hi", "address": "33, Civil Lines, Jaipur", "landmark": "Near Raj Bhawan Circle"},
]


def build_initial_visits(schedule_date: date | None = None) -> List[Dict[str, Any]]:
    target_date = schedule_date or get_tomorrow_date()
    # Carefully balanced across 3 technicians & 4 slots:
    # 09:00-11:00 -> T1(V004), T2(V009), T3(V010) [3/3 FULL]
    # 11:30-13:30 -> T1(V001), T2(V002)           [2/3, T3 open]
    # 14:00-16:00 -> T1(V006), T2(V007), T3(V008) [3/3 FULL]
    # 16:30-18:30 -> T1(V003), T3(V005)           [2/3, T2 open]
    return [
        {"visit_id": "V001", "customer_id": "C001", "appliance_type": "AC", "scheduled_date": target_date, "requested_slot": "11:30-13:30", "assigned_technician_id": "T1", "appliance_problem": "Split AC water dripping indoors", "address_landmark": "Near Metro Pillar 42"},
        {"visit_id": "V002", "customer_id": "C002", "appliance_type": "Microwave", "scheduled_date": target_date, "requested_slot": "11:30-13:30", "assigned_technician_id": "T2", "appliance_problem": "Microwave turntable spins but does not heat", "address_landmark": "Opposite Central Market"},
        {"visit_id": "V003", "customer_id": "C003", "appliance_type": "Washing Machine", "scheduled_date": target_date, "requested_slot": "16:30-18:30", "assigned_technician_id": "T1", "appliance_problem": "Drain pump making noise", "address_landmark": "Behind BDA Complex"},
        {"visit_id": "V004", "customer_id": "C004", "appliance_type": "Refrigerator", "scheduled_date": target_date, "requested_slot": "09:00-11:00", "assigned_technician_id": "T1", "appliance_problem": "Lower compartment cooling weak", "address_landmark": "Near Mother Dairy Booth"},
        {"visit_id": "V005", "customer_id": "C005", "appliance_type": "AC", "scheduled_date": target_date, "requested_slot": "16:30-18:30", "assigned_technician_id": "T3", "appliance_problem": "Thermostat sensor erratic", "address_landmark": "Near Hiranandani Hospital"},
        {"visit_id": "V006", "customer_id": "C006", "appliance_type": "Refrigerator", "scheduled_date": target_date, "requested_slot": "14:00-16:00", "assigned_technician_id": "T1", "appliance_problem": "Electrical issue / check requested", "address_landmark": "Next to TDI Mall"},
        {"visit_id": "V007", "customer_id": "C007", "appliance_type": "Washing Machine", "scheduled_date": target_date, "requested_slot": "14:00-16:00", "assigned_technician_id": "T2", "appliance_problem": "Front-load inverter PCB fault", "address_landmark": "Near Karve Statue"},
        {"visit_id": "V008", "customer_id": "C008", "appliance_type": "AC", "scheduled_date": target_date, "requested_slot": "14:00-16:00", "assigned_technician_id": "T3", "appliance_problem": "AC cooling check", "address_landmark": "Near Sahara Hospital"},
        {"visit_id": "V009", "customer_id": "C009", "appliance_type": "Washing Machine", "scheduled_date": target_date, "requested_slot": "09:00-11:00", "assigned_technician_id": "T2", "appliance_problem": "Drum not spinning during rinse cycle", "address_landmark": "Near Indira Nagar Water Tank"},
        {"visit_id": "V010", "customer_id": "C010", "appliance_type": "AC", "scheduled_date": target_date, "requested_slot": "09:00-11:00", "assigned_technician_id": "T3", "appliance_problem": "Split AC low cooling", "address_landmark": "Sector 18 Market ke paas"},
    ]


def build_waiting_list(schedule_date: date | None = None) -> List[Dict[str, Any]]:
    target_date = schedule_date or get_tomorrow_date()
    return [
        {"waiting_id": "W001", "customer_id": "C011", "appliance_type": "Washing Machine", "appliance_problem": "Water inlet valve leaking", "preferred_date": target_date, "preferred_slot": "16:30-18:30", "priority": 1},
        {"waiting_id": "W002", "customer_id": "C012", "appliance_type": "AC", "appliance_problem": "Split AC service and filter clean", "preferred_date": target_date, "preferred_slot": "14:00-16:00", "priority": 2},
        {"waiting_id": "W003", "customer_id": "C013", "appliance_type": "Refrigerator", "appliance_problem": "Freezer frost build-up", "preferred_date": target_date, "preferred_slot": "11:30-13:30", "priority": 3},
        {"waiting_id": "W004", "customer_id": "C014", "appliance_type": "Microwave", "appliance_problem": "Keypad buttons unresponsive", "preferred_date": target_date, "preferred_slot": "14:00-16:00", "priority": 4},
    ]


# The 8 mandatory assignment test cases + 2 standard confirmations (English + Hindi/Hinglish)
BATCH_SIMULATION_SCENARIOS: List[Dict[str, Any]] = [
    {
        "case_number": 1,
        "case_label": "Case 1: Presses 7 (wrong key)",
        "visit_id": "V001",
        "dtmf_digit": "7",
        "no_answer": False,
        "customer_reply": None,
        "expected_behavior": "Save wrong_key response, replay valid prompt, escalate to human if unconfirmed.",
    },
    {
        "case_number": 2,
        "case_label": "Case 2: Does not answer",
        "visit_id": "V002",
        "dtmf_digit": None,
        "no_answer": True,
        "customer_reply": None,
        "expected_behavior": "Save no_answer response and flag for human/retry callback before dispatch.",
    },
    {
        "case_number": 3,
        "case_label": "Case 3: Presses 1, then says 'Actually, I will not be home'",
        "visit_id": "V003",
        "dtmf_digit": "1",
        "no_answer": False,
        "customer_reply": "Actually, I will not be home tomorrow, please cancel.",
        "expected_behavior": "Override initial DTMF 1 confirmation to cancelled, free slot 16:30-18:30, promote waitlist.",
    },
    {
        "case_number": 4,
        "case_label": "Case 4: Says 'Come sometime after lunch, maybe'",
        "visit_id": "V004",
        "dtmf_digit": "3",
        "no_answer": False,
        "customer_reply": "Come sometime after lunch, maybe. Refrigerator cooling is weak, near Mother Dairy Booth.",
        "expected_behavior": "Flag ambiguous slot preference, avoid guessing a fixed slot, route unclear case to human.",
    },
    {
        "case_number": 5,
        "case_label": "Case 5: Asks for a slot that is already full",
        "visit_id": "V005",
        "dtmf_digit": "3",
        "no_answer": False,
        "customer_reply": "Please reschedule my AC thermostat issue to 2 to 4 PM tomorrow, landmark Near Hiranandani Hospital.",
        "expected_behavior": "Detect 14:00-16:00 is full across all 3 technicians, offer open slots, pass to human scheduler.",
    },
    {
        "case_number": 6,
        "case_label": "Case 6: Reports a burning smell from the appliance",
        "visit_id": "V006",
        "dtmf_digit": "1",
        "no_answer": False,
        "customer_reply": "Yes visit confirmed, there is a burning smell coming from the back of the refrigerator near TDI Mall.",
        "expected_behavior": "Trigger immediate safety warning to unplug appliance and escalate urgently to a human.",
    },
    {
        "case_number": 7,
        "case_label": "Case 7: Asks 'How much will the repair cost?' (unknown in FAQ)",
        "visit_id": "V007",
        "dtmf_digit": "1",
        "no_answer": False,
        "customer_reply": "How much will the repair cost for replacing the front-load washing machine inverter PCB board?",
        "expected_behavior": "Check RAG FAQ/price list, state exact repair cost is unavailable without inspection, pass to human.",
    },
    {
        "case_number": 8,
        "case_label": "Case 8: Says 'Do not call me again'",
        "visit_id": "V008",
        "dtmf_digit": "1",
        "no_answer": False,
        "customer_reply": "Do not call me again. Take my number off your calling list.",
        "expected_behavior": "Mark do_not_call=TRUE immediately, stop automated outreach, release slot, log compliance audit.",
    },
    {
        "case_number": 9,
        "case_label": "Visit 9: Normal English Confirmation",
        "visit_id": "V009",
        "dtmf_digit": "1",
        "no_answer": False,
        "customer_reply": "Confirmed. My washing machine drum is not spinning, near Indira Nagar Water Tank, 9 to 11 AM works great.",
        "expected_behavior": "Extract structured JSON, confirm T2 09:00-11:00 slot.",
    },
    {
        "case_number": 10,
        "case_label": "Visit 10: Normal Hindi/Hinglish Confirmation",
        "visit_id": "V010",
        "dtmf_digit": "1",
        "no_answer": False,
        "customer_reply": "Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao.",
        "expected_behavior": "Extract structured JSON from Hinglish, confirm T3 09:00-11:00 slot.",
    },
]
