"""HA iPad Panel server (Python stdlib only).

Serves two pages that Safari 12 on the iPad mini 2 can run:
  /, /mia   Mia's room control page
  /energy   energy screenshot page (image from the renderer container)
and a small API that can only touch Mia's room entities in Home Assistant.
The HA token stays on the server (data/ha_token); the iPad never sees it.
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
HA_URL = os.environ.get("HA_URL", "http://192.168.10.10:8123").rstrip("/")
TOKEN_FILE = os.environ.get("HA_TOKEN_FILE", "/data/ha_token")
FAVS_FILE = os.environ.get("FAVS_FILE", "/data/music_favorites.json")
# The speaker's name in the Google Home app (Google Assistant plays music there by name).
GA_SPEAKER = os.environ.get("GA_SPEAKER_NAME", "Den speaker")
DEFAULT_FAVS = ["Disney songs", "Kids pop hits", "Calm piano"]
RENDERER_URL = os.environ.get("RENDERER_URL", "http://renderer:5000/")
PORT = int(os.environ.get("PORT", "8080"))
VERSION = "0.4.1"
LAST_SEEN = {}  # client IP -> (unix time, path) of its last request, for /health

LIGHTS = ["light.mia_sun_1", "light.mia_sun_2", "light.mia_sun_3"]
BOOLEANS = ["input_boolean.mia_sunrise_alarm", "input_boolean.mia_sunset"]
TIMES = ["input_datetime.mia_wake_time", "input_datetime.mia_weekend_wake_time", "input_datetime.mia_bedtime"]
SPEAKER = "media_player.den_speaker"
SCRIPTS = ["script.mia_sunrise_run", "script.mia_sunset_run"]
SOUNDS = {
    "nature": "media-source://radio_browser/4dad0ae3-720a-434e-b350-7186e4c5ea6f",  # MyNoise Pure Nature
    "sleep": "media-source://radio_browser/3f4be720-c996-439f-be3b-cce594ea2852",  # 0R Music for Sleep
}
MIN_PCT = 25      # Stephen's rule: a bulb is never on below 25%
ALL_ON_PCT = 60
START_VOL = 0.15
MAX_VOL = 0.25    # Stephen's rule: sound is never loud
VOL_STEP = 0.03


def token():
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip()
    except OSError:
        return ""


def ha(method, path, body=None):
    tok = token()
    if not tok:
        raise RuntimeError("no HA token yet (data/ha_token)")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(HA_URL + path, data=data, method=method, headers={
        "Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def call(domain, service, data):
    return ha("POST", "/api/services/%s/%s" % (domain, service), data)


def get_state(eid):
    return ha("GET", "/api/states/" + eid)


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def state():
    out = {"lights": [], "toggles": {}, "times": {}, "running": {}, "speaker": {}}
    for eid in LIGHTS:
        s = get_state(eid)
        b = s["attributes"].get("brightness")
        out["lights"].append({"id": eid, "name": s["attributes"].get("friendly_name", eid),
                              "on": s["state"] == "on",
                              "pct": int(round(b * 100 / 255.0)) if (b and s["state"] == "on") else 0,
                              "ok": s["state"] in ("on", "off")})
    for eid in BOOLEANS:
        out["toggles"][eid] = get_state(eid)["state"] == "on"
    for eid in TIMES:
        out["times"][eid] = get_state(eid)["state"][:5]
    for eid in SCRIPTS:
        out["running"][eid] = get_state(eid)["state"] == "on"
    s = get_state(SPEAKER)
    a = s["attributes"]
    out["v"] = VERSION
    out["favs"] = load_favs()
    out["speaker"] = {"state": s["state"], "vol": a.get("volume_level"),
                      "title": a.get("media_title") or a.get("media_artist") or ""}
    return out


def load_favs():
    try:
        with open(FAVS_FILE) as f:
            favs = json.load(f)
        return [str(x)[:60] for x in favs if str(x).strip()][:24]
    except (OSError, ValueError):
        return list(DEFAULT_FAVS)


def save_favs(favs):
    tmp = FAVS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(favs, f)
    os.replace(tmp, FAVS_FILE)


def clamp_volume_later():
    """Google Assistant picks its own volume; pull it back under the cap a few times."""
    def run():
        for wait in (4, 6, 10):
            time.sleep(wait)
            try:
                v = get_state(SPEAKER)["attributes"].get("volume_level")
                if v is not None and v > MAX_VOL + 0.005:
                    call("media_player", "volume_set", {"entity_id": SPEAKER, "volume_level": MAX_VOL})
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=run, daemon=True).start()


def clean_query(q):
    q = " ".join(str(q or "").replace("\n", " ").split())[:60]
    # Plain words only: this text is spoken to Google Assistant as a command.
    q = "".join(ch for ch in q if ch.isalnum() or ch in " '&-.,!")
    if not q:
        raise ValueError("type what to play")
    return q


def act(req):
    a = req.get("action")
    if a == "light":
        eid = req.get("id")
        if eid not in LIGHTS:
            raise ValueError("unknown light")
        pct = int(req.get("pct", 0))
        if pct <= 0:
            call("light", "turn_off", {"entity_id": eid})
        else:
            call("light", "turn_on", {"entity_id": eid, "brightness_pct": clamp(pct, MIN_PCT, 100)})
    elif a == "all_on":
        call("light", "turn_on", {"entity_id": LIGHTS, "brightness_pct": ALL_ON_PCT})
    elif a == "all_off":
        call("light", "turn_off", {"entity_id": LIGHTS})
    elif a == "toggle":
        eid = req.get("id")
        if eid not in BOOLEANS:
            raise ValueError("unknown switch")
        call("input_boolean", "turn_on" if req.get("on") else "turn_off", {"entity_id": eid})
    elif a == "time":
        eid = req.get("id")
        if eid not in TIMES:
            raise ValueError("unknown time")
        delta = clamp(int(req.get("delta", 0)), -120, 120)
        hh, mm = [int(x) for x in get_state(eid)["state"][:5].split(":")]
        m = (hh * 60 + mm + delta) % 1440
        call("input_datetime", "set_datetime", {"entity_id": eid, "time": "%02d:%02d:00" % (m // 60, m % 60)})
    elif a == "sound":
        url = SOUNDS.get(req.get("which"))
        if not url:
            raise ValueError("unknown sound")
        call("media_player", "volume_set", {"entity_id": SPEAKER, "volume_level": START_VOL})
        call("media_player", "play_media", {"entity_id": SPEAKER, "media_content_id": url,
                                            "media_content_type": "music"})
    elif a == "music":
        q = clean_query(req.get("q"))
        call("media_player", "volume_set", {"entity_id": SPEAKER, "volume_level": START_VOL})
        call("google_assistant_sdk", "send_text_command", {"command": "play %s on %s" % (q, GA_SPEAKER)})
        clamp_volume_later()
    elif a == "fav_add":
        q = clean_query(req.get("q"))
        favs = [f for f in load_favs() if f.lower() != q.lower()]
        save_favs((favs + [q])[-24:])
    elif a == "fav_remove":
        q = str(req.get("q") or "")
        save_favs([f for f in load_favs() if f != q])
    elif a == "stop":
        call("media_player", "media_stop", {"entity_id": SPEAKER})
    elif a == "volume":
        cur = get_state(SPEAKER)["attributes"].get("volume_level") or 0
        step = VOL_STEP if req.get("dir") == "up" else -VOL_STEP
        call("media_player", "volume_set", {"entity_id": SPEAKER,
                                            "volume_level": round(clamp(cur + step, 0.02, MAX_VOL), 2)})
    else:
        raise ValueError("unknown action")


def read_file(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return f.read()


class Handler(BaseHTTPRequestHandler):
    server_version = "ha-ipad-panel"

    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, code, obj):
        self.send(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):
        p = self.path.split("?", 1)[0]
        if p != "/health":
            # Behind Umbrel's app proxy, the real client address is in X-Forwarded-For.
            ip = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            pv = [x[3:] for x in q.split("&") if x.startswith("pv=")]
            LAST_SEEN[ip] = (time.time(), p + (" dimmed" if "dim=1" in q else "") + (" page " + pv[0][:10] if pv else ""))
        try:
            if p in ("/energy", "/energy/"):
                return self.send(200, read_file("index.html"), "text/html; charset=utf-8")
            if p in ("/", "/mia", "/mia/"):
                page = read_file("mia.html").replace(b"__PANEL_VERSION__", VERSION.encode())
                return self.send(200, page, "text/html; charset=utf-8")
            if p == "/api/mia/ping":
                return self.send_json(200, {"v": VERSION})
            if p in ("/image.png", "/energy/image.png"):
                with urllib.request.urlopen(RENDERER_URL, timeout=20) as r:
                    return self.send(200, r.read(), r.headers.get("Content-Type", "image/png"))
            if p == "/health":
                now = time.time()
                seen = {ip: {"ago_s": int(now - t), "path": path} for ip, (t, path) in LAST_SEEN.items()}
                return self.send_json(200, {"ok": True, "token": bool(token()), "version": VERSION, "clients": seen})
            if p == "/api/mia/state":
                return self.send_json(200, state())
        except Exception as e:  # noqa: BLE001
            return self.send_json(502, {"error": str(e)})
        self.send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path != "/api/mia/action":
            return self.send(404, b"not found", "text/plain")
        # A custom header forces a CORS preflight, which this server never approves,
        # so other web pages can't send actions through someone's browser.
        if self.headers.get("X-Mia-Panel") != "1":
            return self.send_json(403, {"error": "missing header"})
        try:
            n = min(int(self.headers.get("Content-Length", "0")), 4096)
            act(json.loads(self.rfile.read(n) or b"{}"))
            return self.send_json(200, {"ok": True})
        except (ValueError, TypeError) as e:
            return self.send_json(400, {"error": str(e)})
        except urllib.error.HTTPError as e:
            return self.send_json(502, {"error": "HA said %s" % e.code})
        except Exception as e:  # noqa: BLE001
            return self.send_json(502, {"error": str(e)})


if __name__ == "__main__":
    print("HA iPad Panel on :%d, HA %s, token %s" % (PORT, HA_URL, "present" if token() else "missing"))
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
