import os
import re
import json
import glob
import threading
import subprocess

from flask import Flask, jsonify, render_template, request

app = Flask(__name__)

# ---- Static config (container-level, set via environment variables) ----
SAS3IRCU_BIN = os.environ.get("SAS3IRCU_BIN", "sas3ircu")
CONTROLLER_INDEX = os.environ.get("CONTROLLER_INDEX", "0")
SMARTCTL_BIN = os.environ.get("SMARTCTL_BIN", "smartctl")

# ---- Layout config (editable at runtime from the web UI, persisted to disk) ----
# Mount CONFIG_PATH's parent directory as a host path volume so this survives
# container rebuilds/restarts — see README.
CONFIG_PATH = os.environ.get("CONFIG_PATH", "/app/data/config.json")
DATA_DIR = os.path.dirname(CONFIG_PATH)
CERT_DIR = os.path.join(DATA_DIR, "certs")
CERT_PATH = os.path.join(CERT_DIR, "cert.pem")
KEY_PATH = os.path.join(CERT_DIR, "key.pem")

DEFAULT_CONFIG = {
    "cols": int(os.environ.get("BAY_COLS", "4")),
    "rows": int(os.environ.get("BAY_ROWS", "6")),
    # "ltr" (left-to-right) or "rtl" (right-to-left) — direction slot numbers
    # increase across a row
    "h_dir": "ltr",
    # Confirmed on VILLAS-NAS-01: this chassis is NOT a single uniform
    # top-to-bottom or bottom-to-top numbering scheme. Only the top 3 rows
    # (the currently-populated 12-bay section) have reversed row order —
    # slot 8-11 physically on top, then 4-7, then 0-3 at the bottom of that
    # block — while the lower 3 rows (unpopulated so far) run in normal
    # top-to-bottom order. flip_rows says how many rows, counting from the
    # top of the reading order, get internally mirrored; anything beyond
    # that stays in normal order. 0 = no flip anywhere, equal to `rows` =
    # the old whole-grid flip behaviour.
    "flip_rows": 3,
}


def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg = json.load(f)
            # backfill any missing keys with defaults (e.g. after an upgrade)
            return {**DEFAULT_CONFIG, **cfg}
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)


def save_config(cfg):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


# ---- TLS certificate handling ----

def generate_self_signed_cert():
    os.makedirs(CERT_DIR, exist_ok=True)
    cmd = (
        f"openssl req -x509 -newkey rsa:2048 -keyout {KEY_PATH} "
        f"-out {CERT_PATH} -days 825 -nodes -subj '/CN=bay-viewer'"
    )
    out, err, rc = run(cmd)
    if rc != 0:
        raise RuntimeError(f"openssl failed (rc={rc}): {err.strip() or out.strip()}")


def ensure_cert():
    if not (os.path.exists(CERT_PATH) and os.path.exists(KEY_PATH)):
        generate_self_signed_cert()


def cert_info():
    if not (os.path.exists(CERT_PATH) and os.path.exists(KEY_PATH)):
        return {"exists": False}
    out, err, rc = run(f"openssl x509 -in {CERT_PATH} -noout -enddate -subject -issuer")
    if rc != 0:
        return {"exists": True, "error": err.strip() or out.strip()}

    info = {"exists": True}
    for line in out.splitlines():
        if line.startswith("notAfter="):
            info["expires"] = line.split("=", 1)[1].strip()
        elif line.startswith("subject="):
            info["subject"] = line.split("=", 1)[1].strip()
        elif line.startswith("issuer="):
            info["issuer"] = line.split("=", 1)[1].strip()
    info["self_signed"] = info.get("subject") == info.get("issuer")
    return info


def restart_soon():
    """Exit the process after a short delay so the response can be sent first.
    Docker's `restart: unless-stopped` policy relaunches the container, which
    picks up the new/updated certificate on the next app.run() call."""
    def _exit():
        os._exit(0)
    threading.Timer(1.5, _exit).start()


DEVICE_BLOCK_RE = re.compile(
    r"Device is a Hard disk\s*(.*?)(?=Device is a Hard disk|Enclosure information|\Z)",
    re.DOTALL,
)

FIELD_RE = re.compile(r"^\s*([A-Za-z0-9()/# ]+?)\s*:\s*(.+?)\s*$", re.MULTILINE)


