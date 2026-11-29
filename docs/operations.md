# Operations

## Processes and readiness

A deployment with events runs the API, one or more `relay` workers and one worker per consumer (`history`), all from the same image and `.env`. Apply migrations (`docker compose --profile migrate run --rm migrate`) before starting or upgrading any of them. Send SIGTERM to stop a worker and allow its grace period: the relay finishes the current batch, a consumer stops taking messages and releases the one it is handling.

Readiness is checked per process. The API's `/ready` covers PostgreSQL, Redis, jobs, MongoDB and the JWKS (`auth`) when they are configured, but not the event broker: writes go to the outbox, so a broker outage only delays events. A worker keeps `/tmp/app-worker-ready` while the dependencies it needs answer (relay: PostgreSQL and the broker; `history`: also MongoDB) and exposes `app_dependency_available` on its metrics port 9100. Keep `/metrics` and port 9100 on the monitoring network.

## Delivery and recovery

- Delivery is at least once. A relay leases a batch of due outbox rows for 30 s; if it dies after the broker confirmed a message but before recording it, the lease expires and the event is published again. Several relays may run: `FOR UPDATE SKIP LOCKED` gives them disjoint rows, and a stale lease cannot overwrite a newer one.
- Consumers must be idempotent. The history projection has unique indexes on the event ID and on todo ID plus version, so an identical replay is a no-op. Events are published in outbox order but may arrive out of order after retries; the history is ordered by version, not by arrival.
- A consumer retries while a dependency is unavailable (`APP_EVENTS__DELIVERY_ATTEMPTS`, exponential backoff from 1 s). Invalid payloads, conflicting events, unexpected handler errors and exhausted retries are stored in `event_quarantine` (body and reason) and acknowledged, so one bad message does not block the stream. Review the payload and reason before replaying it by hand.
- A failed publication is retried with backoff up to 300 s; after `APP_EVENTS__PUBLISH_ATTEMPTS` the row becomes `failed` and the relay stops trying. Watch `app_outbox_pending`, `app_outbox_failed` and `app_outbox_oldest_pending_seconds`, or query PostgreSQL:

  ```sql
  SELECT state, count(*), min(created_at) FROM outbox GROUP BY state;
  SELECT id, attempts, last_error FROM outbox WHERE state = 'failed' ORDER BY created_at;
  ```

  After fixing the cause, make a failed row pending again with fresh attempts:

  ```bash
  docker compose run --rm relay python -m app.bootstrap.workers retry-event EVENT_UUID
  ```

  The command exits with status 1 when no failed event has that ID.

## Switching the event transport

1. Pause API writes at the gateway and keep reads available.
2. Resolve failed outbox rows and wait until `app_outbox_pending` is zero.
3. Check that the old broker is drained: Kafka consumer lag is zero for every group, or the RabbitMQ queue has no ready and no unacknowledged messages. Review `event_quarantine`.
4. Stop the relay and the consumers, change `APP_EVENTS__TRANSPORT` (and `APP_EVENTS__RABBITMQ_URL` or `APP_EVENTS__KAFKA_BOOTSTRAP_SERVERS`), make sure the image has the transport's extra, and recreate the API and every event worker with the same configuration.
5. Check worker health, then resume writes. Keep the PostgreSQL and MongoDB volumes.

The Taskiq job transport (`APP_JOBS__TRANSPORT`) is independent: switch it after queued and running jobs have drained, recreating the API and the jobs worker together.

## Retention

Delivered outbox rows, quarantined messages and the MongoDB history are kept indefinitely. Set a retention policy for production, for example a scheduled `DELETE FROM outbox WHERE state = 'delivered' AND created_at < now() - interval '7 days'`, and archive or delete reviewed quarantine rows. Never delete `pending` or `failed` rows unless the events are intentionally dropped.
