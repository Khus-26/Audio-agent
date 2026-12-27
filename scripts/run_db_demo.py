#!/usr/bin/env python3
"""Run all 10 visits (8 mandatory test cases + 2 normal confirmations) and capture live Postgres & MongoDB outputs."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from app.db.mongo_repo import MongoRepository  # noqa: E402
from app.db.postgres_repo import PostgresRepository  # noqa: E402
from app.services.campaign import CampaignService  # noqa: E402


def main() -> int:
    pg = PostgresRepository()
    mongo = MongoRepository()
    svc = CampaignService(pg=pg, mongo=mongo)
    report = svc.run_full_batch(reset_first=True)

    sample_transcript = mongo.get_sample_transcript_document()
    human_handoffs = mongo.find_human_handoff_cases(limit=20)
    sql_query = (ROOT / "db" / "postgres" / "queries.sql").read_text(encoding="utf-8")

    auto_resolved = report["summary"]["total_cases"] - report["summary"]["needs_human_cases"]
    lines = [
        "# Verified 8 Test Cases & Live Database Outputs",
        "",
        f"**Batch Summary:** `10` visits processed (`{auto_resolved}` auto-resolved, `{report['summary']['needs_human_cases']}` escalated to human, `{report['summary']['waitlist_promoted']}` waitlist promoted, double-booking guard verified: `{report['double_booking_guard_verified']}`).",
        "",
        "## 1. Test Case Results (Cases 1–8 + Visits 9–10)",
        "",
        "| Visit | Case | Final Status | Needs Human | Assigned Tech & Slot | One-Line Decision Reason |",
        "| :--- | :--- | :--- | :---: | :--- | :--- |",
    ]
    for item in report["case_results"]:
        dec = item["decision_result"]
        tech_slot = (
            f"{dec['assigned_technician_id']} ({dec['assigned_slot']})"
            if dec.get("assigned_technician_id")
            else "Released / None"
        )
        lines.append(
            f"| `{item['visit_id']}` | {item['case_label']} | `{dec['final_status']}` | "
            f"{'YES' if item['needs_human'] else 'NO'} | {tech_slot} | {dec['decision_reason']} |"
        )

    lines.extend(
        [
            "",
            "## 2. PostgreSQL Demo: Tomorrow's Final Schedule by Technician",
            "",
            "Query (`db/postgres/queries.sql`):",
            "```sql",
            sql_query.strip(),
            "```",
            "",
            "| Tech | Name | Slot | Status | Source | Visit / Waitlist | Customer | Appliance |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for row in report["schedule"]:
        ref = row.get("visit_id") or row.get("waiting_id") or "--"
        lines.append(
            f"| `{row['technician_id']}` | {row['technician_name']} | `{row['slot_label']}` | "
            f"`{row['slot_status']}` | `{row['source_type']}` | `{ref}` | {row['customer_name']} | {row['appliance_type']} |"
        )

    lines.extend(
        [
            "",
            "## 3. Waiting List Status After Freed-Slot Promotion",
            "",
            "| Wait ID | Customer | Appliance | Preferred Slot | Status | Reason |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for w in report["waiting_list"]:
        lines.append(
            f"| `{w['waiting_id']}` | {w['customer_name']} | {w['appliance_type']} | "
            f"`{w['preferred_slot']}` | `{w['status']}` | {w['decision_reason']} |"
        )

    lines.extend(
        [
            "",
            "## 4. MongoDB Demo: One Saved Call Transcript Document",
            "",
            "```json",
            json.dumps(sample_transcript, indent=2, ensure_ascii=False),
            "```",
            "",
            "## 5. MongoDB Demo: Query Finding Cases Sent to a Human (`{ needs_human: true }`)",
            "",
            "```javascript",
            "db.agent_decision_logs.find({ needs_human: true }, { _id: 0, visit_id: 1, customer_name: 1, final_status: 1, handoff_reason: 1 }).sort({ created_at: -1 });",
            "```",
            "",
            f"**Matched {len(human_handoffs)} human-handoff documents:**",
            "",
            "| Visit | Customer | Final Status | Urgency | Handoff Reason |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for h in human_handoffs:
        lines.append(
            f"| `{h.get('visit_id')}` | {h.get('customer_name')} | `{h.get('final_status')}` | "
            f"`{h.get('urgency_level')}` | {h.get('handoff_reason') or h.get('decision_reason')} |"
        )

    out_path = ROOT / "docs" / "TEST_CASE_RESULTS.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"WROTE {out_path} ({len(report['case_results'])} cases, {len(report['schedule'])} schedule rows, {len(human_handoffs)} handoffs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