def run(cmd):
    """Run a shell command, return (stdout, stderr, returncode). Never raises."""
    try:
        result = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, timeout=20
        )
        return result.stdout, result.stderr, result.returncode
    except Exception as e:
        return "", str(e), 1


def parse_sas3ircu_display(raw):
    """Parse `sas3ircu <n> display` output into a list of drive dicts."""
    drives = []
    for block in DEVICE_BLOCK_RE.findall(raw):
        fields = {}
        for key, val in FIELD_RE.findall(block):
            fields[key.strip()] = val.strip()

        slot = fields.get("Slot #")
        if slot is None:
            continue

        drives.append({
            "enclosure": fields.get("Enclosure #"),
            "slot": int(slot),
            "sas_address": fields.get("SAS Address"),
            "state": fields.get("State"),
            "size": fields.get("Size (in MB)/(in sectors)"),
            "manufacturer": fields.get("Manufacturer"),
            "model": fields.get("Model Number"),
            "firmware": fields.get("Firmware Revision"),
            "serial": fields.get("Serial No"),
            "drive_type": fields.get("Drive Type"),
        })
    return drives


def get_drives():
    raw, err, rc = run(f"{SAS3IRCU_BIN} {CONTROLLER_INDEX} display")
    if rc != 0 or not raw:
        return [], f"sas3ircu failed (rc={rc}): {err.strip() or 'no output'}"
    drives = parse_sas3ircu_display(raw)
    if not drives:
        return [], "sas3ircu ran but no drives were parsed from its output"
    return drives, None


def find_device_for_serial(serial):
    """Resolve a drive serial to its /dev/sdX path via /dev/disk/by-id symlinks."""
    if not serial:
        return None
    for path in glob.glob("/dev/disk/by-id/*"):
        name = os.path.basename(path)
        if serial in name and "-part" not in name:
            try:
                return os.path.realpath(path)
            except OSError:
                continue
    return None


def humanize_bytes(n):
    for unit in ["B", "KB", "MB", "GB", "TB", "PB"]:
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} EB"


def get_smart_info(serial):
    device = find_device_for_serial(serial)
    if not device:
        return {"error": f"Could not resolve a /dev device for serial {serial}"}

    out, err, rc = run(f"{SMARTCTL_BIN} -H -A {device}")
    if not out:
        return {"error": f"smartctl failed (rc={rc}): {err.strip() or 'no output'}"}

    info = {"device": device}

    m = re.search(r"SMART overall-health self-assessment test result:\s*(\w+)", out)
    if m:
        info["health"] = m.group(1)

    m = re.search(r"^.*Power_On_Hours.*\s(\d+)\s*$", out, re.MULTILINE)
    if m:
        info["power_on_hours"] = int(m.group(1))

    # SATA SSDs/HDDs report LBAs written (1 LBA = 512 bytes) under this attribute
    m = re.search(r"^.*Total_LBAs_Written.*\s(\d+)\s*$", out, re.MULTILINE)
    if m:
        info["data_written"] = humanize_bytes(int(m.group(1)) * 512)

    if not info.get("health") and not info.get("power_on_hours"):
        info["error"] = "smartctl ran but no recognised attributes were found"

    return info


@app.route("/")
def index():
    cfg = load_config()
    return render_template("index.html", cols=cfg["cols"], rows=cfg["rows"])


@app.route("/api/config", methods=["GET"])
def api_config_get():
    return jsonify(load_config())


@app.route("/api/config", methods=["POST"])
def api_config_set():
    data = request.get_json(force=True, silent=True) or {}
    cfg = load_config()

    if "cols" in data:
        cfg["cols"] = max(1, min(20, int(data["cols"])))
    if "rows" in data:
        cfg["rows"] = max(1, min(20, int(data["rows"])))
    if "h_dir" in data and data["h_dir"] in ("ltr", "rtl"):
        cfg["h_dir"] = data["h_dir"]
    if "flip_rows" in data:
        cfg["flip_rows"] = max(0, min(cfg["rows"], int(data["flip_rows"])))

    save_config(cfg)
    return jsonify(cfg)


