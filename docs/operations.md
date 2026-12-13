# Release operations

## Prepare an authorized release

Keep the assessment workspace private. Never push the working tree wholesale. Use a fresh source-only repository containing only the reviewed application, contract configuration, lock, container files, operator instructions and synthetic tests. Inspect the final tree and its history. Review the permanent exposure of displayed evidence, workbook contents and contract rules with the owner. A no-login link and a noindex hint do not provide confidentiality.

On the private operator machine, verify the source inventory first. Set PYTHONPATH to src, BARGE_SOURCE_DIR to the verified pack and put local Tesseract on PATH. Keep the pinned EIA response under private/snapshots. Use the locked Python environment.

```sh
mkdir -p private/M11
python tools/inventory.py "$BARGE_SOURCE_DIR" private/fixtures/manifest.json
streamlit run tools/seed.py --server.address=127.0.0.1 --server.port=8570 --server.headless=true
```

From another terminal with the same environment, run the following. The browser uses BARGE_SOURCE_DIR. The operator supplies the original inventory, EIA snapshot and authorized source files separately.

```sh
python tests/browser/seed.py
python tools/seed.py
python -m pytest -q
docker build -t barge-review .
docker save barge-review | python tools/audit_layers.py
```

Stop the seed service after verification. The independent pass must reproduce the browser bytes and emit a SHA-256 pin. Any code, policy, template, snapshot or input change requires a new verified pair. Inspect the display evidence for unrelated contact information on every new layout. Preserve the private source hashes. Never attach the bundle to a Git release, layer or static directory.

## Runtime

The free configuration uses one instance and sleeps after inactivity. Allow a cold start on the first visit. Check the current [Render Blueprint specification](https://render.com/docs/blueprint-spec) and [pricing](https://render.com/pricing) before applying render.yaml. Auto-deploy is disabled. Creation can start a billable deployment. Provision only after approval. Keep the image digest, immutable bundle version, separately trusted checksum, release revision, domain and deployment ID in a restricted release record.

| Setting | Operator action |
|---|---|
| BASELINE_URI | Use /etc/secrets/baseline.1.b64 and mount both baseline.1.b64 and baseline.2.b64 as Render secret files. The app joins the two parts and verifies the original SHA-256 before serving. Alternatively use a secret HTTPS location on the approved private artifact host or an absolute mounted path. Require a direct response. Never log signed links. Ensure access survives cold starts and rotate before expiry. |
| BASELINE_SHA256 | Pin the verified compressed bytes in the host secret settings independently of the artifact. |
| POLICY_VERSION | Use the matching contract version from the approved build. |
| STREAMLIT_BROWSER_SERVER_ADDRESS | Use the assigned host name only, without scheme or path. Use localhost when checking locally. |
| PORT | Host-assigned service port. Defaults to 8501 locally. |
| MAX_FILE_MB, MAX_BATCH_MB | Use 20 and 100. The application caps files at 50 per session, pages at 20 per PDF and raster size at 25 megapixels. |
| OCR_TIMEOUT_SECONDS, EIA_TIMEOUT_SECONDS, LOG_LEVEL | Defaults are 30, 6 and warning. The latter timeout covers each EIA read. |

Keep a single reviewer process behind TLS and allow WebSocket upgrades. Enforce upload limits at the edge and restrict outbound network access to the approved private artifact and official EIA hosts. Verify this on the selected host before launch. Application throttling covers upload callbacks, up to 30 per minute per process. It does not prevent traffic from reaching the host. One file extraction runs at a time. A busy worker can ask the visitor to retry. Session state and verified in-memory startup data need no persistent volume. Replace containers on deployment.

## Smoke test and incident response

Check /_stcore/health and use the private operator tool against the approved URL. Chrome and the matching trusted bundle must be present on the monitoring machine.

```sh
python tools/verify_release.py "$REVIEW_URL"
python tools/verify_release.py "$REVIEW_URL" --monitor
```

The first command also verifies the workbook and source trace. The second checks health, noindex and populated amounts from a fresh browser. Run Python with assertions enabled. The optional --benchmark flag is for loopback only. Use only an approved synthetic document for public upload checks. Confirm two independent sessions, restart recovery, source and workbook consistency, no private filenames in logs, and reviewer access to the approved source before distributing a URL.

After deployment approval, configure an independent runner to execute the monitor every five minutes. Alert the authorized owner on two consecutive failures. Review uptime, errors, memory, costs and artifact expiry daily. Retain timestamps and outcomes without recording invoices or query strings. Keep monitoring for at least 30 days from actual submission. Confirm the submission date and alert route before setting the end date.

If verification fails, keep the previous healthy release in service. Check the pinned URI, digest, contract version, English OCR and release revision. Never bypass a failed check. Restore the last known-good image and associated bundle, secret settings and policy together. Verify in a fresh process, run the full smoke test and check upload and export before rerouting traffic. If evidence exposure is suspected, restrict access immediately and notify the authorized owner before resuming.
