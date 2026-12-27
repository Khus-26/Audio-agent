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
