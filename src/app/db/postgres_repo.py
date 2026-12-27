from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
import psycopg
from psycopg.rows import dict_row

try:
    from psycopg_pool import ConnectionPool
except ImportError:  # pragma: no cover
    ConnectionPool = None  # type: ignore[assignment]

from app.config import CANONICAL_SLOTS, get_settings
from app.data.seed_data import (
    CUSTOMERS,
    TECHNICIANS,
    build_initial_visits,
    build_waiting_list,
    get_tomorrow_date,
)

SCHEMA_PATH = Path(__file__).resolve().parents[3] / "db" / "postgres" / "schema.sql"


class PostgresRepository:
    """Transactional relational store with connection pooling for scheduling, customers, visits, waitlist, and call responses."""

    def __init__(self, dsn: Optional[str] = None, *, use_pool: bool = True) -> None:
        settings = get_settings()
        self.dsn = dsn or settings.postgres_dsn
        self._use_pool = use_pool and ConnectionPool is not None
        self._pool_min_size = settings.pg_pool_min_size
        self._pool_max_size = settings.pg_pool_max_size
        self._connect_timeout = settings.pg_connect_timeout_seconds
        self._pool: Optional[Any] = None

    def _get_pool(self) -> Optional[Any]:
        if not self._use_pool or ConnectionPool is None:
            return None
        if self._pool is None:
            try:
                pool = ConnectionPool(
                    conninfo=self.dsn,
                    min_size=self._pool_min_size,
                    max_size=self._pool_max_size,
                    timeout=float(self._connect_timeout),
                    kwargs={"row_factory": dict_row, "connect_timeout": self._connect_timeout},
                    open=False,
                )
                pool.open(wait=True, timeout=float(self._connect_timeout))
                self._pool = pool
            except Exception:
                return None
        return self._pool

    def __del__(self) -> None:
        # Close lazily-opened pool cleanly while ignoring interpreter shutdown races.
        pool = getattr(self, "_pool", None)
        if pool is not None:
            try:
                pool.close(timeout=1.0)
            except Exception:
                pass
            self._pool = None

    def close(self) -> None:
        if self._pool is not None:
            try:
                self._pool.close()
            except Exception:
                pass
            self._pool = None

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection[Any]]:
        pool = self._get_pool()
        if pool is not None:
            with pool.connection() as conn:
                yield conn
        else:
            with psycopg.connect(
                self.dsn,
                row_factory=dict_row,
                connect_timeout=self._connect_timeout,
            ) as conn:
                yield conn

    def check_health(self) -> bool:
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")
                    cur.fetchone()
            return True
        except Exception:
            return False

    def ensure_schema(self) -> None:
        sql = SCHEMA_PATH.read_text(encoding="utf-8")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
            conn.commit()

    def reset_and_seed(self, schedule_date: Optional[date] = None) -> Dict[str, Any]:
        target_date = schedule_date or get_tomorrow_date()
        self.ensure_schema()
        visits = build_initial_visits(target_date)
        waiting = build_waiting_list(target_date)

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    TRUNCATE TABLE
                        technician_schedule,
                        call_responses,
                        waiting_list,
                        visits,
                        customers,
                        technicians
                    RESTART IDENTITY CASCADE;
                    """
                )

                for tech in TECHNICIANS:
                    cur.execute(
                        """
                        INSERT INTO technicians (technician_id, full_name, phone, skills)
                        VALUES (%s, %s, %s, %s);
                        """,
                        (tech["technician_id"], tech["full_name"], tech["phone"], tech["skills"]),
                    )

                for cust in CUSTOMERS:
                    cur.execute(
                        """
                        INSERT INTO customers (customer_id, full_name, phone, preferred_language, address, landmark, do_not_call)
                        VALUES (%s, %s, %s, %s, %s, %s, FALSE);
                        """,
                        (
                            cust["customer_id"],
                            cust["full_name"],
                            cust["phone"],
                            cust["preferred_language"],
                            cust["address"],
                            cust["landmark"],
                        ),
                    )

                for visit in visits:
                    cur.execute(
                        """
                        INSERT INTO visits (
                            visit_id, customer_id, appliance_type, scheduled_date,
                            requested_slot, assigned_technician_id, status,
                            appliance_problem, address_landmark, preferred_time_slot,
                            urgency_level, decision_reason
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, 'booked', %s, %s, %s, 'normal', 'Booked for tomorrow; awaiting confirmation call.');
                        """,
                        (
                            visit["visit_id"],
                            visit["customer_id"],
                            visit["appliance_type"],
                            visit["scheduled_date"],
                            visit["requested_slot"],
                            visit["assigned_technician_id"],
                            visit["appliance_problem"],
                            visit["address_landmark"],
                            visit["requested_slot"],
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO technician_schedule (
                            technician_id, schedule_date, slot_label, visit_id,
                            customer_id, source_type, status, decision_reason
                        )
                        VALUES (%s, %s, %s, %s, %s, 'booked_visit', 'booked', 'Initial booked visit awaiting confirmation.');
                        """,
                        (
                            visit["assigned_technician_id"],
                            visit["scheduled_date"],
                            visit["requested_slot"],
                            visit["visit_id"],
                            visit["customer_id"],
                        ),
                    )

                for item in waiting:
                    cur.execute(
                        """
                        INSERT INTO waiting_list (
                            waiting_id, customer_id, appliance_type, appliance_problem,
                            preferred_date, preferred_slot, priority, status, decision_reason
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, 'waiting', 'Queued on waiting list for freed slot.');
                        """,
                        (
                            item["waiting_id"],
                            item["customer_id"],
                            item["appliance_type"],
                            item["appliance_problem"],
                            item["preferred_date"],
                            item["preferred_slot"],
                            item["priority"],
                        ),
                    )
            conn.commit()

        return {
            "schedule_date": target_date.isoformat(),
            "technicians": len(TECHNICIANS),
            "customers": len(CUSTOMERS),
            "visits": len(visits),
            "waiting_list": len(waiting),
        }

    def get_visit_context(self, visit_id: str) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        v.*,
                        c.full_name AS customer_name,
                        c.phone AS customer_phone,
                        c.preferred_language,
                        c.address AS customer_address,
                        c.landmark AS default_landmark,
                        c.do_not_call,
                        t.full_name AS technician_name
                    FROM visits v
                    JOIN customers c ON c.customer_id = v.customer_id
                    LEFT JOIN technicians t ON t.technician_id = v.assigned_technician_id
                    WHERE v.visit_id = %s;
                    """,
                    (visit_id,),
                )
                row = cur.fetchone()
                if row and isinstance(row.get("scheduled_date"), date):
                    row["scheduled_date"] = row["scheduled_date"].isoformat()
                return row

    def list_visits(self, schedule_date: Optional[date] = None) -> List[Dict[str, Any]]:
        target_date = schedule_date or get_tomorrow_date()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        v.visit_id, v.customer_id, c.full_name AS customer_name, c.phone,
                        c.do_not_call, v.appliance_type, v.scheduled_date, v.requested_slot,
                        v.assigned_technician_id, t.full_name AS technician_name,
                        v.status, v.appliance_problem, v.address_landmark,
                        v.preferred_time_slot, v.urgency_level, v.decision_reason
                    FROM visits v
                    JOIN customers c ON c.customer_id = v.customer_id
                    LEFT JOIN technicians t ON t.technician_id = v.assigned_technician_id
                    WHERE v.scheduled_date = %s
                    ORDER BY v.visit_id;
                    """,
                    (target_date,),
                )
                rows = cur.fetchall()
                for row in rows:
                    row["scheduled_date"] = row["scheduled_date"].isoformat()
                return rows

    def list_technicians(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM technicians ORDER BY technician_id;")
                return cur.fetchall()

    def list_waiting_list(self, schedule_date: Optional[date] = None) -> List[Dict[str, Any]]:
        target_date = schedule_date or get_tomorrow_date()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT w.*, c.full_name AS customer_name, c.phone, c.landmark
                    FROM waiting_list w
                    JOIN customers c ON c.customer_id = w.customer_id
                    WHERE w.preferred_date = %s
                    ORDER BY w.priority, w.waiting_id;
                    """,
                    (target_date,),
                )
                rows = cur.fetchall()
                for row in rows:
                    row["preferred_date"] = row["preferred_date"].isoformat()
                return rows

    def list_call_responses(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT cr.*, c.full_name AS customer_name
                    FROM call_responses cr
                    JOIN customers c ON c.customer_id = cr.customer_id
                    ORDER BY cr.response_id DESC
                    LIMIT %s;
                    """,
                    (limit,),
                )
                return cur.fetchall()

    def record_call_response(
        self,
        session_id: str,
        visit_id: Optional[str],
        customer_id: str,
        dtmf_digit: Optional[str],
        outcome: str,
        raw_reply: Optional[str],
        language_detected: Optional[str],
        trace_id: str,
    ) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO call_responses (
                        session_id, visit_id, customer_id, dtmf_digit, outcome,
                        raw_reply, language_detected, trace_id
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING response_id;
                    """,
                    (
                        session_id,
                        visit_id,
                        customer_id,
                        dtmf_digit,
                        outcome,
                        raw_reply,
                        language_detected,
                        trace_id,
                    ),
                )
                rid = cur.fetchone()["response_id"]
            conn.commit()
        return int(rid)

    def mark_customer_dnc(self, customer_id: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE customers
                    SET do_not_call = TRUE, dnc_updated_at = NOW()
                    WHERE customer_id = %s;
                    """,
                    (customer_id,),
                )
            conn.commit()

    def get_slot_availability(
        self,
        schedule_date: date,
        slot_label: Optional[str] = None,
        appliance_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        slots_to_check = [slot_label] if slot_label else list(CANONICAL_SLOTS)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM technicians WHERE active = TRUE ORDER BY technician_id;")
                techs = cur.fetchall()
                cur.execute(
                    """
                    SELECT technician_id, slot_label
                    FROM technician_schedule
                    WHERE schedule_date = %s
                      AND status IN ('booked', 'confirmed', 'waitlist_filled', 'rescheduled', 'held_for_human');
                    """,
                    (schedule_date,),
                )
                occupied = {(r["technician_id"], r["slot_label"]) for r in cur.fetchall()}

        available: List[Dict[str, Any]] = []
        for slot in slots_to_check:
            for tech in techs:
                if (tech["technician_id"], slot) not in occupied:
                    skill_match = bool(appliance_type and appliance_type in (tech.get("skills") or []))
                    available.append(
                        {
                            "technician_id": tech["technician_id"],
                            "technician_name": tech["full_name"],
                            "slot_label": slot,
                            "skill_match": skill_match,
                        }
                    )
        available.sort(key=lambda x: (not x["skill_match"], x["slot_label"], x["technician_id"]))
        return available

    def confirm_existing_visit(
        self,
        visit_id: str,
        appliance_problem: Optional[str],
        address_landmark: Optional[str],
        preferred_time_slot: Optional[str],
        reason: str,
    ) -> Dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE visits
                    SET status = 'confirmed',
                        appliance_problem = COALESCE(%s, appliance_problem),
                        address_landmark = COALESCE(%s, address_landmark),
                        preferred_time_slot = COALESCE(%s, preferred_time_slot),
                        decision_reason = %s,
                        updated_at = NOW()
                    WHERE visit_id = %s
                    RETURNING assigned_technician_id, scheduled_date, requested_slot;
                    """,
                    (appliance_problem, address_landmark, preferred_time_slot, reason, visit_id),
                )
                visit = cur.fetchone()
                cur.execute(
                    """
                    UPDATE technician_schedule
                    SET status = 'confirmed',
                        decision_reason = %s,
                        updated_at = NOW()
                    WHERE visit_id = %s
                      AND status IN ('booked', 'confirmed', 'rescheduled', 'held_for_human');
                    """,
                    (reason, visit_id),
                )
                cur.execute(
                    "SELECT full_name FROM technicians WHERE technician_id = %s;",
                    (visit["assigned_technician_id"],),
                )
                tech = cur.fetchone()
            conn.commit()
        return {
            "technician_id": visit["assigned_technician_id"],
            "technician_name": tech["full_name"] if tech else None,
            "slot_label": visit["requested_slot"],
        }

    def release_visit_slot(
        self,
        visit_id: str,
        visit_status: str,
        reason: str,
        appliance_problem: Optional[str] = None,
        address_landmark: Optional[str] = None,
        urgency_level: str = "normal",
    ) -> Dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT schedule_id, technician_id, schedule_date, slot_label
                    FROM technician_schedule
                    WHERE visit_id = %s
                      AND status IN ('booked', 'confirmed', 'rescheduled', 'held_for_human')
                    FOR UPDATE;
                    """,
                    (visit_id,),
                )
                sched = cur.fetchone()
                if sched:
                    cur.execute(
                        """
                        UPDATE technician_schedule
                        SET status = 'released',
                            decision_reason = %s,
                            updated_at = NOW()
                        WHERE schedule_id = %s;
                        """,
                        (reason, sched["schedule_id"]),
                    )
                cur.execute(
                    """
                    UPDATE visits
                    SET status = %s,
                        appliance_problem = COALESCE(%s, appliance_problem),
                        address_landmark = COALESCE(%s, address_landmark),
                        urgency_level = %s,
                        decision_reason = %s,
                        updated_at = NOW()
                    WHERE visit_id = %s;
                    """,
                    (visit_status, appliance_problem, address_landmark, urgency_level, reason, visit_id),
                )
            conn.commit()
        return {
            "slot_freed": sched is not None,
            "freed_technician_id": sched["technician_id"] if sched else None,
            "freed_slot": sched["slot_label"] if sched else None,
        }

    def reschedule_visit_slot(
        self,
        visit_id: str,
        target_slot: str,
        appliance_problem: Optional[str],
        address_landmark: Optional[str],
        reason: str,
    ) -> Dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT * FROM visits WHERE visit_id = %s FOR UPDATE;", (visit_id,))
                visit = cur.fetchone()
                if not visit:
                    raise ValueError(f"Unknown visit_id: {visit_id}")
                schedule_date = visit["scheduled_date"]
                appliance_type = visit["appliance_type"]

                # Find open technician for requested slot (excluding visit's own slot if same slot)
                cur.execute("SELECT * FROM technicians WHERE active = TRUE ORDER BY technician_id;")
                techs = cur.fetchall()
                cur.execute(
                    """
                    SELECT technician_id, slot_label
                    FROM technician_schedule
                    WHERE schedule_date = %s
                      AND status IN ('booked', 'confirmed', 'waitlist_filled', 'rescheduled', 'held_for_human')
                      AND (visit_id IS NULL OR visit_id <> %s);
                    """,
                    (schedule_date, visit_id),
                )
                occupied = {(r["technician_id"], r["slot_label"]) for r in cur.fetchall()}

                candidates = [
                    t for t in techs if (t["technician_id"], target_slot) not in occupied
                ]
                candidates.sort(
                    key=lambda t: (
                        appliance_type not in (t.get("skills") or []),
                        t["technician_id"] != visit["assigned_technician_id"],
                        t["technician_id"],
                    )
                )

                if not candidates:
                    # Requested slot is full! Collect available alternatives across other slots.
                    alternatives: List[Dict[str, str]] = []
                    for slot in CANONICAL_SLOTS:
                        if slot == target_slot:
                            continue
                        for t in techs:
                            if (t["technician_id"], slot) not in occupied:
                                alternatives.append(
                                    {
                                        "slot_label": slot,
                                        "technician_id": t["technician_id"],
                                        "technician_name": t["full_name"],
                                    }
                                )
                                break
                    hold_reason = (
                        f"Requested slot {target_slot} is full across all 3 technicians; sent to human with alternatives."
                    )
                    cur.execute(
                        """
                        UPDATE visits
                        SET status = 'needs_human',
                            appliance_problem = COALESCE(%s, appliance_problem),
                            address_landmark = COALESCE(%s, address_landmark),
                            preferred_time_slot = %s,
                            decision_reason = %s,
                            updated_at = NOW()
                        WHERE visit_id = %s;
                        """,
                        (appliance_problem, address_landmark, target_slot, hold_reason, visit_id),
                    )
                    cur.execute(
                        """
                        UPDATE technician_schedule
                        SET status = 'held_for_human',
                            decision_reason = %s,
                            updated_at = NOW()
                        WHERE visit_id = %s
                          AND status IN ('booked', 'confirmed', 'rescheduled', 'held_for_human');
                        """,
                        (hold_reason, visit_id),
                    )
                    conn.commit()
                    return {
                        "success": False,
                        "slot_full": True,
                        "alternatives": alternatives,
                        "decision_reason": hold_reason,
                    }

                chosen = candidates[0]
                # Release old slot first, then insert new slot row (enforced by unique partial index)
                cur.execute(
                    """
                    UPDATE technician_schedule
                    SET status = 'released',
                        decision_reason = %s,
                        updated_at = NOW()
                    WHERE visit_id = %s
                      AND status IN ('booked', 'confirmed', 'rescheduled', 'held_for_human');
                    """,
                    (f"Released original slot on reschedule to {target_slot}.", visit_id),
                )
                cur.execute(
                    """
                    INSERT INTO technician_schedule (
                        technician_id, schedule_date, slot_label, visit_id,
                        customer_id, source_type, status, decision_reason
                    )
                    VALUES (%s, %s, %s, %s, %s, 'rescheduled_visit', 'rescheduled', %s);
                    """,
                    (
                        chosen["technician_id"],
                        schedule_date,
                        target_slot,
                        visit_id,
                        visit["customer_id"],
                        reason,
                    ),
                )
                cur.execute(
                    """
                    UPDATE visits
                    SET status = 'rescheduled',
                        assigned_technician_id = %s,
                        requested_slot = %s,
                        preferred_time_slot = %s,
                        appliance_problem = COALESCE(%s, appliance_problem),
                        address_landmark = COALESCE(%s, address_landmark),
                        decision_reason = %s,
                        updated_at = NOW()
                    WHERE visit_id = %s;
                    """,
                    (
                        chosen["technician_id"],
                        target_slot,
                        target_slot,
                        appliance_problem,
                        address_landmark,
                        reason,
                        visit_id,
                    ),
                )
                conn.commit()
                return {
                    "success": True,
                    "slot_full": False,
                    "technician_id": chosen["technician_id"],
                    "technician_name": chosen["full_name"],
                    "slot_label": target_slot,
                    "decision_reason": reason,
                }

    def hold_visit_for_human(
        self,
        visit_id: str,
        visit_status: str,
        urgency_level: str,
        appliance_problem: Optional[str],
        address_landmark: Optional[str],
        preferred_time_slot: Optional[str],
        reason: str,
    ) -> Dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE visits
                    SET status = %s,
                        urgency_level = %s,
                        appliance_problem = COALESCE(%s, appliance_problem),
                        address_landmark = COALESCE(%s, address_landmark),
                        preferred_time_slot = COALESCE(%s, preferred_time_slot),
                        decision_reason = %s,
                        updated_at = NOW()
                    WHERE visit_id = %s
                    RETURNING assigned_technician_id, requested_slot;
                    """,
                    (
                        visit_status,
                        urgency_level,
                        appliance_problem,
                        address_landmark,
                        preferred_time_slot,
                        reason,
                        visit_id,
                    ),
                )
                visit = cur.fetchone()
                cur.execute(
                    """
                    UPDATE technician_schedule
                    SET status = 'held_for_human',
                        decision_reason = %s,
                        updated_at = NOW()
                    WHERE visit_id = %s
                      AND status IN ('booked', 'confirmed', 'rescheduled', 'held_for_human');
                    """,
                    (reason, visit_id),
                )
                cur.execute(
                    "SELECT full_name FROM technicians WHERE technician_id = %s;",
                    (visit["assigned_technician_id"],),
                )
                tech = cur.fetchone()
            conn.commit()
        return {
            "technician_id": visit["assigned_technician_id"],
            "technician_name": tech["full_name"] if tech else None,
            "slot_label": visit["requested_slot"],
        }

    def promote_waiting_list(self, schedule_date: Optional[date] = None) -> List[Dict[str, Any]]:
        """Fill freed slots (released rows without an active replacement) from the waiting list."""
        target_date = schedule_date or get_tomorrow_date()
        promotions: List[Dict[str, Any]] = []

        with self._connect() as conn:
            with conn.cursor() as cur:
                # Find released slots that are still free (no active booking on that technician+slot)
                cur.execute(
                    """
                    SELECT DISTINCT ts.technician_id, t.full_name AS technician_name,
                                    t.skills, ts.slot_label
                    FROM technician_schedule ts
                    JOIN technicians t ON t.technician_id = ts.technician_id
                    WHERE ts.schedule_date = %s
                      AND ts.status = 'released'
                      AND NOT EXISTS (
                          SELECT 1 FROM technician_schedule active
                          WHERE active.technician_id = ts.technician_id
                            AND active.schedule_date = ts.schedule_date
                            AND active.slot_label = ts.slot_label
                            AND active.status IN ('booked', 'confirmed', 'waitlist_filled', 'rescheduled', 'held_for_human')
                      )
                    ORDER BY ts.slot_label, ts.technician_id;
                    """,
                    (target_date,),
                )
                freed_slots = cur.fetchall()

                cur.execute(
                    """
                    SELECT w.*, c.full_name AS customer_name, c.do_not_call
                    FROM waiting_list w
                    JOIN customers c ON c.customer_id = w.customer_id
                    WHERE w.preferred_date = %s
                      AND w.status = 'waiting'
                      AND c.do_not_call = FALSE
                    ORDER BY w.priority, w.waiting_id
                    FOR UPDATE OF w;
                    """,
                    (target_date,),
                )
                waiters = cur.fetchall()

                remaining_freed = list(freed_slots)
                for waiter in waiters:
                    if not remaining_freed:
                        break
                    # Prefer freed slot matching preferred_slot and technician skills
                    best_idx: Optional[int] = None
                    best_score = -1
                    for idx, slot in enumerate(remaining_freed):
                        score = 0
                        if waiter.get("preferred_slot") == slot["slot_label"]:
                            score += 10
                        if waiter["appliance_type"] in (slot.get("skills") or []):
                            score += 5
                        if score > best_score:
                            best_score = score
                            best_idx = idx
                    if best_idx is None:
                        continue

                    chosen = remaining_freed.pop(best_idx)
                    reason = (
                        f"Promoted waitlisted customer {waiter['customer_name']} ({waiter['waiting_id']}) "
                        f"into freed slot {chosen['slot_label']} with {chosen['technician_name']}."
                    )
                    cur.execute(
                        """
                        INSERT INTO technician_schedule (
                            technician_id, schedule_date, slot_label, waiting_id,
                            customer_id, source_type, status, decision_reason
                        )
                        VALUES (%s, %s, %s, %s, %s, 'waitlist_fill', 'waitlist_filled', %s);
                        """,
                        (
                            chosen["technician_id"],
                            target_date,
                            chosen["slot_label"],
                            waiter["waiting_id"],
                            waiter["customer_id"],
                            reason,
                        ),
                    )
                    cur.execute(
                        """
                        UPDATE waiting_list
                        SET status = 'promoted',
                            decision_reason = %s
                        WHERE waiting_id = %s;
                        """,
                        (reason, waiter["waiting_id"]),
                    )
                    promotions.append(
                        {
                            "waiting_id": waiter["waiting_id"],
                            "customer_id": waiter["customer_id"],
                            "customer_name": waiter["customer_name"],
                            "appliance_type": waiter["appliance_type"],
                            "technician_id": chosen["technician_id"],
                            "technician_name": chosen["technician_name"],
                            "slot_label": chosen["slot_label"],
                            "decision_reason": reason,
                        }
                    )
            conn.commit()
        return promotions

    def get_tomorrows_schedule_by_technician(
        self, schedule_date: Optional[date] = None
    ) -> List[Dict[str, Any]]:
        target_date = schedule_date or get_tomorrow_date()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT
                        t.technician_id,
                        t.full_name AS technician_name,
                        ts.schedule_date,
                        ts.slot_label,
                        ts.status AS slot_status,
                        ts.source_type,
                        ts.visit_id,
                        ts.waiting_id,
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
                    WHERE ts.schedule_date = %s
                      AND ts.status <> 'released'
                    ORDER BY t.technician_id, ts.slot_label;
                    """,
                    (target_date,),
                )
                rows = cur.fetchall()
                for row in rows:
                    row["schedule_date"] = row["schedule_date"].isoformat()
                return rows

    def verify_double_booking_prevented(
        self, technician_id: str, schedule_date: date, slot_label: str, customer_id: str, waiting_id: str
    ) -> bool:
        """Attempt an overlapping active booking to verify PostgreSQL rejects double-booking."""
        try:
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO technician_schedule (
                            technician_id, schedule_date, slot_label, waiting_id,
                            customer_id, source_type, status, decision_reason
                        )
                        VALUES (%s, %s, %s, %s, %s, 'waitlist_fill', 'waitlist_filled', 'Double-booking test');
                        """,
                        (technician_id, schedule_date, slot_label, waiting_id, customer_id),
                    )
                conn.commit()
            return False
        except psycopg.errors.UniqueViolation:
            return True
