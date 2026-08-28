# Bay Viewer — drive bay visualiser for TrueNAS SCALE (non-iX hardware)

A small self-hosted app that shows a live grid of your drive bays (matching
your 24-bay chassis: 4 columns × 6 rows, numbered left-to-right, top-to-bottom),
coloured by drive state, with a "Locate" button per drive that lights the
physical bay LED.

This exists because TrueNAS's built-in **View Enclosure** screen is
Enterprise/iX-hardware-only and will never appear on your SAS3224 setup — see
prior discussion. This is a replacement, not an official feature.

## How it works

- Backend (`app.py`, Flask) runs `sas3ircu <n> display` to get slot/serial/
  model/state for every drive, parses it, and serves it as JSON.
- Frontend renders a grid of bays based on the current layout config (width,
  height, and numbering direction), all editable live from the **Edit layout**
  button top-right — no rebuild needed for a different chassis.
- Clicking a bay opens drive details plus **Locate** and **Stop locate**,
  both of which shell out to `sas3ircu <n> LOCATE <enclosure>:<slot> ON|OFF`.

  Note: this system has no exposed SES enclosure device under `/dev/bsg` (every
  target there reports back as a plain disk, not an enclosure) — the earlier
  `sg_ses`-based approach doesn't work on this hardware. `sas3ircu`'s own
  `LOCATE` command talks to the LSI firmware directly and works regardless,
  so that's what's used instead.

## Layout config (Edit layout button)

Click **Edit layout** top-right to set:
- **Width / Height** — number of bays across and down (1–20 each).
- **Numbering direction — across**: Left→Right (default) or Right→Left.
- **Flip numbering within first N rows** — see below. Not a simple
  whole-grid up/down toggle; it mirrors row order only within the first N
  rows (counting from the top of reading order), leaving anything beyond
  row N in normal order.

This chassis turned out not to have one uniform numbering direction: the
confirmed layout (verified pixel-for-pixel against a screenshot of the
actual case) is that only the top 3 rows — the 12-bay section currently
populated — have reversed row order (slot 8-11 physically topmost, then
4-7, then 0-3 at the bottom of that block), while the lower 3 rows
(currently empty) run in normal top-to-bottom order. That's exactly what
`flip_rows: 3` on a 6-row grid produces.

**Current default for VILLAS-NAS-01: 4 wide × 6 tall, flip_rows = 3.**
Verified to reproduce the confirmed layout exactly, slot by slot — this one
was checked against a real screenshot of the correct arrangement, not
inferred from a verbal description like the earlier (wrong) attempts.

If you ever wire up the lower 3 rows and they turn out to *also* be
reversed (rather than normal order as currently assumed), increase
flip_rows to 6 for a whole-grid flip; if only part of that lower section is
reversed, this model can't represent two independent flip points — say so
and it'll need extending further.

Slot numbers themselves always come straight from `sas3ircu` (they're
hardware-assigned, not something this app can change) — these settings only
control *where on screen* each slot number is drawn.

Settings save to `/app/data/config.json` inside the container. **This must
be on a persistent volume** (see `docker-compose.yml` — the `./data` mount)
or your layout resets to default every time the container rebuilds/restarts.
If deploying via the TrueNAS custom-app YAML rather than `docker-compose.yml`
directly, add an equivalent host path or ixVolume mount for `/app/data`.

## TLS

The app generates a self-signed certificate on first run and serves over
HTTPS. Your browser will show a certificate warning the first time you visit
— that's expected for self-signed certs; accept/proceed past it.

From the **Edit layout** panel, under **TLS certificate**, there's a
persistent warning that both actions below restart the app, plus a
confirmation prompt before either one actually fires:
- **Regenerate self-signed cert** — deletes the current cert/key and
  generates a fresh one (825-day validity).
- **Upload your own certificate** — pick a `.pem`/`.crt` and matching
  `.pem`/`.key` file.

Both cert files persist to `/app/data/certs/` — same persistent volume
requirement as the layout config above.

## Drive health data (in the slot detail popup)

