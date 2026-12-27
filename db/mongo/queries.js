// MongoDB Demo Queries for Voice AI Repair Agent
// Run with: mongosh "$MONGO_URI" db/mongo/queries.js  (or pipe via stdin)

// 1. Inspect one saved call transcript document
print("=== 1. Sample Saved Call Transcript Document ===");
printjson(
  db.getSiblingDB("repair_voice_logs").call_transcripts.findOne(
    {},
    { _id: 0 }
  )
);

// 2. Find all cases sent to a human (from agent_decision_logs)
print("=== 2. Cases Sent to Human (needs_human: true) ===");
printjson(
  db.getSiblingDB("repair_voice_logs").agent_decision_logs.find(
    { needs_human: true },
    {
      _id: 0,
      session_id: 1,
      visit_id: 1,
      customer_id: 1,
      case_label: 1,
      urgency_level: 1,
      handoff_reason: 1,
      decision_reason: 1,
      trace_id: 1,
      created_at: 1
    }
  ).sort({ created_at: -1 }).toArray()
);
