# E-commerce Synthetic Data Backend

A small FastAPI + PostgreSQL e-commerce backend that behaves like a real online store and
generates synthetic business data for a Databricks Lakehouse prototype:

* relational records (customers, products, orders, order items, payments) in PostgreSQL;
* domain events in a **transactional outbox** table;
* per-batch **local files** in a landing-zone layout ready to be uploaded to S3 later:
  CSV, JSONL events, structured `.log` files and `.txt` invoices.

All data is synthetic: no real card numbers, credentials or people. Emails use the reserved
`example.com/.org/.net` domains. S3 / Databricks integration is intentionally **not** part of this phase.

## Quick start

```bash
docker compose up --build -d      # build, migrate, seed the catalogue, start API + PostgreSQL
docker compose ps                 # both services should be "healthy"
```

* Swagger UI: <http://localhost:8000/docs>
* Health: <http://localhost:8000/health>
* PostgreSQL (host access): `localhost:5433`, user/password/db `ecommerce` (change in `.env`)

```bash
docker compose stop               # stop, keep data
docker compose start              # start again
docker compose down               # remove containers, keep the database volume
docker compose down -v            # remove containers AND the database volume
```

Startup sequence (`scripts/entrypoint.sh`): `alembic upgrade head` -> idempotent product seed ->
`uvicorn` (exec'd as PID 1, so `SIGTERM` triggers a graceful shutdown).

## Generate data

```bash
curl -X POST http://localhost:8000/api/v1/simulate/orders \
     -H 'Content-Type: application/json' \
     -d '{"count": 100, "seed": 42, "days_back": 30}'
```

| Field | Default | Meaning |
|---|---|---|
| `count` | required | Orders to generate (1 .. `MAX_SIMULATION_COUNT`, default 5000) |
| `seed` | random | Seed for the random choices; the response always returns the seed used |
| `days_back` | 30 | Order timestamps are spread over the last N days |

The response summarises the batch: customers, orders, order items, payments and events
generated, breakdowns by status/type, and the list of files written. The same thing from a shell:

```bash
docker compose exec api python -m scripts.simulate --count 200 --seed 7
```

Batches can be run repeatedly without restarting; each one gets its own `batch_id` and files.

### What a simulated order looks like

1. A customer is chosen: ~35% new sign-ups, otherwise a returning customer (biased towards a loyal core),
   always one who registered before the order time.
2. 1-5 products, weighted by category popularity; quantities depend on price (cheap items in multiples).
   Stock is reserved; if a product runs out it is restocked first (`product_restocked`).
3. 25% of orders get a 5-20% coupon; 18% GST is applied on the discounted subtotal.
4. Payment by UPI / cards / net banking / wallet with method-specific failure rates and reasons.
   Failed payments are retried ~55% of the time; orders that still fail are cancelled.
   ~3% of checkouts are abandoned and stay `pending`.
5. Paid orders are confirmed, then shipped (6-48 h) and delivered (1-6 days) - only steps whose time has
   already passed are applied, so recent orders are still `confirmed`/`shipped`. ~5% are cancelled by the
   customer and refunded.

Each order's events share one `correlation_id`.

## Generated files

```
data/generated/
├── structured/ecommerce/
│   ├── customers/      customers_<YYYYMMDDTHHMMSSZ>_<batch_id>.csv
│   ├── products/       products_<ts>_<batch_id>.csv
│   ├── orders/         orders_<ts>_<batch_id>.csv
│   ├── order_items/    order_items_<ts>_<batch_id>.csv
│   └── payments/       payments_<ts>_<batch_id>.csv
├── semi_structured/ecommerce/
│   ├── order_events/       order_events_<ts>_<batch_id>.jsonl
│   └── application_logs/   application_<ts>_<batch_id>.log
└── unstructured/ecommerce/
    └── invoices/       invoice_<invoice_no>_<ts>_<batch_id>.txt
```

* Files contain only the records of that batch; every CSV row carries `batch_id`.
* Products are catalogue data and are exported once, in the first batch after they were created.
* Files are created exclusively (`O_EXCL`), so an existing file is never overwritten; a failed export removes its partial files. Consume a batch once `/stats` (or the API response) shows it `completed`.
* Empty datasets produce no file (e.g. no `products_*.csv` when the catalogue did not change).
* Invoices are produced for orders with a successful (or later refunded) payment.
* Timestamps are ISO-8601 UTC (`...Z`); money values are plain decimals with 2 places.

Example event line (`order_events/*.jsonl`):

```json
{"event_id":"…","event_type":"payment_failed","schema_version":"1.0","aggregate_type":"payment",
 "entity_id":"…","event_timestamp":"2026-10-21T08:14:03.512Z","correlation_id":"…","batch_id":"3f9a1c2b4d5e",
 "sequence_no":118,"payload":{"order_id":"…","payment_method":"credit_card","failure_reason":"card_declined",…}}
```

Event types: `customer_created`, `product_created`, `product_restocked`, `order_created`,
`order_confirmed`, `order_shipped`, `order_delivered`, `order_cancelled`, `payment_succeeded`,
`payment_failed`, `payment_refunded`.

Example log line (`application_logs/*.log`, also what the container prints to stdout):

```json
{"timestamp":"2026-11-09T10:15:31.207Z","level":"WARNING","logger":"app.services.payments",
 "message":"payment failed","request_id":"…","correlation_id":"…","batch_id":"3f9a1c2b4d5e",
 "event_type":"payment_failed","entity_id":"…","order_id":"…","payment_method":"upi",
 "amount":"2124.00","failure_reason":"transaction_timeout"}
```

Log `timestamp` is wall-clock time; business times are in the data/events. Logs never include emails,
phone numbers or other contact details.

## API

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Health (checks the database) |
| POST / GET | `/api/v1/customers` | Create / list (`country`, `city`, `email`, `batch_id`) |
| POST / GET | `/api/v1/products` | Create / list (`category`, `min_price`, `max_price`, `in_stock`, `search`) |
| POST / GET | `/api/v1/orders` | Create / list (`status`, `customer_id`, `batch_id`, `from_ts`, `to_ts`) |
| GET | `/api/v1/orders/{id}` | Order with items, payments and customer |
| POST | `/api/v1/payments` | Simulate a payment for a pending order (`outcome`: success/failure/random) |
| POST | `/api/v1/simulate/orders` | Generate a synthetic batch and export it |
| GET | `/api/v1/stats` | Counts, status breakdowns, revenue, recent batches |

All list endpoints take `limit` (1-200, default 50) and `offset`, and return
`{"items": [...], "total": n, "limit": l, "offset": o}`. Errors return
`{"error": {"code": "...", "message": "..."}, "request_id": "..."}`. Send `X-Request-ID` to set the
request id yourself; it is echoed back and used as the correlation id of API-created events.

```bash
# create a customer
curl -X POST localhost:8000/api/v1/customers -H 'Content-Type: application/json' \
  -d '{"first_name":"Ananya","last_name":"Iyer","email":"ananya.iyer@example.com","phone":"+919876543210","city":"Bengaluru"}'

# list products in a category
curl 'localhost:8000/api/v1/products?category=Books&limit=10'

# create an order (ids from the calls above)
curl -X POST localhost:8000/api/v1/orders -H 'Content-Type: application/json' \
  -d '{"customer_id":"<customer_id>","items":[{"product_id":"<product_id>","quantity":2}],"discount_amount":"100.00"}'

# pay for it
curl -X POST localhost:8000/api/v1/payments -H 'Content-Type: application/json' \
  -d '{"order_id":"<order_id>","payment_method":"upi","outcome":"success"}'

curl localhost:8000/api/v1/orders/<order_id>
curl localhost:8000/api/v1/stats
```

## Tests

The suite runs inside the API container against a separate `ecommerce_test` database (created on
first PostgreSQL start) and a temporary output directory, so it never touches application data:

```bash
docker compose exec api pytest -v
```

It covers the API endpoints and validation, transactional outbox behaviour, payment success/failure,
and the full flow: seed -> simulate -> verify relational integrity -> verify CSV/JSONL/LOG/TXT
contents -> second batch does not overwrite the first -> seeds are reproducible.

## Project layout

```
app/
├── main.py           FastAPI app, middleware, routers
├── api/              HTTP layer: routes, request-id middleware, error mapping
├── core/             settings, JSON logging, errors, helpers
├── database/         SQLAlchemy base + session
├── models/           ORM models (incl. outbox_events, simulation_batches) and enums
├── schemas/          Pydantic request/response models
├── services/         business logic: customers, products, orders, payments, simulation, export, stats
├── generators/       synthetic data: catalogue, names/cities, seeded behaviour model
└── exporters/        local file writer + invoice renderer (no DB/API dependencies)
migrations/           Alembic migrations
scripts/              entrypoint, seed_products, simulate CLI, db-init SQL
tests/                pytest suite
data/generated/       output landing zone (mounted into the container)
```

## S3 export (landing zone for the Databricks lakehouse)

```
api (no AWS access) ──batch──> data/generated/* + export_files manifest (Postgres, same transaction)
s3-exporter (profile "s3", only holder of AWS credentials)
  ├─ every 5 min: batches records created through individual API calls (api_activity batch)
  └─ every 10 s : uploads due manifest rows → s3://syeddemodataset/<prefix>/ecom-backend-*
                  → existing file-arrival trigger → existing pipeline (+ new ecom_backend_* tables)
```

**Object keys** are flat at the root of the existing prefixes, because the pipeline matches file
*names* (`pathGlobFilter` and the `source_registry` `LIKE` patterns):

| Data | S3 key |
|---|---|
| customers / products / orders / order items / payments | `structured/ecom-backend-{customers,products,orders,order-items,payments}-<ts>-<batch>.csv` |
| order & payment events | `semi_structured/ecom-backend-order-events-<ts>-<batch>.jsonl` |
| application logs (existing generic `*.log` flow) | `semi_structured/ecom-backend-app-logs-<ts>-<batch>.log` |
| invoices | `unstructured/ecom-backend-invoice-<ts>-<batch>-<invoice_no>.txt` |

`mal/` is never written. Keys are validated in code (`app/exporters/landing_zone.py`).

**Guarantees.** Only files recorded in `export_files` are uploaded (batches exported before the
manifest existed, or while `S3_EXPORT_ENABLED=false`, never are). Uploads use `If-None-Match: *`,
so nothing is ever overwritten (the bucket has no versioning). If an identical object already
exists (crash between upload and bookkeeping) the row is marked uploaded; a *different* object
fails the row. Local files are re-hashed before upload. Errors retry with exponential backoff
(30 s doubling to 30 min, 8 attempts), then the row becomes `failed` (see `/api/v1/stats`).

**Manifest statuses:** `pending` → `uploaded`, or `failed` (re-queue with `scripts.s3_requeue`),
or `excluded` (exported while S3 export was disabled).

### Operating it

First upload: follow [docs/first-upload-runbook.md](docs/first-upload-runbook.md).

```bash
# one-off cut-over (already done on 2026-11-09: 48 exclusions + catalogue snapshot)
docker compose exec api python -m scripts.s3_baseline_exclusions          # dry run, then --apply
docker compose exec api python -m scripts.s3_catalog_snapshot             # needs S3_EXPORT_ENABLED=true

# .env (git-ignored):  S3_EXPORT_ENABLED=true   S3_DRY_RUN=true|false
# .env.s3 (git-ignored, copy .env.s3.example): access key of the uploading IAM identity (user `syed`)
docker compose --profile s3 up -d                  # start/restart the worker
docker compose logs -f s3-exporter                 # "dry run: would upload ..." / "file uploaded"
docker compose exec api python -m scripts.s3_requeue --status failed [--apply]
docker compose --profile s3 stop s3-exporter       # pause uploads (manifest keeps the queue)
```

The worker logs the IAM principal it runs as (and refuses any listed in the optional
`S3_DENIED_PRINCIPAL_ARNS`). Uploads run as the existing IAM user `syed`, which already has
`s3:PutObject`/`s3:GetObject` (via `AmazonS3FullAccess` and `AdministratorAccess`), so no IAM change is
needed. Because that identity is broad, the prefix restriction is enforced by the uploader itself:
it only ever calls PutObject (with `If-None-Match: *`, never overwriting) and HeadObject, only for keys
that pass `validate_key` (`structured/`, `semi_structured/`, `unstructured/` + `ecom-backend-*`; never
`mal/`), and never deletes. `deploy/iam/s3-uploader-policy.json` documents the minimum permissions
the uploader needs (bucket uses SSE-S3, so no KMS).

Databricks additions (drafts, not deployed): `databricks/transformations/ecom_backend_pipeline.py`
(new `ecom_backend_*` Bronze/Silver/Gold tables in a separate file) and
`databricks/source_registry_ecom_backend.sql` (new registry rows).

**Validating the Databricks drafts locally** (real Apache Spark 4 in a throwaway container; runs the
draft and a verbatim copy of the existing inventory + generic-log code against real backend files,
and reconciles the results with PostgreSQL figures in `databricks/validation/out/expected.json`):

```bash
docker build -t ecom-lakehouse-validation:local databricks/validation
docker run --rm -v "$PWD:/work" ecom-lakehouse-validation:local   python databricks/validation/run_validation.py /work/databricks/validation/out/input <batch_id> ...
```

## Design notes and limitations

* **One batch = one DB transaction.** All records and events of a simulation commit atomically; files
  are written only after the commit. If export fails the batch is marked `export_failed` and partial
  files are removed. Product rows are locked during a batch, so concurrent order writes wait for it.
* **Outbox relay.** Exporting a batch marks its events `published_at`. Records and events created by the
  plain CRUD endpoints are exported by the s3-exporter's api_activity batches (when S3 export is enabled).
* **Reproducibility.** A seed reproduces the simulated decisions (customers vs. repeat buyers,
  baskets, quantities, discounts, payment outcomes, lifecycle) for the same starting database state.
  IDs, emails and transaction references are always unique, and timestamps are relative to "now".
* Synchronous simulation: large batches (thousands of orders) block the request for tens of seconds.
* Payments are a simulated gateway; there is no PCI data. There is no authentication on the API.