@app.route("/api/drives")
def api_drives():
    cfg = load_config()
    cols, rows = cfg["cols"], cfg["rows"]

    drives, error = get_drives()
    by_slot = {d["slot"]: d for d in drives}

    grid = []
    for slot in range(cols * rows):
        # "Reading order" position — how slot numbers increase by default
        # (0 top-left, incrementing across then down), independent of how
        # they're actually displayed.
        row_ro = slot // cols
        col_ro = slot % cols

        # Map reading-order position to actual display position per the
        # configured numbering direction.
        col = col_ro if cfg["h_dir"] == "ltr" else (cols - 1 - col_ro)

        flip_rows = cfg.get("flip_rows", 0)
        if row_ro < flip_rows:
            # Mirror only within this block of rows (a physically distinct,
            # reversed-numbering section) — rows beyond it stay untouched.
            row = (flip_rows - 1) - row_ro
        else:
            row = row_ro

        drive = by_slot.get(slot)
        grid.append({
            "slot": slot,
            "row": row,
            "col": col,
            "occupied": drive is not None,
            "drive": drive,
        })

    return jsonify({
        "grid": grid,
        "cols": cols,
        "rows": rows,
        "config": cfg,
        "error": error,
    })


@app.route("/api/locate/<int:slot>", methods=["POST"])
def api_locate(slot):
    action = request.json.get("action", "on") if request.is_json else "on"

    # Look up the drive's actual enclosure number from sas3ircu (usually 1,
    # but don't assume — read it from the current data for this slot).
    drives, error = get_drives()
    drive = next((d for d in drives if d["slot"] == slot), None)
    if not drive:
        return jsonify({
            "ok": False,
            "message": f"No drive currently reported in slot {slot} (bay may be empty).",
        }), 404

    enclosure = drive["enclosure"]
    sas_action = "ON" if action == "on" else "OFF"
    cmd = f"{SAS3IRCU_BIN} {CONTROLLER_INDEX} LOCATE {enclosure}:{slot} {sas_action}"
    out, err, rc = run(cmd)

    if rc != 0:
        return jsonify({
            "ok": False,
            "message": f"Command failed (rc={rc}): {err.strip() or out.strip()}",
            "command": cmd,
        }), 500

    return jsonify({
        "ok": True,
        "message": f"LED {'enabled' if action == 'on' else 'cleared'} for enclosure {enclosure} slot {slot}",
        "command": cmd,
    })


@app.route("/api/drive/<int:slot>/smart")
def api_drive_smart(slot):
    drives, error = get_drives()
    drive = next((d for d in drives if d["slot"] == slot), None)
    if not drive:
        return jsonify({"error": "No drive in this bay"}), 404
    return jsonify(get_smart_info(drive["serial"]))


@app.route("/api/cert/status")
def api_cert_status():
    return jsonify(cert_info())


@app.route("/api/cert/regenerate", methods=["POST"])
def api_cert_regenerate():
    try:
        for p in (CERT_PATH, KEY_PATH):
            if os.path.exists(p):
                os.remove(p)
        generate_self_signed_cert()
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 500

    restart_soon()
    return jsonify({
        "ok": True,
        "message": "New self-signed certificate generated. App is restarting to apply it — reload in a few seconds.",
    })


@app.route("/api/cert/upload", methods=["POST"])
def api_cert_upload():
    data = request.get_json(force=True, silent=True) or {}
    cert_pem = data.get("cert", "").strip()
    key_pem = data.get("key", "").strip()

    if "BEGIN CERTIFICATE" not in cert_pem:
        return jsonify({"ok": False, "message": "That doesn't look like a PEM certificate (missing BEGIN CERTIFICATE)."}), 400
    if "PRIVATE KEY" not in key_pem:
        return jsonify({"ok": False, "message": "That doesn't look like a PEM private key (missing BEGIN ... PRIVATE KEY)."}), 400

    try:
        os.makedirs(CERT_DIR, exist_ok=True)
        with open(CERT_PATH, "w") as f:
            f.write(cert_pem + "\n")
        with open(KEY_PATH, "w") as f:
            f.write(key_pem + "\n")
    except Exception as e:
        return jsonify({"ok": False, "message": str(e)}), 500

    restart_soon()
    return jsonify({
        "ok": True,
        "message": "Custom certificate uploaded. App is restarting to apply it — reload in a few seconds.",
    })


if __name__ == "__main__":
    ensure_cert()
    app.run(host="0.0.0.0", port=8080, ssl_context=(CERT_PATH, KEY_PATH))
