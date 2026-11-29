# Events feature

Todo changes leave the service as events through a transactional outbox; the history projection in MongoDB is the example consumer. Enabled by `APP_EVENTS__*` (requires `APP_POSTGRES__DSN`); the history also needs `APP_MONGODB__DSN`.

| Layer | Module |
| --- | --- |
| Application | `application/todos/ports.py` (`TodoHistory`), `use_cases.py` (`GetHistory`, `RecordHistory`) |
| Wire | `adapters/wire/todos.py` (`TodoEventData`, `schema_version` 1) |
| Messaging | `adapters/messaging/transport.py` (`Transport`, `Delivery`), `kafka.py`, `rabbit.py` |
| Outbound | `adapters/outbound/sql/unit_of_work.py` (`stage()`), `sql/todos.py` (`add_event` stages the wire payload), `sql/outbox.py` (`Outbox`, `deliver`, `relay`, `SQLQuarantine`), `mongo/todos_history.py` (`MongoTodoHistory`) |
| Inbound | `adapters/inbound/events/consumer.py` (`EventConsumer`, `Retry`, `Quarantine`), `events/todos.py` (`history_handler`), `http/todos/history.py` |
| Bootstrap | `bootstrap/events.py` (`make_transport`, `EventsProvider`), `bootstrap/mongodb.py` (`MongoProvider`), `bootstrap/workers.py` (CLI, `CONSUMERS`, readiness file, relay loop) |

## Flow

1. `SQLTodoUnitOfWork.add_event` stages an `outbox` row with the `TodoEventData` payload and the trace context, committed with the change. The API container has no broker.
2. The relay claims due rows (`FOR UPDATE SKIP LOCKED`, 30 s lease token), publishes with a 5 s timeout and records `delivered`, `pending` with backoff, or `failed` after `publish_attempts`; `retry-event UUID` resets a failed row.
3. A consumer worker subscribes its group `<consumer_group_prefix>.<name>` and wraps the handler in `EventConsumer`: ack after success, retry `DependencyUnavailableError` (`delivery_attempts`), quarantine everything else and exhausted retries (then ack), release when stopping.
4. `MongoTodoHistory.add` is idempotent through unique indexes; `GET /api/v1/todos/{id}/history` reads it newest first.

## Rules

- Delivery is at least once: every consumer must be idempotent, and ordering is only per Kafka partition (keyed by todo ID).
- Never add the broker check to the API: writes go to the outbox. Workers check `postgres`, `events` and their own components (`Consumer.needs`).
- A new event type: extend the wire contract compatibly (or bump `schema_version` and keep consumers reading the old one), stage it from the unit of work, and test the round trip in `tests/adapters/wire/`.
- A new consumer: a handler factory `(AsyncContainer) -> EventHandler` in `adapters/inbound/events/<feature>.py`, a `CONSUMERS` entry, a Compose service with the worker healthcheck, and a live test in `tests/integration/test_events.py`.
- The RabbitMQ transport uses one durable queue, so all consumer roles compete for the same messages; with several consumer kinds use Kafka or give each kind its own destination.
- Runbook: `docs/operations.md`. Tests: see the [test guide](../tests.md).