Clicking an occupied bay now also fetches, on demand: **SMART overall
health** (PASSED/FAILED), **power-on hours**, and **data written** —
resolved by matching the drive's serial to its `/dev/sdX` path and running
`smartctl -H -A`. This only reads the drive's already-cached SMART data; it
never triggers a self-test (that would be `smartctl -t short/long`, which
this app deliberately does not call). Kept to these three fields
deliberately, so the popup doesn't turn into a wall of SMART attributes. If
a drive's serial doesn't resolve to a device or `smartctl` doesn't
recognise its attribute table, these fields are silently omitted rather
than showing an error in the popup.

## TrueNAS Dashboard widget — not currently possible

Checked this directly: TrueNAS's Dashboard widget editor (current stable
and the in-development 27 branch) only offers fixed categories — System,
Storage, Network. There's no "custom URL" or iframe widget type, and no
documented way to register one from an app. This has been an open community
ask since 2023 with no movement from iX — a native drive-bay display has
only ever shipped on specific iX-branded hardware, not as a widget API
third-party apps can hook into. Closest practical alternative: pin this
app's URL as a bookmark or browser tab alongside the TrueNAS UI. If iX ever
opens this up, it'd be worth revisiting.

## Known limitations — read before relying on this

1. **`sas3ircu` is proprietary Broadcom software.** It's not something this
   container can install itself. The container expects it bind-mounted in
   from the host (see `docker-compose.yml`). Find the host path first:
   ```
   which sas3ircu
   ```
   and adjust the volume mount to match exactly (confirmed as
   `/usr/local/bin/sas3ircu` on VILLAS-NAS-01).

2. **Slot numbers come straight from `sas3ircu display` and are passed
   straight back into `sas3ircu LOCATE`** — same tool, same numbering, so
   there's no cross-tool slot-mapping risk here (unlike the earlier
   `sg_ses` approach). Still worth confirming the physical bay layout you've
   configured (via Edit layout) actually matches your chassis, using Locate
   on one known drive.

3. **Needs privileged container + full `/dev` passthrough.** `sas3ircu`
   talks to the LSI driver via ioctl, which needs raw device access. This
   is a real, if small, increase in container attack surface versus a
   normal sandboxed app. Acceptable for a single-user homelab tool; don't
   expose this port outside your management VLAN.

## Deploying on TrueNAS SCALE

TrueNAS SCALE apps normally come from a catalog; this isn't catalog
software, so deploy it as a **Custom App** (Apps → Discover Apps → Custom
App → Install via YAML, or the "Launch Docker Image" flow depending on your
SCALE version).

Steps:

1. Copy this whole folder onto the NAS (e.g. via `scp` or a dataset shared
   over SMB), or build the image on a machine with access to this project
   and push it to a registry you can pull from on the NAS.

2. Confirm the sas3ircu path on the host:
   ```
   which sas3ircu
   ```

3. Adjust `docker-compose.yml` if the path differs, then either:
   - **Local build + compose** (if you have shell access and Docker Compose
     available outside the strictly-managed SCALE apps stack), or
   - **Translate the compose file into SCALE's Custom App form**: set the
     image, enable privileged mode, add the `/dev` device passthrough, add
     the `/usr/sbin/sas3ircu` host path mount, and set the environment
     variables shown above.

4. Set the port forward to whatever you want (default container port 8080).

   **Also add a volume for `/app/data`** — without it, layout settings
   (Edit layout) reset every time the app rebuilds/restarts. Add a host
   path or ixVolume mount to a persistent dataset, e.g.
   `/mnt/<pool>/apps/bay-viewer-data:/app/data`.

5. Once running, open `http://<nas-ip>:<port>/`, confirm the grid populates
   and matches your known slot/serial mapping from the earlier `sas3ircu 0
   display` output, then test Locate on one drive per limitation #2 above.

## Local testing (off the NAS, without real hardware)

You won't get real drive data without `sas3ircu` and actual SAS hardware
present, but you can confirm the app boots and serves the UI:

```
pip install -r requirements.txt
python app.py
```

It'll run, hit the API, get "sas3ircu failed" as the error message (expected,
since there's no controller here), and the grid will render all 24 bays as
empty. That confirms the plumbing works before you deploy to the NAS itself.
