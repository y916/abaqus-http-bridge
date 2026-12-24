# Changelog

## 1.4.0 — 2026-12-24

Upgrade from the Abaqus 2027 review (2026-12). Verified on a live Abaqus 2027
GUI session (`D:\SIMULIA\EstProducts\2027`, kernel Python 3.14.4, `ABQcaeK.exe`
+ `ABQcaeG.exe`); the 2024 path is unchanged. The previous release, 1.3.5, was
only verified on Abaqus 2024.

### Security

- **Token is ON by default.** With `token` empty in `bridge_config.json`, a
  random token (`secrets.token_urlsafe(24)`) is generated on each start,
  published in `bridge.json` and required in `X-Bridge-Token` on every route
  except `/health` and `/ready`. Set `"auto_token": false` or
  `ABAQUS_HTTP_TOKEN=""` to disable — `/status` then reports
  `bridge.unauthenticated: true` and the startup banner says so.
- **Loopback guard** (`"guard": true`, default; active only when the bridge is
  bound to loopback): a non-loopback `Host`, an `Origin`/`Referer` from another
  origin, or a POST whose `Content-Type` is not `application/json` gets
  403/400. Closes the browser cross-site path (a `text/plain` form post needs no
  CORS preflight and could otherwise reach 127.0.0.1:49321; DNS rebinding shows
  up as a foreign Host).
- `/health` no longer reveals `pid`/`thread` to unauthenticated callers.
- Token comparison uses `hmac.compare_digest`.
- No wildcard CORS; `OPTIONS` answers JSON 405 instead of the stdlib HTML 501.

### Protocol / reliability

- Non-object JSON bodies (`[1,2]`), `Transfer-Encoding: chunked`,
  non-`application/json` POSTs, bad `?seq` — all 400 with a JSON error, no
  traceback.
- A `result` value that JSON cannot serialize (tuple dict keys, circular
  references) no longer becomes HTTP 500. The execution reports `ok: true` with
  `return_value: null`, `serialization_error` and a truncated
  `return_value_repr`.
- `/execute` returns `seq` and the server keeps the last `result_cache_size`
  (default 8) results: `GET /last` and `GET /result?seq=N` / `?id=<tag>` fetch
  them after a client-side timeout (the execution is still not interrupted).
- Paste-friendly: a common leading indent is stripped (`textwrap.dedent`) before
  compiling; line numbers are preserved.
- Pump tuning moved into config/env: `pump_interval_ms_active/idle/error`,
  `max_requests_per_tick`, `result_cache_size`.
- `README` corrected: `/health` answers *between* slices — while a kernel
  command runs, every later request waits (measured 2.65 s on a 3 s command).

### Abaqus 2027

- `/status`: `abaqus_version` now reads `abaqus.version` (`"2027"`) instead of
  the non-existent `session.version` (which made 1.3.5 report `"None"`); adds
  `abaqus_major_version`, `abaqus_minor_version`, `abaqus_update_version`,
  `mdb_version`, `odb_version`, `python_version`.
- `session.processUpdates` does not exist on 2024 or 2027 (absent from the 2027
  Scripting Reference): `_process_updates` is documented as an optional no-op
  hook; the GUI stays responsive because the FOX timer pumps one slice per tick.
- Pump calls the module (`abaqus_http_bridge.mcp_serve_slice(...)`) instead of
  `__main__.mcp_serve_slice(...)` and re-runs kernel bootstrap after a failure
  (max 3 attempts), so a cleared `__main__` or a re-run startup script no longer
  stops the bridge for the rest of the session. Menu names stay in `__main__`.
- `install.py` / `install.bat`: search every drive for `SIMULIA/EstProducts/*`
  and glob `SMApy\python3*` (2027 ships python3.14 on `D:` in the reviewed
  install; 2024 shipped python3.10 on `C:`). Under WSL, if no Windows profile is
  reachable the installer refuses instead of silently installing into the Linux
  home (`--allow-linux-home` overrides; `--plugins-dir` sets it explicitly).
- `bridge_config.json` / `DEFAULT_CONFIG` keep field-for-field parity.

### Client (`client/bridge_client.py`)

- Never routes loopback calls through `HTTP_PROXY`/`https_proxy`
  (`ProxyHandler({})`).
- Connection discovery: `--host/--port/--token/--state-file` > env > state file
  under `/mnt/*/Users/*` or `~` > `127.0.0.1:49321`; `health` works without a
  state file. A token is taken from the state file only when the endpoint
  matches it (same rule as the local skill client).
- New: `last`, `result --seq N` / `--id TAG`; `status` prints `python_version`,
  `abaqus_version` and a warning when the token is disabled; `401` messages say
  how to supply the token; timeouts point to `last`.
- `AbaqusBridge.last()` / `.result(seq, request_id)`; `execute()` result carries
  `seq`/`id`.

### Tests

- `tests/test_bridge_http.py` (13+ cases) and `tests/test_client_cli.py` (5
  cases): stdlib `unittest`, ephemeral loopback port, no Abaqus needed.

## 1.3.5

- Fixed pump error backoff (retry after cooldown instead of one-way disable).
- Stale state-file rejection by mtime.
