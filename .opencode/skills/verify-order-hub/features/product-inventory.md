# Product inventory

Product inventory lets a caller browse and search the product catalog, read a product's live stock, create a new on-sale product, and adjust stock up or down. The endpoints are intentionally unauthenticated in this demo, so the important behavior is pagination, uniqueness, stock arithmetic, and validation rather than authorization.

## Sub-features

- `product-list-default` returns all products sorted by SKU with `page`, `size`, `total`, and `items`.
- `product-list-keyword` filters by SKU or name substring.
- `product-list-pagination` honors `page`/`size` and rejects `page < 1` or `size` outside `1..100` with HTTP `400`.
- `product-get-detail` returns a product by SKU with live stock.
- `product-get-not-found` returns HTTP `404` with code `PRODUCT_NOT_FOUND`.
- `product-create-happy` creates an `ON_SALE` product and returns HTTP `201`.
- `product-create-duplicate` returns HTTP `409` with code `PRODUCT_ALREADY_EXISTS`.
- `product-create-validation` rejects missing/blank fields and non-positive price with HTTP `400`.
- `product-adjust-up` increases stock by a positive delta.
- `product-adjust-down` decreases stock by a negative delta while stock is sufficient.
- `product-adjust-insufficient` returns HTTP `409` with code `INSUFFICIENT_STOCK` and leaves stock unchanged.
- `product-adjust-zero` returns the current product unchanged for `delta=0`.

## How to get to it (user POV)

- Send `GET /api/v1/products?keyword=&page=1&size=10` (no auth required).
- Send `GET /api/v1/products/{sku}` (no auth required).
- Send `POST /api/v1/products` with SKU, name, price in cents, and stock (no auth required).
- Send `PUT /api/v1/products/{sku}/stock` with `{"delta": <integer>}` (no auth required).

## Driving it with verify-ctl

Preconditions:

- `doctor` passes on a fresh `launch`.
- Seed products: `SKU-1001` stock `50`, `SKU-1002` stock `100`, `SKU-1003` stock `5`, `SKU-9999` stock `10` and `OFF_SALE`.
- `$CTL` points at `.opencode/skills/verify-order-hub/scripts/verify-ctl.py`.

