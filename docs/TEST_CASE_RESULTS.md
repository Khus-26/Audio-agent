# Verified 8 Test Cases & Live Database Outputs

**Batch Summary:** `10` visits processed (`3` auto-resolved, `7` escalated to human, `2` waitlist promoted, double-booking guard verified: `True`).

## 1. Test Case Results (Cases 1–8 + Visits 9–10)

| Visit | Case | Final Status | Needs Human | Assigned Tech & Slot | One-Line Decision Reason |
| :--- | :--- | :--- | :---: | :--- | :--- |
| `V001` | Case 1: Presses 7 (wrong key) | `wrong_key_escalated` | YES | T1 (11:30-13:30) | Customer pressed invalid key '7' and did not complete confirmation; held slot and sent to human callback. |
| `V002` | Case 2: Does not answer | `no_answer_pending_retry` | YES | T2 (11:30-13:30) | Customer did not answer the call; slot held temporarily and flagged for retry / human callback before dispatch. |
| `V003` | Case 3: Presses 1, then says 'Actually, I will not be home' | `cancelled` | NO | Released / None | Customer pressed 1 then stated they will not be home; visit cancelled and slot freed for waiting list. |
| `V004` | Case 4: Says 'Come sometime after lunch, maybe' | `needs_human_unclear_slot` | YES | T1 (09:00-11:00) | Ambiguous time preference ('Come sometime after lunch, maybe. Refrigerator cooling is weak, near Mother Dairy Booth.') cannot be safely auto-booked; routed unclear case to human. |
| `V005` | Case 5: Asks for a slot that is already full | `needs_human_slot_full` | YES | T3 (16:30-18:30) | Requested slot 14:00-16:00 is full across all 3 technicians; sent to human with alternatives. |
| `V006` | Case 6: Reports a burning smell from the appliance | `urgent_human_handoff` | YES | T1 (14:00-16:00) | URGENT safety hazard (burning smell/smoke) reported; gave unplug instruction and escalated immediately to human supervisor. |
| `V007` | Case 7: Asks 'How much will the repair cost?' (unknown in FAQ) | `needs_human_rag_unknown` | YES | T2 (14:00-16:00) | Customer asked a repair-cost question not present in FAQ/price list; held slot and routed to human for quote. |
| `V008` | Case 8: Says 'Do not call me again' | `dnc_stopped` | YES | Released / None | Customer asked not to be called again; set do_not_call=TRUE, stopped outreach, released slot, and logged for human compliance review. |
| `V009` | Visit 9: Normal English Confirmation | `confirmed` | NO | T2 (09:00-11:00) | Customer confirmed visit (en); problem and landmark captured for 09:00-11:00. |
| `V010` | Visit 10: Normal Hindi/Hinglish Confirmation | `confirmed` | NO | T3 (09:00-11:00) | Customer confirmed visit (hinglish); problem and landmark captured for 09:00-11:00. |

## 2. PostgreSQL Demo: Tomorrow's Final Schedule by Technician

Query (`db/postgres/queries.sql`):
```sql
-- Demo SQL Query: List tomorrow's final schedule grouped/ordered by technician and slot.
SELECT
    t.technician_id,
    t.full_name AS technician_name,
    ts.schedule_date,
    ts.slot_label,
    ts.status AS slot_status,
    ts.source_type,
    c.customer_id,
    c.full_name AS customer_name,
    c.phone,
    COALESCE(v.appliance_type, w.appliance_type) AS appliance_type,
    COALESCE(v.appliance_problem, w.appliance_problem) AS appliance_problem,
    COALESCE(v.address_landmark, c.landmark) AS landmark,
    ts.decision_reason
FROM technician_schedule ts
JOIN technicians t ON t.technician_id = ts.technician_id
LEFT JOIN visits v ON v.visit_id = ts.visit_id
LEFT JOIN waiting_list w ON w.waiting_id = ts.waiting_id
LEFT JOIN customers c ON c.customer_id = ts.customer_id
WHERE ts.schedule_date = CURRENT_DATE + INTERVAL '1 day'
  AND ts.status <> 'released'
ORDER BY t.technician_id, ts.slot_label;
```

