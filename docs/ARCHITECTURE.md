# Architecture Deep Dive — Family Travel Concierge Agent

## 1. Multi-Agent Orchestration & Strategic Model Routing

Rather than building a single monolithic agent, **FamiliaGo** decomposes responsibilities across an ADK multi-agent hierarchy paired with explicit model tiering (`travel_concierge/config/model_routing.py`):

| Agent | ADK Pattern | Model Tier | Default Model | Primary Responsibility |
| --- | --- | --- | --- | --- |
| `family_travel_concierge` | Root Coordinator (`LlmAgent`) | `FAST` | `gemini-2.5-flash` | Bilingual intake, persistent preference recall, sub-agent routing |
| `itinerary_planning_pipeline` | `SequentialAgent` | Composite | — | Deterministic 3-stage itinerary planning workflow |
| ├─ `destination_research_agent` | Stage 1 (`LlmAgent`) | `FAST` | `gemini-2.5-flash` | Preference recall & destination/seasonality filtering |
| ├─ `itinerary_architect_agent` | Stage 2 (`LlmAgent`) | `REASONING` | `gemini-2.5-pro` | Multi-constraint kid-paced day-by-day schedule & USD/BRL budget |
| └─ `itinerary_quality_reviewer_agent` | Stage 3 (`LlmAgent`) | `FAST` | `gemini-2.5-flash` | Strict Pydantic `output_schema=ItineraryReviewOutput` quality audit |
| `reservation_specialist_agent` | Specialist (`LlmAgent`) | `REASONING` | `gemini-2.5-pro` | Flight/hotel/activity tradeoff comparison & HITL booking/cancellation |
| `calendar_concierge_agent` | Specialist (`LlmAgent`) | `FAST` | `gemini-2.5-flash` | Availability conflict checks & HITL hybrid Google Calendar sync |

`ModelRouter.route()` also supports dynamic complexity escalation: large family groups (`>= 6` travelers), extended vacations (`> 10` days), or multi-city itineraries escalate research and scheduling tasks to the `REASONING` (Pro) tier automatically.

---

## 2. Human-in-the-Loop (HITL) Confirmation Sequence

All irreversible actions (`confirm_flight_reservation`, `confirm_hotel_reservation`, `confirm_activity_or_dining_reservation`, `cancel_travel_reservation`, `schedule_trip_itinerary_to_calendar`, `delete_trip_calendar_event`) enforce two synchronized layers of HITL protection:

1. **ADK Runtime Gate**: Wrapped with `FunctionTool(fn, require_confirmation=True)` (or dynamic predicate `requires_paid_booking_confirmation`) and `App(..., resumability_config=ResumabilityConfig(is_resumable=True))`.
2. **In-Tool Handshake**: Calls `tool_context.request_confirmation(hint=..., payload=...)` when `tool_context.tool_confirmation` is unset, aborts with `status="cancelled_by_user"` on rejection, and writes to SQLite / Google Calendar **only** when `tool_confirmation.confirmed is True`.

```mermaid
sequenceDiagram
    participant U as Family User
    participant A as Reservation / Calendar Agent
    participant G as Guardrail Plugin
    participant T as HITL Tool
    participant DB as SQLite / Google Calendar

    U->>A: "Confirm flight SA402 for 4 travelers"
    A->>G: before_tool_callback (spend cap + PII check)
    G-->>A: Allowed
    A->>T: confirm_flight_reservation(...)
    T->>T: tool_confirmation is None -> request_confirmation(hint, payload)
    T-->>U: Pause invocation: awaiting_human_confirmation
    U->>A: FunctionResponse(adk_request_confirmation, confirmed=true)
    A->>T: Resume confirm_flight_reservation with confirmed=true
    T->>DB: Persist confirmed reservation (SYNFLT...)
    T-->>U: Confirmed with synthetic confirmation code
```

---

## 3. Context Bloat Management, Persistent State & Async Memory

- **History Compaction**: Configured on the ADK `App` via `EventsCompactionConfig(compaction_interval=6, overlap_size=2, token_threshold=16000, event_retention_size=4)` alongside `ContextCacheConfig(min_tokens=4096, ttl_seconds=1800, cache_intervals=10)`. An offline `TokenSlidingWindowCompactor` provides deterministic token-budget trimming with PII redaction.
- **Persistent Sessions**: `create_session_service()` connects to `SqliteSessionService` locally, `DatabaseSessionService` (Cloud SQL PostgreSQL via Secret Manager) in Cloud Run, or `VertexAiSessionService` on Vertex AI Agent Engine.
- **Semantic Vector Store & Async Consolidation**: `AsyncMemoryConsolidationPlugin` captures turn text and schedules `AsyncMemoryConsolidationWorker.enqueue_non_blocking(...)` via `asyncio.create_task` in `after_run_callback`. Every fact is scrubbed via `PiiRedactor` before embedding and persisting to `PersistentFamilyStore` (and optionally `VertexAiMemoryBankService`), preventing UI blocking.

---

## 4. Observability, Intent vs. Outcome & PII Redaction

- **Structured JSON Logging**: `travel_concierge/observability/logging.py` emits Cloud Logging–compatible JSON lines (`timestamp`, `severity`, `trace_id`, `span_id`, `event`, structured metadata) with an automatic PII scrubbing processor on every log record.
- **Intent vs. Outcome Audit**: `ObservabilityAndAuditPlugin` records a paired `phase="INTENT"` event before every tool call and a `phase="OUTCOME"` event afterward sharing the same `action_id` and OpenTelemetry `trace_id`, capturing `intent_matched_outcome` and `latency_ms` in both JSON logs and the persistent SQLite `audit_trail` table.
- **OpenTelemetry Distributed Tracing**: Spans nest cleanly under a single request trace (`concierge.request` → `agent.<name>` → `llm.generate_content` / `tool.<name>` / `guardrail.*` / `memory.consolidate_async`) using OpenTelemetry GenAI semantic attributes and export to Google Cloud Trace, OTLP HTTP, or `InMemorySpanExporter`.
- **Hybrid PII Redaction**: `PiiRedactor` integrates Google Cloud DLP (`google.cloud.dlp_v2.DlpServiceClient.deidentify_content`) when `ENABLE_CLOUD_DLP=true` and applies always-on local deterministic scrubbers (Luhn-checked payment cards, emails, phones, Brazilian CPFs, US SSNs, passports, and Bearer/API tokens) across both logging and memory pipelines.
