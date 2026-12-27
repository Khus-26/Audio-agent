from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from pymongo import ASCENDING, DESCENDING, MongoClient

from app.config import get_settings


class MongoRepository:
    """Document store for multi-turn call transcripts, extracted JSON, decision logs, and trace snapshots."""

    def __init__(self, uri: Optional[str] = None, db_name: Optional[str] = None) -> None:
        settings = get_settings()
        self.uri = uri or settings.mongo_uri
        self.db_name = db_name or settings.mongo_db
        self._closed = False
        self._client = MongoClient(self.uri, serverSelectionTimeoutMS=5000)
        self._db = self._client[self.db_name]

    def _ensure_open(self) -> None:
        if self._closed:
            self._client = MongoClient(self.uri, serverSelectionTimeoutMS=5000)
            self._db = self._client[self.db_name]
            self._closed = False

    def check_health(self) -> bool:
        try:
            self._ensure_open()
            self._client.admin.command("ping")
            return True
        except Exception:
            return False

    def ensure_indexes(self) -> None:
        self.agent_decision_logs.create_index(
            [("needs_human", ASCENDING), ("created_at", DESCENDING)],
            name="idx_decision_needs_human_created_at",
        )
        self.agent_decision_logs.create_index(
            [("trace_id", ASCENDING)],
            name="idx_decision_trace_id",
        )
        self.agent_decision_logs.create_index(
            [("session_id", ASCENDING)],
            name="idx_decision_session_id",
        )
        self.langsmith_trace_snapshots.create_index(
            [("trace_id", ASCENDING)],
            name="idx_trace_snapshot_trace_id",
        )
        self.langsmith_trace_snapshots.create_index(
            [("created_at", DESCENDING)],
            name="idx_trace_snapshot_created_at",
        )
        self.call_transcripts.create_index(
            [("session_id", ASCENDING)],
            name="idx_transcript_session_id",
        )
        self.call_transcripts.create_index(
            [("created_at", DESCENDING)],
            name="idx_transcript_created_at",
        )
        self.extracted_details.create_index(
            [("session_id", ASCENDING)],
            name="idx_extracted_session_id",
        )
        self.security_audit_logs.create_index(
            [("created_at", DESCENDING)],
            name="idx_audit_created_at",
        )
        self.outbound_webhook_events.create_index(
            [("status", ASCENDING), ("created_at", DESCENDING)],
            name="idx_webhook_status_created_at",
        )

    @property
    def call_transcripts(self):
        self._ensure_open()
        return self._db["call_transcripts"]

    @property
    def extracted_details(self):
        self._ensure_open()
        return self._db["extracted_details"]

    @property
    def agent_decision_logs(self):
        self._ensure_open()
        return self._db["agent_decision_logs"]

    @property
    def langsmith_trace_snapshots(self):
        self._ensure_open()
        return self._db["langsmith_trace_snapshots"]

    @property
    def security_audit_logs(self):
        self._ensure_open()
        return self._db["security_audit_logs"]

    @property
    def outbound_webhook_events(self):
        self._ensure_open()
        return self._db["outbound_webhook_events"]

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            pass
        self._closed = True

    def clear_all(self) -> None:
        self.call_transcripts.delete_many({})
        self.extracted_details.delete_many({})
        self.agent_decision_logs.delete_many({})
        self.langsmith_trace_snapshots.delete_many({})
        self.security_audit_logs.delete_many({})
        self.outbound_webhook_events.delete_many({})

    def save_audit_event(self, payload: Dict[str, Any]) -> str:
        doc = {
            **payload,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        res = self.security_audit_logs.insert_one(doc)
        return str(res.inserted_id)

    def list_audit_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        return list(
            self.security_audit_logs.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit)
        )

    def save_webhook_event(self, payload: Dict[str, Any]) -> str:
        doc = {
            **payload,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        res = self.outbound_webhook_events.insert_one(doc)
        return str(res.inserted_id)

    def list_dead_letter_webhooks(self, limit: int = 50) -> List[Dict[str, Any]]:
        return list(
            self.outbound_webhook_events.find({"status": "dead_letter"}, {"_id": 0})
            .sort("created_at", DESCENDING)
            .limit(limit)
        )

    def list_webhook_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        return list(
            self.outbound_webhook_events.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit)
        )

    def save_call_transcript(self, payload: Dict[str, Any]) -> str:
        doc = {
            **payload,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        res = self.call_transcripts.insert_one(doc)
        return str(res.inserted_id)

    def save_extracted_details(self, payload: Dict[str, Any]) -> str:
        doc = {
            **payload,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        res = self.extracted_details.insert_one(doc)
        return str(res.inserted_id)

    def save_decision_log(self, payload: Dict[str, Any]) -> str:
        doc = {
            **payload,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        res = self.agent_decision_logs.insert_one(doc)
        return str(res.inserted_id)

    def save_trace_snapshot(self, payload: Dict[str, Any]) -> str:
        doc = {
            **payload,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        res = self.langsmith_trace_snapshots.insert_one(doc)
        return str(res.inserted_id)

    def get_sample_transcript_document(self) -> Optional[Dict[str, Any]]:
        return self.call_transcripts.find_one({}, {"_id": 0}, sort=[("created_at", DESCENDING)])

    def find_human_handoff_cases(self, limit: int = 25) -> List[Dict[str, Any]]:
        cursor = (
            self.agent_decision_logs.find({"needs_human": True}, {"_id": 0})
            .sort("created_at", DESCENDING)
            .limit(limit)
        )
        return list(cursor)

    def list_decision_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        return list(self.agent_decision_logs.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit))

    def list_trace_snapshots(self, limit: int = 20) -> List[Dict[str, Any]]:
        return list(
            self.langsmith_trace_snapshots.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit)
        )

    def get_trace_snapshot(self, trace_id: str) -> Optional[Dict[str, Any]]:
        return self.langsmith_trace_snapshots.find_one(
            {"trace_id": trace_id},
            {"_id": 0},
            sort=[("created_at", DESCENDING)],
        )