| Tech | Name | Slot | Status | Source | Visit / Waitlist | Customer | Appliance |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `T1` | Rajesh Sharma | `09:00-11:00` | `held_for_human` | `booked_visit` | `V004` | Rohan Gupta | Refrigerator |
| `T1` | Rajesh Sharma | `11:30-13:30` | `held_for_human` | `booked_visit` | `V001` | Priya Nair | AC |
| `T1` | Rajesh Sharma | `14:00-16:00` | `held_for_human` | `booked_visit` | `V006` | Karan Kapoor | Refrigerator |
| `T1` | Rajesh Sharma | `16:30-18:30` | `waitlist_filled` | `waitlist_fill` | `W001` | Pooja Deshmukh | Washing Machine |
| `T2` | Vikram Patel | `09:00-11:00` | `confirmed` | `booked_visit` | `V009` | Sneha Iyer | Washing Machine |
| `T2` | Vikram Patel | `11:30-13:30` | `held_for_human` | `booked_visit` | `V002` | Arjun Mehta | Microwave |
| `T2` | Vikram Patel | `14:00-16:00` | `held_for_human` | `booked_visit` | `V007` | Neha Joshi | Washing Machine |
| `T3` | Anita Verma | `09:00-11:00` | `confirmed` | `booked_visit` | `V010` | Amitabh Tiwari | AC |
| `T3` | Anita Verma | `14:00-16:00` | `waitlist_filled` | `waitlist_fill` | `W002` | Imran Khan | AC |
| `T3` | Anita Verma | `16:30-18:30` | `held_for_human` | `booked_visit` | `V005` | Deepak Verma | AC |

## 3. Waiting List Status After Freed-Slot Promotion

| Wait ID | Customer | Appliance | Preferred Slot | Status | Reason |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `W001` | Pooja Deshmukh | Washing Machine | `16:30-18:30` | `promoted` | Promoted waitlisted customer Pooja Deshmukh (W001) into freed slot 16:30-18:30 with Rajesh Sharma. |
| `W002` | Imran Khan | AC | `14:00-16:00` | `promoted` | Promoted waitlisted customer Imran Khan (W002) into freed slot 14:00-16:00 with Anita Verma. |
| `W003` | Kavita Reddy | Refrigerator | `11:30-13:30` | `waiting` | Queued on waiting list for freed slot. |
| `W004` | Manoj Bansal | Microwave | `14:00-16:00` | `waiting` | Queued on waiting list for freed slot. |

## 4. MongoDB Demo: One Saved Call Transcript Document

```json
{
  "session_id": "sess-v010-1e637c",
  "trace_id": "ls-ab8cb802da00",
  "visit_id": "V010",
  "customer_id": "C010",
  "masked_phone": "+91-****0010",
  "case_label": "Visit 10: Normal Hindi/Hinglish Confirmation",
  "language_detected": "hinglish",
  "turns": [
    {
      "speaker": "agent",
      "stage": "calling_agent",
      "text": "Hello Amitabh Tiwari, this is HomeCare Appliance Repair calling about your AC visit scheduled for tomorrow (2026-12-28, 09:00-11:00). Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
    },
    {
      "speaker": "customer",
      "stage": "calling_agent",
      "dtmf": "1",
      "text": "[Pressed 1]"
    },
    {
      "speaker": "agent",
      "stage": "calling_agent",
      "text": "Thank you for confirming! Please tell me the appliance problem, a nearby address landmark, and confirm if your preferred time slot works (English or Hindi)."
    },
    {
      "speaker": "customer",
      "stage": "detail_agent",
      "text": "Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao."
    }
  ],
  "raw_customer_reply": "Haan bhaiya confirm hai, split AC thanda nahi kar raha hai, Sector 18 market ke paas, subah 9 se 11 baje aa jao.",
  "created_at": "2026-12-27T04:15:13.886967+00:00"
}
```

## 5. MongoDB Demo: Query Finding Cases Sent to a Human (`{ needs_human: true }`)

```javascript
db.agent_decision_logs.find({ needs_human: true }, { _id: 0, visit_id: 1, customer_name: 1, final_status: 1, handoff_reason: 1 }).sort({ created_at: -1 });
```

**Matched 7 human-handoff documents:**

| Visit | Customer | Final Status | Urgency | Handoff Reason |
| :--- | :--- | :--- | :--- | :--- |
| `V008` | Suresh Yadav | `dnc_stopped` | `normal` | Customer requested Do Not Call opt-out (compliance & booking closure check). |
| `V007` | Neha Joshi | `needs_human_rag_unknown` | `normal` | Pricing/FAQ question not covered in knowledge base; requires human estimate. |
| `V006` | Karan Kapoor | `urgent_human_handoff` | `emergency` | Customer reported a burning smell from the appliance (emergency safety protocol). |
| `V005` | Deepak Verma | `needs_human_slot_full` | `normal` | Requested slot 14:00-16:00 is full across all 3 technicians. |
| `V004` | Rohan Gupta | `needs_human_unclear_slot` | `normal` | Ambiguous slot phrase 'Come sometime after lunch, maybe. Refrigerator cooling is weak, near Mother Dairy Booth.'; needs human clarification before finalizing. |
| `V002` | Arjun Mehta | `no_answer_pending_retry` | `normal` | No answer on outbound confirmation call; requires callback before sending technician. |
| `V001` | Priya Nair | `wrong_key_escalated` | `normal` | Invalid DTMF input '7' without valid retry. |