- **List the catalog.** Run `python $CTL req --no-auth --expect-status 200 --save product-inventory/list.json GET "/api/v1/products?page=1&size=10"`. Response is HTTP `200`; `data.total` is at least `4`; items are sorted by `sku` ascending; the four seed SKUs are present.
- **Search by SKU.** Run `python $CTL req --no-auth --expect-status 200 --save product-inventory/search.json GET "/api/v1/products?keyword=SKU-1003&page=1&size=10"`. Response is HTTP `200`; `data.total` is `1`; the item is `SKU-1003` with stock `5`.
- **Read live stock.** Run `python $CTL req --no-auth --expect-status 200 --save product-inventory/get.json GET /api/v1/products/SKU-1001`. Response is HTTP `200`; `data.sku` is `SKU-1001`; `data.priceCents` is `49900`; `data.stock` is `50`; `data.status` is `ON_SALE`.
- **Reject an unknown SKU.** Run `python $CTL req --no-auth --expect-status 404 --save product-inventory/not-found.json GET /api/v1/products/SKU-NOT-EXIST`. Response is HTTP `404`, code `PRODUCT_NOT_FOUND`.
- **Create a verification product.** Run `python $CTL req --no-auth --expect-status 201 --save product-inventory/create.json POST /api/v1/products --field "sku=VERIFY-SKU-{run_id}" --field name=VerificationWidget --field priceCents=12345 --field stock=3`. Response is HTTP `201`; `data.sku` is `VERIFY-SKU-<run_id>`; `data.stock` is `3`; `data.status` is `ON_SALE`. The helper captures `{sku}`.
- **Confirm the new product.** Run `python $CTL req --no-auth --expect-status 200 --save product-inventory/get-created.json GET "/api/v1/products/{sku}"`. Response is HTTP `200` with the same SKU, name, price `12345`, and stock `3`.
- **Reject a duplicate SKU.** Run `python $CTL req --no-auth --expect-status 409 --save product-inventory/duplicate.json POST /api/v1/products --field "sku=VERIFY-SKU-{run_id}" --field name=Duplicate --field priceCents=100 --field stock=1`. Response is HTTP `409`, code `PRODUCT_ALREADY_EXISTS`; the original product is unchanged.
- **Increase stock.** Run `python $CTL req --no-auth --expect-status 200 --save product-inventory/adjust-up.json PUT "/api/v1/products/{sku}/stock" --field delta=5`. Response is HTTP `200`; `data.stock` is `8`.
- **Decrease stock.** Run `python $CTL req --no-auth --expect-status 200 --save product-inventory/adjust-down.json PUT "/api/v1/products/{sku}/stock" --field delta=-2`. Response is HTTP `200`; `data.stock` is `6`.
- **Zero delta is a no-op.** Run `python $CTL req --no-auth --expect-status 200 --save product-inventory/adjust-zero.json PUT "/api/v1/products/{sku}/stock" --field delta=0`. Response is HTTP `200`; `data.stock` remains `6`.
- **Reject an over-deduction.** Run `python $CTL req --no-auth --expect-status 409 --save product-inventory/adjust-insufficient.json PUT "/api/v1/products/{sku}/stock" --field delta=-100`. Response is HTTP `409`, code `INSUFFICIENT_STOCK`; a follow-up `GET /api/v1/products/{sku}` still shows stock `6`.
- **Reject an invalid price.** Run `python $CTL req --no-auth --expect-status 400 --save product-inventory/invalid-price.json POST /api/v1/products --field "sku=VERIFY-BAD-{run_id}" --field name=Bad --field priceCents=0 --field stock=1`. Response is HTTP `400`, code `PARAM_INVALID`; no row is created.
- **Reject a missing name.** Run `python $CTL req --no-auth --expect-status 400 --save product-inventory/missing-name.json POST /api/v1/products --field "sku=VERIFY-NONAME-{run_id}" --field priceCents=100 --field stock=1`. Response is HTTP `400`, code `PARAM_INVALID`; no row is created.
- **Reject invalid pagination.** Run `python $CTL req --no-auth --expect-status 400 --save product-inventory/page-zero.json GET "/api/v1/products?page=0&size=10"` and `python $CTL req --no-auth --expect-status 400 --save product-inventory/size-too-large.json GET "/api/v1/products?page=1&size=101"`. Both return HTTP `400`, code `PARAM_INVALID`.
- **Confirm committed state.** Run `python $CTL db-query "SELECT sku, name, price_cents, stock, status FROM t_product WHERE sku='{sku}';" --save product-inventory/db-check.txt`. The row matches name `VerificationWidget`, price `12345`, stock `6`, status `ON_SALE`.
- **Capture the log slice.** Run `python $CTL logs --app order --tail 160 --check-clean --save product-inventory/app-log-clean.txt`. The slice has no `ERROR`, `Exception`, or `Caused by:` lines.

## Gotchas

- Product endpoints are unauthenticated. Use `--no-auth`; adding a demo token is harmless but does not prove or exercise authorization.
- `sku` is unique. Reusing `VERIFY-SKU-<run_id>` after a successful create returns `409`; use a new run id for a clean create.
- Stock adjustment uses the same atomic `stock >= quantity AND status='ON_SALE'` guard as order deduction. A negative delta larger than current stock returns `409` and leaves stock unchanged.
- `delta=0` returns the current product without a database update.
- `priceCents` must be at least `1`; `stock` must be at least `0`. Both are validated before insert.
- `POST /api/v1/products` returns HTTP `201` with the `Result` envelope; assert on `data.sku` and `data.status`.
- There is no delete-product endpoint. Verification products remain in the run schema and disappear when cleanup drops it; do not try to delete them through SQL.
- List ordering is by `sku` ascending, not by creation time. A newly created `VERIFY-SKU-*` sorts after `SKU-*`; do not assume it is first.
- Keyword search uses SQL `LIKE` on SKU or name. A broad keyword returns multiple rows; assert exact totals only for a unique SKU.
- On PowerShell, quote `--field "sku=VERIFY-SKU-{run_id}"`; unquoted braces can be parsed as a script block.
