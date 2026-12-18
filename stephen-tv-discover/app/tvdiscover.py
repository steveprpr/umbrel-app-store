#!/usr/bin/env python3
"""TV Discover: a small web app for finding current TV shows.

Data comes from Seerr's API (Seerr already has TMDB access), so no extra accounts are needed.
Shows what's trending and popular, lets you filter (genre, network, streaming service, years,
rating, airing status), finds shows similar to ones you name or describe, marks what's already
in the library or requested, and sends one-click requests through Seerr (which adds them to Sonarr).

Standard library only. The page (HTML/JS) is in page.html next to this script, or embedded below
when served from a single downloaded file.
"""
import datetime as dt
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "0.3.9"
PORT = int(os.environ.get("PORT", "8080"))
SEERR_URL = os.environ.get("SEERR_URL", "http://jellyseerr_server_1:5055").rstrip("/")
SEERR_SETTINGS = os.environ.get("SEERR_SETTINGS", "/keys/seerr/settings.json")
SEERR_PUBLIC_URL = os.environ.get("SEERR_PUBLIC_URL", "http://seerr").rstrip("/")
REGION = os.environ.get("WATCH_REGION", "US")
CACHE_TTL = int(os.environ.get("CACHE_TTL", "900"))

# TMDB network ids for the network filter. Names and logos are looked up through Seerr at runtime;
# ids it doesn't know are dropped.
NETWORKS = {
    "netflix": 213, "hbo": 49, "max": 3186, "apple": 2552, "disney": 2739, "hulu": 453,
    "prime": 1024, "fx": 88, "amc": 174, "peacock": 3353, "paramount": 4330, "showtime": 67,
    "starz": 318, "nbc": 6, "cbs": 16, "abc": 2, "fox": 19, "bbc": 4,
    "history": 65, "discovery": 64, "natgeo": 43, "ae": 129, "tlc": 84, "hgtv": 210,
    "bravo": 74, "usa": 30, "tnt": 41, "tbs": 68, "comedycentral": 47, "adultswim": 80, "cartoon": 56,
    "nick": 13, "mtv": 33, "syfy": 77, "lifetime": 34, "freeform": 1267, "cw": 71, "pbs": 14,
    "animalplanet": 91, "amcplus": 4661, "mgmplus": 922, "crunchyroll": 1112, "youtube": 1436,
    "acorn": 2697, "hallmark": 384, "discoveryplus": 4353, "food": 143,
}
NETWORK_WORDS = {
    "netflix": "netflix", "hbo": "hbo", "max": "max", "apple": "apple", "apple tv": "apple",
    "apple tv+": "apple", "disney": "disney", "disney+": "disney", "hulu": "hulu", "prime": "prime",
    "amazon": "prime", "prime video": "prime", "fx": "fx", "amc": "amc", "peacock": "peacock",
    "paramount": "paramount", "paramount+": "paramount", "showtime": "showtime", "starz": "starz",
    "nbc": "nbc", "cbs": "cbs", "abc": "abc", "fox": "fox", "bbc": "bbc",
    "history channel": "history", "discovery channel": "discovery",
    "national geographic": "natgeo", "nat geo": "natgeo", "a&e": "ae", "tlc": "tlc", "hgtv": "hgtv",
    "bravo tv": "bravo", "usa network": "usa", "tnt": "tnt", "tbs": "tbs",
    "comedy central": "comedycentral", "adult swim": "adultswim", "cartoon network": "cartoon",
    "nickelodeon": "nick", "mtv": "mtv", "syfy": "syfy", "lifetime channel": "lifetime",
    "the cw": "cw", "pbs": "pbs", "animal planet": "animalplanet",
    "amc+": "amcplus", "amc plus": "amcplus", "mgm+": "mgmplus", "mgm plus": "mgmplus", "epix": "mgmplus",
    "crunchyroll": "crunchyroll", "youtube premium": "youtube", "youtube red": "youtube", "acorn tv": "acorn",
    "hallmark": "hallmark", "food network": "food", "discovery+": "discoveryplus", "discovery plus": "discoveryplus",
    "hbo max": "max", "prime video": "prime", "amazon prime": "prime", "disney plus": "disney",
    "paramount plus": "paramount", "apple tv plus": "apple", "peacock tv": "peacock",
}
# Extra names that only count when they are the whole search ("history", "history shows"), since as a
# word in a description they usually mean the topic, not the channel.
NETWORK_SEARCH_ONLY = {"history": "history", "food": "food", "a and e": "ae", "a&e network": "ae", "cw": "cw", "usa": "usa",
                       "nat geo wild": "natgeo", "discovery": "discovery", "bravo": "bravo",
                       "lifetime": "lifetime", "freeform": "freeform", "nick": "nick", "sci fi": "syfy", "scifi": "syfy"}

# Words in a description -> TMDB TV genre ids.
GENRE_WORDS = {
    35: ["comedy", "comedies", "funny", "sitcom", "sitcoms", "hilarious", "laugh", "comedic", "humor", "humour"],
    80: ["crime", "detective", "detectives", "cop", "cops", "police", "heist", "mob", "mafia", "gangster", "murder", "murders"],
    9648: ["mystery", "mysteries", "whodunit", "whodunnit", "puzzle"],
    10765: ["sci-fi", "scifi", "science-fiction", "fantasy", "space", "aliens", "alien", "dragons", "magic",
            "superhero", "superheroes", "dystopian", "dystopia", "time-travel", "supernatural"],
    18: ["drama", "dramas", "dramatic", "prestige"],
    10759: ["action", "adventure", "adventures", "spy", "spies", "thriller", "thrillers"],
    16: ["animated", "animation", "cartoon", "cartoons", "anime"],
    99: ["documentary", "documentaries", "docuseries", "docu-series"],
    10764: ["reality", "competition", "cooking"],
    10768: ["war", "political", "politics"],
    37: ["western", "westerns", "cowboy", "cowboys"],
    10751: ["family", "family-friendly"],
    10762: ["kids", "children"],
}
GENRE_OF_WORD = {w: g for g, ws in GENRE_WORDS.items() for w in ws}

STOPWORDS = set("""a an the and or but of to in on at for with without about from by into over under i i'm im me my
we our you your it its it's is are was were be been being this that these those some any something anything
show shows series tv television watch watching watched like likes liked love loved loves enjoy enjoyed enjoying
want wanted looking look find recommend recommendations suggest suggestions similar such as more less really
very lot lots kind kinds sort type types stuff things thing good great best new recent current latest older old
classic currently right now this year years season seasons episode episodes not no dont don't something
fan fans also too maybe ideally preferably please give find me based well-made made smart clever interesting
nothing long last past few two three four five lately enough just mostly kinda pretty quite bit little
binge-worthy watchable addictive entertaining""".split())
MOOD_TERMS = {"light": "feel-good", "lighthearted": "feel-good", "light-hearted": "feel-good", "feel-good": "feel-good",
              "cozy": "feel-good", "cosy": "feel-good", "wholesome": "feel-good", "uplifting": "feel-good",
              "heartwarming": "feel-good", "dark": "dark", "gritty": "gritty", "twisty": "plot twist",
              "twist": "plot twist", "twists": "plot twist", "slow-burn": "slow burn"}

CURRENT_WORDS = {"new", "recent", "current", "currently", "latest", "now", "fresh", "airing"}
OLDER_WORDS = {"classic", "classics", "old", "older", "retro", "vintage", "nostalgic", "nostalgia"}
ACCLAIM_WORDS = {"acclaimed", "award-winning", "highly-rated", "top-rated", "best", "great", "critically"}
SHORT_WORDS = {"miniseries", "mini-series", "limited", "short", "binge", "bingeable", "one-season"}

_cache = {}
_cache_lock = threading.Lock()
_api_key = {"value": None, "mtime": None}


# ---------------------------------------------------------------- Seerr access

class SeerrError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def api_key():
    try:
        mtime = os.path.getmtime(SEERR_SETTINGS)
    except OSError:
        raise SeerrError(503, f"Seerr settings not found at {SEERR_SETTINGS}")
    if _api_key["mtime"] != mtime:
        with open(SEERR_SETTINGS) as f:
            _api_key["value"] = json.load(f)["main"]["apiKey"]
        _api_key["mtime"] = mtime
    return _api_key["value"]


def seerr(method, path, params=None, body=None, ttl=CACHE_TTL):
    """Call Seerr's API. GETs are cached for ttl seconds."""
    if params:
        params = {k: v for k, v in params.items() if v not in (None, "")}
        # Seerr rejects "+" for spaces and other reserved characters, so percent-encode everything.
        path = path + "?" + urllib.parse.urlencode(params, quote_via=lambda v, *a, **k: urllib.parse.quote(v, safe=""))
    key = path
    if method == "GET" and ttl:
        with _cache_lock:
            hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(SEERR_URL + "/api/v1" + path, data=data, method=method)
    req.add_header("X-Api-Key", api_key())
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors="replace")[:500]
        try:
            msg = json.loads(msg).get("message", msg)
        except Exception:
            pass
        raise SeerrError(e.code, f"Seerr {e.code}: {msg}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise SeerrError(502, f"Can't reach Seerr at {SEERR_URL}: {e}")
    out = json.loads(raw) if raw else {}
    if method == "GET" and ttl:
        with _cache_lock:
            if len(_cache) > 3000:
                _cache.clear()
            _cache[key] = (time.time() + ttl, out)
    return out


def safe(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception as e:  # noqa: BLE001 - one failed row shouldn't break a page
        print(f"warn: {fn.__name__}{a}: {e}", flush=True)
        return None


# ---------------------------------------------------------------- shaping results

STATUS_LABEL = {2: "Requested", 3: "Requested", 4: "Partly in library", 5: "In library",
                6: "Blocklisted", 7: "Deleted"}


def card(r, why=None, kind=None):
    mi = r.get("mediaInfo") or {}
    status = mi.get("status") or 0
    if status == 7:
        status = 0  # deleted from the library: requestable again
    kind = kind or ("movie" if (r.get("mediaType") == "movie" or ("title" in r and "name" not in r)) else "tv")
    date = (r.get("releaseDate") if kind == "movie" else r.get("firstAirDate")) or ""
    return {
        "id": r.get("id"),
        "kind": kind,
        "name": r.get("title") or r.get("name") or r.get("originalTitle") or r.get("originalName") or "?",
        "year": date[:4],
        "firstAirDate": date,
        "overview": r.get("overview") or "",
        "poster": r.get("posterPath"),
        "backdrop": r.get("backdropPath"),
        "rating": round(r.get("voteAverage") or 0, 1),
        "votes": r.get("voteCount") or 0,
        "popularity": r.get("popularity") or 0,
        "genreIds": r.get("genreIds") or [],
        "lang": r.get("originalLanguage") or "",
        "status": status,
        "statusLabel": STATUS_LABEL.get(status, ""),
        "why": why or "",
    }


def tv_only(results):
    return [r for r in (results or []) if (r.get("mediaType") or "tv") == "tv"]


def cards(results, why=None, hide_library=False, exclude=()):
    out, seen = [], set(exclude)
    for r in tv_only(results):
        c = card(r, why)
        if c["id"] in seen or not c["poster"]:
            continue
        if hide_library and c["status"] in (2, 3, 4, 5):
            continue
        seen.add(c["id"])
        out.append(c)
    return out


def movie_cards(results, why=None, hide_library=False, exclude=()):
    out, seen = [], set(exclude)
    for r in results or []:
        if (r.get("mediaType") or "movie") != "movie":
            continue
        c = card(r, why, "movie")
        if c["id"] in seen or not c["poster"]:
            continue
        if hide_library and c["status"] in (2, 3, 4, 5):
            continue
        seen.add(c["id"])
        out.append(c)
    return out


def iso(d):
    return d.strftime("%Y-%m-%d")


# ---------------------------------------------------------------- freshness (newer and still-airing shows first)

def air_info(tid):
    """(last episode air date, next episode air date) for a show, from Seerr's details (cached 12 h)."""
    d = safe(seerr, "GET", f"/tv/{tid}", ttl=12 * 3600) or {}
    nxt = (d.get("nextEpisodeToAir") or {}).get("airDate")
    last = (d.get("lastEpisodeToAir") or {}).get("airDate") or d.get("lastAirDate")
    return last or "", nxt or ""


def air_infos(results, limit=60):
    ids = [r.get("id") for r in results[:limit] if r.get("id")]
    with ThreadPoolExecutor(8) as ex:
        return dict(zip(ids, ex.map(air_info, ids)))


def _days_ago(datestr, today):
    try:
        return (today - dt.date.fromisoformat(datestr[:10])).days
    except (TypeError, ValueError):
        return None


def freshness(r, info=None, today=None):
    """1.0 for a show that's airing now or premiered recently, down to 0.2 for one last seen a decade ago."""
    today = today or dt.date.today()
    last, nxt = info or ("", "")
    if nxt:
        return 1.0
    ages = [a for a in (_days_ago(last, today), _days_ago(r.get("firstAirDate") or "", today)) if a is not None]
    if not ages:
        return 0.5
    age = min(ages)
    if age < 0 or age <= 200:
        return 1.0
    if age <= 400:
        return 0.85
    if age <= 3 * 365:
        return 0.6
    if age <= 6 * 365:
        return 0.4
    if age <= 10 * 365:
        return 0.28
    return 0.2


def airing_note(info, today=None):
    today = today or dt.date.today()
    last, nxt = info or ("", "")
    if nxt:
        try:
            return "Next episode " + dt.date.fromisoformat(nxt[:10]).strftime("%b %-d")
        except ValueError:
            return "New episodes coming"
    a = _days_ago(last, today)
    if a is not None and 0 <= a <= 45:
        return "New episode " + dt.date.fromisoformat(last[:10]).strftime("%b %-d")
    return ""


def is_current(r, info, today):
    """Airing now: an episode scheduled, one in the last ~13 months, or premiered within 2 years / upcoming."""
    last, nxt = info or ("", "")
    if nxt:
        return True
    a = _days_ago(last, today)
    if a is not None and a <= 400:
        return True
    f = _days_ago(r.get("firstAirDate") or "", today)
    return f is not None and f <= 730


def newness(first, today):
    """How new a series (or movie) is, by its premiere date: 1.0 this year, halving every 2 years (floor 0.03)."""
    a = _days_ago(first or "", today)
    if a is None:
        return 0.3
    return max(0.03, 0.5 ** (max(a - 180, 0) / 730))


def activity(info, today):
    """How recently a show had (or will have) an episode: 1.0 within two weeks, down to 0 when none in 13 months."""
    last, nxt = info or ("", "")
    ages = [abs(a) for a in (_days_ago(last, today), _days_ago(nxt, today)) if a is not None]
    if not ages:
        return 0.0
    a = min(ages)
    for limit, val in ((14, 1.0), (45, 0.9), (120, 0.7), (400, 0.5)):
        if a <= limit:
            return val
    return 0.0


def recency(r, info=None, today=None, date_key="firstAirDate"):
    """Newest first as a rule: the premiere date decides; a new or upcoming episode only adds a small nudge."""
    today = today or dt.date.today()
    return newness(r.get(date_key), today) + 0.1 * activity(info, today)


def smart_rank(results, infos=None, today=None, date_key="firstAirDate"):
    """'Newest & popular': sort by newness (weighted strongly) times log-scaled popularity."""
    today = today or dt.date.today()
    infos = infos or {}
    top = max([math.log1p(r.get("popularity") or 0) for r in results] or [1]) or 1
    def score(r):
        return recency(r, infos.get(r.get("id")), today, date_key) ** 2 * (math.log1p(r.get("popularity") or 0) / top)
    return sorted(results, key=lambda r: -score(r))


def current_discover(params, page, hide=False):
    """Shows that are on now: still-running series plus new ones, checked against their last/next episode
    dates (TMDB's 'Returning Series' status alone includes shows that haven't aired in years)."""
    today = dt.date.today()
    params = {**params}
    if params.get("sortBy") in (None, "", "smart"):
        params["sortBy"] = "popularity.desc"
        want = "smart"
    else:
        want = params["sortBy"]
    pa = {**params, "page": page, "status": params.get("status") or "0"}
    pb = {**params, "page": page, "firstAirDateGte": iso(today.replace(year=today.year - 2))}
    params["sortBy"] = want
    with ThreadPoolExecutor(2) as ex:
        a, b = ex.map(lambda pp: safe(seerr, "GET", "/discover/tv", pp) or {}, (pa, pb))
    merged, seen = [], set()
    for r in tv_only((a.get("results") or []) + (b.get("results") or [])):
        if r.get("id") not in seen:
            seen.add(r.get("id"))
            merged.append(r)
    infos = air_infos(merged, limit=len(merged))
    keep = [r for r in merged if is_current(r, infos.get(r.get("id")), today)]
    sort = params.get("sortBy") or "smart"
    if sort == "smart":
        keep = smart_rank(keep, infos, today)
    key = {"popularity.desc": lambda r: -(r.get("popularity") or 0),
           "vote_average.desc": lambda r: -(r.get("voteAverage") or 0),
           "vote_count.desc": lambda r: -(r.get("voteCount") or 0),
           "first_air_date.desc": lambda r: "".join(chr(255 - ord(c)) for c in (r.get("firstAirDate") or "0000"))}
    if sort != "smart":
        keep.sort(key=key.get(sort, key["popularity.desc"]))
    items = []
    for r in keep:
        c = card(r, airing_note(infos.get(r.get("id")), today))
        if not c["poster"] or (hide and c["status"] in (2, 3, 4, 5)):
            continue
        items.append(c)
    pages = max(a.get("totalPages") or 1, b.get("totalPages") or 1)
    total = (a.get("totalResults") or 0) + (b.get("totalResults") or 0)
    return {"items": items, "page": page, "totalPages": pages, "totalResults": total, "approx": True}


# ---------------------------------------------------------------- features

def rows():
    today = dt.date.today()
    jobs = {
        "trending_day": lambda: seerr("GET", "/discover/trending", {"mediaType": "tv", "timeWindow": "day"}),
        "trending_week": lambda: seerr("GET", "/discover/trending", {"mediaType": "tv", "timeWindow": "week"}),
        "trending_week2": lambda: seerr("GET", "/discover/trending", {"mediaType": "tv", "timeWindow": "week", "page": 2}),
        "new": lambda: seerr("GET", "/discover/tv", {
            "sortBy": "popularity.desc", "firstAirDateGte": iso(today - dt.timedelta(days=120)),
            "firstAirDateLte": iso(today), "voteCountGte": 25}),
        "airing": lambda: seerr("GET", "/discover/tv", {
            "sortBy": "popularity.desc", "status": "0", "firstAirDateGte": iso(today - dt.timedelta(days=3 * 365)),
            "voteCountGte": 50}),
        "acclaimed": lambda: seerr("GET", "/discover/tv", {
            "sortBy": "vote_average.desc", "firstAirDateGte": iso(today - dt.timedelta(days=365)),
            "voteCountGte": 250}),
        "upcoming": lambda: seerr("GET", "/discover/tv/upcoming"),
    }
    with ThreadPoolExecutor(8) as ex:
        futs = {k: ex.submit(safe, f) for k, f in jobs.items()}
        res = {k: (f.result() or {}).get("results", []) for k, f in futs.items()}
    infos = air_infos(tv_only(res["trending_day"] + res["trending_week"] + res["trending_week2"] + res["airing"]),
                      limit=120)
    return [
        {"title": "Trending today", "items": cards(smart_rank(res["trending_day"], infos))},
        {"title": "Trending this week", "items": cards(smart_rank(res["trending_week"] + res["trending_week2"], infos))},
        {"title": "New shows (premiered in the last 4 months)", "items": cards(smart_rank(res["new"]))},
        {"title": "Popular shows still airing (newest first)", "items": cards(smart_rank(res["airing"], infos))},
        {"title": "Best rated from the last year", "items": cards(res["acclaimed"])},
        {"title": "Premiering soon", "items": cards(res["upcoming"])},
    ]


def movie_rows():
    today = dt.date.today()
    jobs = {
        "new": lambda: seerr("GET", "/discover/movies", {
            "sortBy": "popularity.desc", "primaryReleaseDateGte": iso(today - dt.timedelta(days=120)),
            "primaryReleaseDateLte": iso(today), "voteCountGte": 25}),
        "new2": lambda: seerr("GET", "/discover/movies", {
            "sortBy": "popularity.desc", "primaryReleaseDateGte": iso(today - dt.timedelta(days=120)),
            "primaryReleaseDateLte": iso(today), "voteCountGte": 25, "page": 2}),
        "trending": lambda: seerr("GET", "/discover/trending", {"mediaType": "movie", "timeWindow": "week"}),
        "year": lambda: seerr("GET", "/discover/movies", {
            "sortBy": "popularity.desc", "primaryReleaseDateGte": iso(today - dt.timedelta(days=365)),
            "primaryReleaseDateLte": iso(today - dt.timedelta(days=120)), "voteCountGte": 100}),
        "acclaimed": lambda: seerr("GET", "/discover/movies", {
            "sortBy": "vote_average.desc", "primaryReleaseDateGte": iso(today - dt.timedelta(days=365)),
            "primaryReleaseDateLte": iso(today), "voteCountGte": 300}),
        "upcoming": lambda: seerr("GET", "/discover/movies/upcoming"),
    }
    with ThreadPoolExecutor(8) as ex:
        futs = {k: ex.submit(safe, f) for k, f in jobs.items()}
        res = {k: (f.result() or {}).get("results", []) for k, f in futs.items()}
    trending = [r for r in res["trending"] if (r.get("releaseDate") or "9999") >= iso(today - dt.timedelta(days=730))]
    return [
        {"title": "New movies (released in the last 4 months)",
         "items": movie_cards(smart_rank(res["new"] + res["new2"], date_key="releaseDate"))},
        {"title": "Trending this week", "items": movie_cards(smart_rank(trending, date_key="releaseDate"))},
        {"title": "Popular from earlier this year", "items": movie_cards(res["year"])},
        {"title": "Best rated from the last year", "items": movie_cards(res["acclaimed"])},
        {"title": "Coming soon", "items": movie_cards(res["upcoming"])},
    ]


def movie_browse(q):
    """All movies released in the last N days (default a year), newest or most popular first."""
    today = dt.date.today()
    days = min(max(int(q.get("days") or 365), 30), 3650)
    smart = (q.get("sort") or "smart") == "smart"
    params = {"sortBy": "popularity.desc" if smart else q["sort"], "page": q.get("page") or 1,
              "primaryReleaseDateGte": iso(today - dt.timedelta(days=days)), "primaryReleaseDateLte": iso(today),
              "voteCountGte": 10}
    if q.get("genres"):
        params["genre"] = q["genres"]
    data = seerr("GET", "/discover/movies", params)
    results = data.get("results") or []
    if smart:
        results = smart_rank(results, date_key="releaseDate")
    return {"items": movie_cards(results, hide_library=q.get("hideLibrary") == "1"),
            "page": data.get("page", 1), "totalPages": data.get("totalPages", 1),
            "totalResults": data.get("totalResults", 0)}


def movie_details(mid):
    d = seerr("GET", f"/movie/{mid}")
    vids = [v for v in d.get("relatedVideos") or [] if v.get("site") == "YouTube"]
    trailer = next((v for v in vids if v.get("type") == "Trailer"), vids[0] if vids else None)
    provs = []
    for wp in d.get("watchProviders") or []:
        if wp.get("iso_3166_1") == REGION:
            provs = [{"name": p.get("name"), "logo": p.get("logoPath")} for p in wp.get("flatrate") or []]
    credits = d.get("credits") or {}
    c = card(d, kind="movie")
    c.update({
        "genres": [g.get("name") for g in d.get("genres") or []],
        "networks": [],
        "providers": provs,
        "tmdbStatus": d.get("status"),
        "runtime": d.get("runtime") or 0,
        "seasons": [],
        "nextEpisode": None, "lastEpisode": None,
        "trailer": f"https://www.youtube.com/watch?v={trailer['key']}" if trailer and trailer.get("key") else None,
        "keywords": [k.get("name") for k in d.get("keywords") or []][:12],
        "tagline": d.get("tagline") or "",
        "creators": [p.get("name") for p in credits.get("crew") or [] if p.get("job") == "Director"][:3],
        "cast": [p.get("name") for p in (credits.get("cast") or [])[:6]],
        "seerrUrl": f"{SEERR_PUBLIC_URL}/movie/{mid}",
    })
    return c


def movie_similar(mid):
    with ThreadPoolExecutor(2) as ex:
        a = ex.submit(safe, seerr, "GET", f"/movie/{mid}/recommendations")
        b = ex.submit(safe, seerr, "GET", f"/movie/{mid}/similar")
        recs, sim = (a.result() or {}).get("results", []), (b.result() or {}).get("results", [])
    return {"items": movie_cards(recs + sim, exclude={int(mid)})}


def request_movie(mid):
    d = seerr("GET", f"/movie/{mid}", ttl=0)
    r = seerr("POST", "/request", body={"mediaType": "movie", "mediaId": int(mid)}, ttl=0)
    with _cache_lock:
        _cache.clear()
    return {"ok": True, "seasons": [], "status": (r.get("media") or {}).get("status"),
            "requestStatus": r.get("status"), "name": d.get("title")}


def for_you():
    """Recommendations from the shows already in the library (most recently added first)."""
    lib = safe(seerr, "GET", "/media", {"filter": "allavailable", "sort": "mediaAdded", "take": 60}, ttl=3600) or {}
    shows = [m for m in lib.get("results", []) if m.get("mediaType") == "tv" and m.get("tmdbId")][:12]
    if not shows:
        return {"items": [], "basis": []}

    def recs(tid):
        return (seerr("GET", f"/tv/{tid}/recommendations", ttl=6 * 3600) or {}).get("results", [])

    def name(tid):
        return (seerr("GET", f"/tv/{tid}", ttl=24 * 3600) or {}).get("name")

    with ThreadPoolExecutor(6) as ex:
        rec_lists = list(ex.map(lambda m: safe(recs, m["tmdbId"]) or [], shows))
        names = list(ex.map(lambda m: safe(name, m["tmdbId"]), shows))
    score, because, by_id = {}, {}, {}
    for show_name, lst in zip(names, rec_lists):
        for rank, r in enumerate(tv_only(lst)):
            rid = r.get("id")
            by_id[rid] = r
            score[rid] = score.get(rid, 0) + 1.0 + (20 - min(rank, 20)) / 20
            if show_name:
                because.setdefault(rid, []).append(show_name)
    # Newer and still-airing shows first: re-rank the top candidates by how recently they aired.
    top = sorted(score, key=lambda i: -score[i])[:80]
    infos = air_infos([by_id[i] for i in top], limit=80)
    for rid in top:
        score[rid] *= recency(by_id[rid], infos.get(rid)) ** 2
    ranked = sorted(top, key=lambda i: -score[i])
    items = []
    for rid in ranked:
        note = airing_note(infos.get(rid))
        c = card(by_id[rid], "Because you have " + ", ".join(because.get(rid, [])[:2]) + (" · " + note if note else ""))
        if c["status"] in (2, 3, 4, 5) or not c["poster"]:
            continue
        items.append(c)
        if len(items) >= 40:
            break
    return {"items": items, "basis": [n for n in names if n]}


# Popular subscription services, in the order they're shown. Matched against TMDB's provider names
# (normalised), so renames like "HBO Max"/"Max" or "Apple TV+"/"Apple TV" both match.
POPULAR_SERVICES = [
    "netflix", "amazonprimevideo", "hulu", "disneyplus", "hbomax|max", "appletvplus|appletv", "peacockpremium",
    "paramountpluspremium|paramountpluswithshowtime|paramountplus", "paramountplusessential", "starz", "mgmplus",
    "amcplus", "showtime", "britbox", "discoveryplus", "betplus",
    "hallmarkplus|hallmarkmovies", "pbs", "youtubepremium", "youtubetv", "slingtv",
]
# Cable channels shown as chips next to the streaming services (Stephen's picks); they set the Network filter.
CHANNEL_CHIPS = ["history", "hgtv", "food", "discovery", "tlc", "ae", "natgeo"]


def _norm_provider(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower().replace("+", "plus"))


def popular_providers(providers):
    by_name = {}
    for p in providers:
        by_name.setdefault(_norm_provider(p.get("name")), p)
    out, used = [], set()
    for alts in POPULAR_SERVICES:
        for alt in alts.split("|"):
            p = by_name.get(alt.replace(" ", ""))
            if p and p["id"] not in used:
                used.add(p["id"])
                out.append(p)
                break
    if len(out) < 8:  # names changed a lot: fall back to TMDB's own ordering
        out = sorted(providers, key=lambda p: p.get("displayPriority", 999))[:40]
    return out


def meta():
    def net(key, nid):
        d = safe(seerr, "GET", f"/network/{nid}", ttl=7 * 86400)
        return {"key": key, "id": nid, "name": d.get("name"), "logo": d.get("logoPath")} if d and d.get("name") else None

    with ThreadPoolExecutor(8) as ex:
        nets = [n for n in ex.map(lambda kv: net(*kv), NETWORKS.items()) if n]
    genres = safe(seerr, "GET", "/genres/tv", ttl=7 * 86400) or []
    providers = safe(seerr, "GET", "/watchproviders/tv", {"watchRegion": REGION}, ttl=86400) or []
    providers = popular_providers(providers)
    return {
        "genres": [{"id": g["id"], "name": g["name"]} for g in genres],
        "networks": sorted(nets, key=lambda n: n["name"].lower()),
        "providers": [{"id": p["id"], "name": p["name"], "logo": p.get("logoPath")} for p in providers],
        "channels": [n for k in CHANNEL_CHIPS for n in nets if n["key"] == k],
        "region": REGION,
        "seerr": SEERR_PUBLIC_URL,
        "version": VERSION,
    }


def discover(q):
    """Filtered browse. q holds the query-string values from the page."""
    params = {"sortBy": q.get("sort") or "smart", "page": q.get("page") or 1}
    if q.get("genres"):
        params["genre"] = q["genres"].replace(",", "|" if q.get("genreMode") == "any" else ",")
    if q.get("network"):
        params["network"] = q["network"]
    if q.get("providers"):
        params["watchProviders"] = q["providers"].replace(",", "|")
        params["watchRegion"] = REGION
    if q.get("yearFrom"):
        params["firstAirDateGte"] = f"{int(q['yearFrom'])}-01-01"
    if q.get("yearTo"):
        params["firstAirDateLte"] = f"{int(q['yearTo'])}-12-31"
    if q.get("minRating"):
        params["voteAverageGte"] = q["minRating"]
        params["voteCountGte"] = q.get("minVotes") or 50
    elif params["sortBy"].startswith("vote_average"):
        params["voteCountGte"] = 100
    if q.get("status"):
        params["status"] = q["status"].replace(",", "|")
    if q.get("lang"):
        params["language"] = q["lang"]  # Seerr passes this to TMDB as with_original_language
    if q.get("keywords"):
        params["keywords"] = q["keywords"]
    hide = q.get("hideLibrary") == "1"
    recent = q.get("recent") or "any"
    if not q.get("yearFrom") and not q.get("yearTo"):
        today = dt.date.today()
        if recent == "current":
            return current_discover(params, int(q.get("page") or 1), hide)
        if recent.isdigit():
            params["firstAirDateGte"] = iso(today.replace(year=today.year - int(recent)))
    smart = params["sortBy"] == "smart"
    if smart:
        params["sortBy"] = "popularity.desc"
    data = seerr("GET", "/discover/tv", params)
    results = data.get("results") or []
    if smart:
        infos = air_infos(results, limit=len(results))
        results = smart_rank(results, infos)
    return {"items": cards(results, hide_library=hide), "page": data.get("page", 1),
            "totalPages": data.get("totalPages", 1), "totalResults": data.get("totalResults", 0)}


def network_of_search(text):
    """'History Channel', 'shows on history', 'HGTV shows' -> a NETWORKS key, else None."""
    t = re.sub(r"[^a-z0-9&+ ]", " ", text.lower())
    t = re.sub(r"\b(?:shows?|series|tv|on|from|the|channel|network|programs?|what's|whats|new|best|popular|all)\b",
               " ", t)
    t = " ".join(t.split())
    if not t:
        return None
    names = {**{k.replace("the ", "").replace(" channel", "").replace(" network", ""): v
                for k, v in NETWORK_WORDS.items()}, **NETWORK_SEARCH_ONLY}
    return names.get(t)


def search(text, kind="tv"):
    data = seerr("GET", "/search", {"query": text})
    if kind == "movie":
        return {"items": movie_cards(data.get("results"))}
    net = network_of_search(text)
    if not net:
        return {"items": cards(data.get("results"))}
    # A network name: what's on it now first, then its other popular shows, then title matches.
    items = current_discover({"network": NETWORKS[net], "sortBy": "smart"}, 1)["items"]
    seen = {c["id"] for c in items}
    older = safe(seerr, "GET", "/discover/tv", {"network": NETWORKS[net], "sortBy": "popularity.desc"}) or {}
    items += [c for c in cards(smart_rank(older.get("results") or [])) if c["id"] not in seen]
    seen = {c["id"] for c in items}
    items += [c for c in cards(data.get("results")) if c["id"] not in seen]
    name = (safe(seerr, "GET", f"/network/{NETWORKS[net]}", ttl=7 * 86400) or {}).get("name") or net
    return {"items": items, "title": f"Popular shows on {name}"}


def similar(tid):
    with ThreadPoolExecutor(2) as ex:
        a = ex.submit(safe, seerr, "GET", f"/tv/{tid}/recommendations")
        b = ex.submit(safe, seerr, "GET", f"/tv/{tid}/similar")
        recs, sim = (a.result() or {}).get("results", []), (b.result() or {}).get("results", [])
    return {"items": cards(smart_rank(recs + sim), exclude={int(tid)})}


def details(tid):
    d = seerr("GET", f"/tv/{tid}")
    vids = [v for v in d.get("relatedVideos") or [] if v.get("site") == "YouTube"]
    trailer = next((v for v in vids if v.get("type") == "Trailer"), vids[0] if vids else None)
    provs = []
    for wp in d.get("watchProviders") or []:
        if wp.get("iso_3166_1") == REGION:
            provs = [{"name": p.get("name"), "logo": p.get("logoPath")} for p in wp.get("flatrate") or []]
    nxt = d.get("nextEpisodeToAir") or {}
    last = d.get("lastEpisodeToAir") or {}
    mi = d.get("mediaInfo") or {}
    season_status = {s.get("seasonNumber"): s.get("status") for s in mi.get("seasons") or []}
    c = card(d)
    c.update({
        "genres": [g.get("name") for g in d.get("genres") or []],
        "networks": [{"name": n.get("name"), "logo": n.get("logoPath")} for n in d.get("networks") or []],
        "providers": provs,
        "tmdbStatus": d.get("status"),
        "seasons": [{"n": s.get("seasonNumber"), "name": s.get("name"), "episodes": s.get("episodeCount"),
                     "air": s.get("airDate"), "status": season_status.get(s.get("seasonNumber"), 0)}
                    for s in d.get("seasons") or [] if (s.get("seasonNumber") or 0) > 0],
        "nextEpisode": {"air": nxt.get("airDate"), "s": nxt.get("seasonNumber"), "e": nxt.get("episodeNumber"),
                        "name": nxt.get("name")} if nxt else None,
        "lastEpisode": {"air": last.get("airDate"), "s": last.get("seasonNumber"), "e": last.get("episodeNumber")}
        if last else None,
        "trailer": f"https://www.youtube.com/watch?v={trailer['key']}" if trailer and trailer.get("key") else None,
        "keywords": [k.get("name") for k in d.get("keywords") or []][:12],
        "tagline": d.get("tagline") or "",
        "creators": [p.get("name") for p in d.get("createdBy") or []],
        "cast": [p.get("name") for p in ((d.get("credits") or {}).get("cast") or [])[:6]],
        "seerrUrl": f"{SEERR_PUBLIC_URL}/tv/{tid}",
    })
    return c


def request_show(tid, which):
    d = seerr("GET", f"/tv/{tid}", ttl=0)
    seasons = sorted(s["seasonNumber"] for s in d.get("seasons") or [] if (s.get("seasonNumber") or 0) > 0)
    if not seasons:
        raise SeerrError(400, "TMDB lists no seasons for this show yet, so there's nothing to request.")
    body = {"mediaType": "tv", "mediaId": int(tid)}
    if which == "latest":
        # The newest season that has started airing (or the first one, for a show that hasn't premiered).
        today = iso(dt.date.today())
        aired = [s["seasonNumber"] for s in d["seasons"]
                 if (s.get("seasonNumber") or 0) > 0 and s.get("airDate") and s["airDate"] <= today]
        body["seasons"] = [max(aired) if aired else seasons[0]]
    elif which == "first":
        body["seasons"] = [seasons[0]]
    else:
        body["seasons"] = seasons
    tvdb = (d.get("externalIds") or {}).get("tvdbId")
    if tvdb:
        body["tvdbId"] = tvdb
    r = seerr("POST", "/request", body=body, ttl=0)
    with _cache_lock:  # so the badges update straight away
        _cache.clear()
    return {"ok": True, "seasons": body["seasons"], "status": (r.get("media") or {}).get("status"),
            "requestStatus": r.get("status"), "name": d.get("name")}


# ---------------------------------------------------------------- describe what you like

def parse_description(text):
    t = " " + text.lower().replace("’", "'") + " "
    out = {"genres": [], "networks": [], "titles": [], "terms": [], "topics": [], "yearFrom": None, "yearTo": None,
           "current": False, "older": False, "acclaimed": False, "short": False, "notes": []}

    # Shows named in quotes, or after "like", "similar to", "such as", "loved", ...
    titles = re.findall(r"[\"“]([^\"”]{2,60})[\"”]", text)
    rest = re.sub(r"[\"“][^\"”]{2,60}[\"”]", " ", text)
    for m in re.finditer(r"\b(?:like|similar to|such as|fans? of|loved|love|enjoyed|enjoy|liked|vibes? of|in the vein of)\s+"
                         r"([^.;!?\n]+)", rest, flags=re.I):
        for part in re.split(r",|\bor\b|\band\b|/|&", m.group(1)):
            part = re.sub(r"\b(but|except|without|with|that|which|who|on|from|set)\b.*$", "", part, flags=re.I).strip()
            part = re.sub(r"^(the show|shows?|series)\s+", "", part, flags=re.I).strip()
            # "I like golf tv shows": a phrase ending in a generic word is a topic, not a show's name.
            topic = re.sub(r"(\s+(tv|television|shows?|series|programs?|programmes?|stuff|content|ones))+$", "",
                           part, flags=re.I).strip()
            if topic != part:
                if topic:
                    out["topics"].append(topic.lower())
                continue
            if 2 <= len(part) <= 50 and len(part.split()) <= 7 and part.lower() not in STOPWORDS:
                titles.append(part)
    def is_title(x):
        ws = re.findall(r"[a-z0-9'+-]+", x.lower())
        return ws and not all(w in STOPWORDS or w in CURRENT_WORDS or w in GENRE_OF_WORD or w in MOOD_TERMS
                              or w in ACCLAIM_WORDS or w in SHORT_WORDS for w in ws)
    out["titles"] = list(dict.fromkeys(t_.strip() for t_ in titles if t_.strip() and is_title(t_)))[:5]
    title_words = set(w for tt in out["titles"] for w in re.findall(r"[a-z0-9'+-]+", tt.lower()))

    # Years and decades.
    m = re.search(r"\b(?:19|20)?(\d0)'?s\b", t)
    if m:
        dec = int(m.group(1))
        start = (1900 if dec >= 50 else 2000) + dec
        out["yearFrom"], out["yearTo"] = start, start + 9
    m = re.search(r"\b(?:since|after|from)\s+((?:19|20)\d\d)\b", t)
    if m:
        out["yearFrom"] = int(m.group(1))
    m = re.search(r"\b(?:before|until|up to)\s+((?:19|20)\d\d)\b", t)
    if m:
        out["yearTo"] = int(m.group(1))
    nums = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "few": 3, "couple": 2, "couple of": 2}
    m = re.search(r"\b(?:last|past)\s+(\d+|a|one|two|three|four|five|few|couple(?: of)?)\s+years?\b", t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else nums[m.group(1)]
        out["yearFrom"] = dt.date.today().year - n
    elif re.search(r"\b(?:this|past|last)\s+year\b", t):
        out["yearFrom"] = dt.date.today().year - (0 if "this year" in t else 1)
    for y in re.findall(r"\b((?:19|20)\d\d)\b", t):
        if not out["yearFrom"] and not out["yearTo"]:
            out["yearFrom"] = out["yearTo"] = int(y)

    for phrase, key in NETWORK_WORDS.items():
        if re.search(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", t) and key not in out["networks"]:
            if phrase == "max" and re.search(r"\bmax(imum)?\s+\d", t):
                continue
            out["networks"].append(key)

    t2 = t.replace("science fiction", "science-fiction").replace("time travel", "time-travel") \
          .replace("highly rated", "highly-rated").replace("top rated", "top-rated") \
          .replace("award winning", "award-winning").replace("true crime", "true-crime") \
          .replace("limited series", "limited miniseries").replace("mini series", "miniseries") \
          .replace("family friendly", "family-friendly")
    words = re.findall(r"[a-z0-9'+-]+", t2)
    for w in words:
        if w in title_words:
            continue
        if w in GENRE_OF_WORD:
            g = GENRE_OF_WORD[w]
            if g not in out["genres"]:
                out["genres"].append(g)
            if w in ("heist", "mob", "mafia", "gangster", "detective", "spy", "superhero", "dystopian",
                     "time-travel", "supernatural", "aliens", "dragons", "space", "anime", "cooking", "sitcom"):
                out["terms"].append(w)
            continue
        if w in MOOD_TERMS:
            out["terms"].append(MOOD_TERMS[w])
        elif w in CURRENT_WORDS:
            out["current"] = True
        elif w in OLDER_WORDS:
            out["older"] = True
        elif w in ACCLAIM_WORDS:
            out["acclaimed"] = True
        elif w in SHORT_WORDS:
            out["short"] = True
        elif w == "true-crime":
            out["genres"].append(99)
            out["terms"].append("true crime")
        elif (w not in STOPWORDS and w not in NETWORK_WORDS and not w.isdigit() and len(w) > 3
              and not re.fullmatch(r"\d0'?s", w)):
            out["terms"].append(w)
    out["terms"] = list(dict.fromkeys(out["terms"]))[:8]
    return out


def keyword_ids(term):
    """TMDB keyword ids for a word or phrase: an exact name match first, else up to 3 close ones
    (e.g. 'golf' -> golf, golfer, golf tournament). Returns (ids, display name)."""
    term_l = term.lower().strip()
    if not term_l:
        return [], None
    res = (safe(seerr, "GET", "/search/keyword", {"query": term_l}, ttl=7 * 86400) or {}).get("results", [])
    names = [((k.get("name") or "").lower(), k.get("id")) for k in res]
    exact = [i for n, i in names if n == term_l]
    variants = (term_l + "s", term_l.rstrip("s"), term_l + " series", term_l + "er", term_l + "ing")
    near = [i for n, i in names if n in variants]
    word = [i for n, i in names if re.search(r"(?<![a-z])" + re.escape(term_l.rstrip("s")), n)
            and len(n) <= len(term_l) + 14]
    ids = list(dict.fromkeys(exact + near + word))[:3]
    return ids, (term_l if ids else None)


def find_show(title, year=None):
    res = tv_only((safe(seerr, "GET", "/search", {"query": title}) or {}).get("results", []))
    if not res:
        return None
    tl = re.sub(r"[^a-z0-9]", "", title.lower())
    same = [r for r in res[:8] if re.sub(r"[^a-z0-9]", "", (r.get("name") or "").lower()) == tl]
    if year:
        for r in same:
            if abs(int((r.get("firstAirDate") or "0")[:4] or 0) - int(year)) <= 1:
                return r
    if same:
        return max(same, key=lambda r: r.get("popularity") or 0)
    if year:
        return None  # a named suggestion that doesn't match exactly is more likely wrong than right
    if len(tl) < 4 or len(title.split()) < 2:
        return None  # a single word ("golf") that isn't a show's exact name is a topic, not a title
    near = [r for r in res[:5] if tl in re.sub(r"[^a-z0-9]", "", (r.get("name") or "").lower())
            and (r.get("voteCount") or 0) >= 20]
    return max(near, key=lambda r: r.get("popularity") or 0) if near else None


def describe(text, hide_library=False):
    """Free-text search. Uses an AI model (OpenRouter) when a key is saved, else the word matcher."""
    picks, summary, engine = [], "", "words"
    p = None
    if ai_enabled():
        try:
            p, picks, summary = ai_parse(text)
            engine = "ai:" + ai_model()
        except Exception as e:  # noqa: BLE001 - any AI problem falls back to the word matcher
            print(f"warn: AI unavailable, using word matcher: {e!r}", flush=True)
            p, engine = None, "words (AI failed: " + str(e)[:160] + ")"
    if p is None:
        p = parse_description(text)
    out = describe_parsed(p, picks, hide_library)
    out["engine"] = engine
    out["summary"] = summary
    return out


def describe_parsed(p, picks, hide_library):
    today = dt.date.today()
    year_from = p["yearFrom"] or (today.year - 3 if p["current"] else None)
    # Favour newer shows unless they asked for years or for older/classic ones.
    prefer_new = not (p["yearFrom"] or p["yearTo"] or p.get("older"))
    year_to = p["yearTo"]
    net_ids = [NETWORKS[k] for k in p["networks"]]

    with ThreadPoolExecutor(8) as ex:
        found = list(ex.map(find_show, p["titles"]))
        picked = list(ex.map(lambda pk: (find_show(pk["title"], pk.get("year") or None), pk), picks))
    shows = [s for s in found if s]
    # A "title" that matched no show is probably a topic ("I like golf"): use its words as themes instead.
    terms = list(p["terms"]) + list(p.get("topics", []))
    for t_, s_ in zip(p["titles"], found):
        if not s_:
            terms += [w for w in re.findall(r"[a-z0-9'+-]+", t_.lower()) if w not in STOPWORDS and len(w) > 2]
    terms = list(dict.fromkeys(terms))[:8]
    with ThreadPoolExecutor(8) as ex:
        kw = [k for k in ex.map(keyword_ids, terms) if k[0]]
    if p["short"]:
        kw.append(keyword_ids("miniseries"))
    kw = [k for k in kw if k[0]]
    kw_ids = [str(i) for ids, _ in kw for i in ids]
    ref_ids = {s["id"] for s in shows}

    # Collect candidates from several sources; a show found by more of them ranks higher.
    sources = []  # (weight, results, reason)

    def recs_for(s):
        rec = (safe(seerr, "GET", f"/tv/{s['id']}/recommendations") or {}).get("results", [])
        sim = (safe(seerr, "GET", f"/tv/{s['id']}/similar") or {}).get("results", [])
        return s, rec, sim

    base = {"sortBy": "popularity.desc", "voteCountGte": 20}
    if year_from:
        base["firstAirDateGte"] = f"{year_from}-01-01"
    if year_to:
        base["firstAirDateLte"] = f"{year_to}-12-31"
    if prefer_new and not year_from:
        base["firstAirDateGte"] = iso(today.replace(year=today.year - 8))
    if p["acclaimed"]:
        base["voteAverageGte"] = 7.5
        base["voteCountGte"] = 100
    genre_and = ",".join(str(g) for g in p["genres"])
    genre_or = "|".join(str(g) for g in p["genres"])
    queries = []  # (weight, params, reason)
    nets = net_ids or [None]
    for nid in nets:
        extra = {"network": nid} if nid else {}
        if kw_ids:
            niche = {**base, "voteCountGte": 3 if not p["acclaimed"] else base["voteCountGte"]}
            if genre_or:
                queries.append((2.5, {**niche, **extra, "keywords": "|".join(kw_ids), "genre": genre_or}, "keywords"))
            queries.append((2.0 if not genre_or else 1.5, {**niche, **extra, "keywords": "|".join(kw_ids)}, "keywords"))
        if p["genres"]:
            queries.append((2.0, {**base, **extra, "genre": genre_and}, "genres"))
            if len(p["genres"]) > 1:
                queries.append((1.0, {**base, **extra, "genre": genre_or}, "genres"))
        if nid and not kw_ids and not p["genres"]:
            queries.append((1.5, {**base, **extra}, "network"))
    if not queries and not shows and (year_from or p["acclaimed"]):
        queries.append((1.5, base, "filters"))

    # Shows the AI suggested by name rank first; TMDB recommendations and filters add anything newer.
    for show, pk in picked:
        if show and show.get("id") not in ref_ids:
            sources.append((4.0, [show], "AI: " + (pk.get("reason") or "suggested")))
    search_terms = [t_ for t_ in terms if t_ not in {n for _, n in kw}] if not queries and not shows else []
    if not queries and not shows and not picks:
        search_terms = terms[:3]
    with ThreadPoolExecutor(8) as ex:
        for t_ in search_terms:
            res = (safe(seerr, "GET", "/search", {"query": t_}) or {}).get("results", [])
            sources.append((1.0, res, "search"))
        rec_futs = [ex.submit(recs_for, s) for s in shows]
        q_futs = [(w, reason, ex.submit(safe, seerr, "GET", "/discover/tv", params)) for w, params, reason in queries]
        for f in rec_futs:
            s, rec, sim = f.result()
            sources.append((3.0, rec, f"Like {s.get('name')}"))
            sources.append((1.5, sim, f"Like {s.get('name')}"))
        for w, reason, f in q_futs:
            sources.append((w, (f.result() or {}).get("results", []), reason))

    kw_names = [n for _, n in kw if n]
    gname = {g: n for g, n in [(35, "comedy"), (80, "crime"), (9648, "mystery"), (10765, "sci-fi & fantasy"),
                                (18, "drama"), (10759, "action & adventure"), (16, "animation"),
                                (99, "documentary"), (10764, "reality"), (10768, "war & politics"),
                                (37, "western"), (10751, "family"), (10762, "kids")]}
    score, why, by_id = {}, {}, {}
    for weight, results, reason in sources:
        for rank, r in enumerate(tv_only(results)):
            rid = r.get("id")
            if rid in ref_ids or not r.get("posterPath"):
                continue
            fa = (r.get("firstAirDate") or "")[:4]
            if year_from and fa and fa.isdigit() and int(fa) < year_from and reason.startswith("Like"):
                weight_adj = weight * 0.4
            else:
                weight_adj = weight
            if p["genres"] and reason.startswith("Like") and not set(r.get("genreIds") or []) & set(p["genres"]):
                weight_adj *= 0.5
            s = weight_adj * (1.0 - min(rank, 20) / 30)
            score[rid] = score.get(rid, 0) + s
            by_id[rid] = r
            w_ = why.setdefault(rid, [])
            if (reason.startswith("Like") or reason.startswith("AI: ")) and reason not in w_:
                w_.append(reason[4:] if reason.startswith("AI: ") else reason)
            elif reason == "search":
                if "Name matches" not in w_:
                    w_.append("Name matches")
            elif reason in ("keywords", "genres", "network", "filters"):
                tag = ("Matches " + ", ".join(kw_names[:3])) if reason == "keywords" and kw_names else \
                      ("Matches " + " + ".join(gname.get(g, "") for g in p["genres"])) if reason == "genres" else \
                      "Fits your filters"
                if tag not in w_:
                    w_.append(tag)
    for rid, r in by_id.items():  # mild boost for well-liked, popular shows
        score[rid] += 0.3 * min((r.get("voteAverage") or 0) / 10, 1) + 0.15 * math.log10(1 + (r.get("popularity") or 0))
        score[rid] += 0.25 * math.log10(1 + (r.get("voteCount") or 0))
        g = set(r.get("genreIds") or [])
        # Animation and kids' shows only rank high when asked for (TMDB keyword searches pull in lots of anime).
        if 16 in g and 16 not in p["genres"]:
            score[rid] *= 0.35
        if 10762 in g and 10762 not in p["genres"]:
            score[rid] *= 0.35
    infos = {}
    if prefer_new:
        top = sorted(score, key=lambda i: -score[i])[:70]
        infos = air_infos([by_id[i] for i in top], limit=70)
        for rid in top:
            score[rid] *= recency(by_id[rid], infos.get(rid), today) ** 2
        ranked = sorted(top, key=lambda i: -score[i])
    else:
        ranked = sorted(score, key=lambda i: -score[i])
    items, hidden = [], []
    for rid in ranked:
        note = airing_note(infos.get(rid), today) if infos else ""
        c = card(by_id[rid], " · ".join(why.get(rid, [])[:2] + ([note] if note else [])))
        if hide_library and c["status"] in (2, 3, 4, 5):
            if len(hidden) < 8 and len(items) < 20:  # strong matches you already have, named on the page
                hidden.append(c["name"])
            continue
        items.append(c)
        if len(items) >= 60:
            break

    understood = []
    if shows:
        understood.append("shows like " + ", ".join(s.get("name") for s in shows))
    missed = [t_ for t_ in p["titles"] if not any(
        re.sub(r"[^a-z0-9]", "", t_.lower()) in re.sub(r"[^a-z0-9]", "", (s.get("name") or "").lower()) for s in shows)]
    if p["genres"]:
        understood.append("genres: " + ", ".join(gname.get(g, str(g)) for g in p["genres"]))
    if kw_names:
        understood.append("themes: " + ", ".join(kw_names))
    if p["networks"]:
        understood.append("networks: " + ", ".join(p["networks"]))
    if year_from or year_to:
        understood.append(f"first aired {year_from or '…'}–{year_to or 'now'}")
    if p["acclaimed"]:
        understood.append("rated 7.5+")
    unused = [t_ for t_ in terms if not any(t_.lower() == (n or "").lower() for n in kw_names)]
    missed = []  # unmatched names were retried as themes above
    return {"items": items, "understood": understood, "unmatched": unused, "missedTitles": missed,
            "hiddenOwned": hidden}


# ---------------------------------------------------------------- optional: an AI model reads the description

# Off unless an OpenRouter API key is saved on the server at app-data/stephen-tv-discover/data/ai_api_key.
# The model can be changed by writing an OpenRouter model id to data/ai_model (default below).
# Any OpenAI-compatible endpoint works through AI_BASE_URL.
AI_KEY_FILE = os.environ.get("AI_KEY_FILE", "/data/ai_api_key")
AI_MODEL_FILE = os.environ.get("AI_MODEL_FILE", "/data/ai_model")
AI_MODEL = os.environ.get("AI_MODEL", "anthropic/claude-haiku-5.5")
AI_BASE_URL = os.environ.get("AI_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/")
GENRE_IDS = {"comedy": 35, "crime": 80, "mystery": 9648, "sci-fi & fantasy": 10765, "drama": 18,
             "action & adventure": 10759, "animation": 16, "documentary": 99, "reality": 10764,
             "war & politics": 10768, "western": 37, "family": 10751, "kids": 10762}

AI_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One short sentence restating what the person wants."},
        "reference_titles": {"type": "array", "items": {"type": "string"},
                             "description": "TV shows the person named as ones they like (exact titles)."},
        "suggested_titles": {"type": "array", "description": "Up to 15 TV series that fit, best first.", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "year": {"type": "integer", "description": "First air year"},
                           "reason": {"type": "string", "description": "Why it fits, under 12 words."}},
            "required": ["title", "year", "reason"], "additionalProperties": False}},
        "genres": {"type": "array", "items": {"type": "string", "enum": list(GENRE_IDS)}},
        "themes": {"type": "array", "items": {"type": "string"},
                   "description": "1-4 single-word or two-word TMDB-style keywords (e.g. heist, time travel, small town)."},
        "networks": {"type": "array", "items": {"type": "string", "enum": list(NETWORKS)}},
        "year_from": {"type": "integer", "description": "Earliest first-air year wanted, or 0 for no limit."},
        "year_to": {"type": "integer", "description": "Latest first-air year wanted, or 0 for no limit."},
        "acclaimed": {"type": "boolean", "description": "True if they asked for highly rated / acclaimed shows."},
        "limited_series": {"type": "boolean", "description": "True if they want short or limited series."},
    },
    "required": ["summary", "reference_titles", "suggested_titles", "genres", "themes", "networks",
                 "year_from", "year_to", "acclaimed", "limited_series"],
    "additionalProperties": False,
}


def read_small(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def ai_enabled():
    return len(read_small(AI_KEY_FILE)) > 10


def ai_model():
    return read_small(AI_MODEL_FILE) or AI_MODEL


def ai_parse(text):
    """Ask the model to turn a description into structured search hints plus named suggestions."""
    today = dt.date.today()
    prompt = (
        f"Today is {today.isoformat()}. Someone is looking for TV series to watch and described what they "
        f"like:\n\n<description>\n{text}\n</description>\n\n"
        "Fill in the fields. In suggested_titles, name real TV series (not films) that fit the description, "
        "favouring recent and currently airing shows when they asked for something new or current; leave out the "
        "shows they named themselves. Use 0 for year limits they didn't ask for. Only list networks they named. "
        "Reply with the JSON object only.")
    body = {
        "model": ai_model(),
        "max_tokens": 3000,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "tv_search", "strict": True, "schema": AI_SCHEMA}},
        "provider": {"require_parameters": True},  # only route to providers that honour the schema
    }
    req = urllib.request.Request(AI_BASE_URL + "/chat/completions", data=json.dumps(body).encode(), method="POST")
    req.add_header("Authorization", "Bearer " + read_small(AI_KEY_FILE))
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Title", "TV Discover (home server)")
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            resp = json.loads(r.read())
    except urllib.error.HTTPError as e:
        msg = e.read().decode(errors="replace")[:300]
        try:
            msg = json.loads(msg)["error"]["message"]
        except Exception:
            pass
        if e.code in (401, 403):
            raise RuntimeError(f"the saved API key was rejected ({e.code})")
        if e.code == 402:
            raise RuntimeError("the OpenRouter account is out of credit")
        raise RuntimeError(f"AI API error {e.code}: {msg}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f"can't reach {AI_BASE_URL}: {e}")
    choice = (resp.get("choices") or [{}])[0]
    if choice.get("finish_reason") == "length":
        raise RuntimeError("the model's answer was cut off")
    content = (choice.get("message") or {}).get("content") or ""
    m = re.search(r"\{.*\}", content, flags=re.S)  # tolerate a stray code fence
    if not m:
        raise RuntimeError("the model didn't return JSON")
    d = json.loads(m.group(0))
    p = {"genres": [GENRE_IDS[g] for g in d.get("genres", []) if g in GENRE_IDS],
         "networks": [n for n in d.get("networks", []) if n in NETWORKS],
         "titles": [t for t in d.get("reference_titles", []) if isinstance(t, str)][:5],
         "terms": [t.lower() for t in d.get("themes", []) if isinstance(t, str)][:4],
         "yearFrom": int(d.get("year_from") or 0) or None, "yearTo": int(d.get("year_to") or 0) or None,
         "current": False, "acclaimed": bool(d.get("acclaimed")), "short": bool(d.get("limited_series")), "notes": []}
    picks = [x for x in d.get("suggested_titles", []) if isinstance(x, dict) and x.get("title")][:15]
    return p, picks, str(d.get("summary", ""))


# ---------------------------------------------------------------- everyone's requests

REQUESTS_DAYS = int(os.environ.get("REQUESTS_DAYS", "90"))
JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "http://jellyfin_server_1:8096").rstrip("/")
JELLYFIN_KEY_FILE = os.environ.get("JELLYFIN_KEY_FILE", "/data/jellyfin_api_key")
COLLECTION_NAME = os.environ.get("COLLECTION_NAME", "Family Requests")
COLLECTION_DAYS = int(os.environ.get("COLLECTION_DAYS", "14"))  # only recent requests go in the collection
SYNC_MINUTES = max(5, int(os.environ.get("SYNC_MINUTES", "30")))

_titles = {}  # (kind, tmdbId) -> (expires, info); outlives the short page cache
_titles_lock = threading.Lock()
_sync = {"enabled": False, "lastRun": None, "ok": None, "message": "not run yet", "count": 0,
         "added": 0, "removed": 0, "collectionId": None}
_sync_lock = threading.Lock()
_sync_run = threading.Lock()  # one sync at a time (timer and the page's button)


def title_info(kind, tmdb):
    key = (kind, tmdb)
    with _titles_lock:
        hit = _titles.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    d = seerr("GET", f"/{'movie' if kind == 'movie' else 'tv'}/{tmdb}", ttl=0)
    date = (d.get("releaseDate") if kind == "movie" else d.get("firstAirDate")) or ""
    info = {"name": d.get("title") or d.get("name") or "?", "year": date[:4], "poster": d.get("posterPath"),
            "backdrop": d.get("backdropPath"), "overview": d.get("overview") or ""}
    with _titles_lock:
        if len(_titles) > 5000:
            _titles.clear()
        _titles[key] = (time.time() + 86400, info)
    return info


def raw_requests(days=REQUESTS_DAYS):
    """Every user's requests made in the last `days` days, newest first."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).isoformat()[:19]
    out, skip = [], 0
    while skip < 2000:
        page = seerr("GET", "/request", {"take": "100", "skip": str(skip), "filter": "all", "sort": "added"}, ttl=60)
        results = page.get("results") or []
        for r in results:
            if (r.get("createdAt") or "")[:19] >= since:
                out.append(r)
        if len(results) < 100 or (results and (results[-1].get("createdAt") or "")[:19] < since):
            break
        skip += 100
    return out


def request_state(r):
    """(state key, label) for one request, from the household's point of view."""
    m = r.get("media") or {}
    st, mst = r.get("status"), m.get("status")
    if st == 1:
        return "approval", "Waiting for approval"
    if st == 3:
        return "declined", "Declined"
    if mst == 7:
        return "removed", "Removed from library"
    if mst == 5:
        return "ready", "Ready to watch"
    dl = (m.get("downloadStatus") or []) + (m.get("downloadStatus4k") or [])
    if dl:
        if any((d.get("size") or 0) > 0 and (d.get("sizeLeft") or 0) < (d.get("size") or 0) for d in dl):
            return "downloading", "Downloading"
        return "downloading", "Queued to download"
    if mst == 4:
        return "partial", "Some episodes ready"
    if st == 4:
        return "failed", "Couldn't download"
    return "searching", "Looking for a download"


def all_requests():
    reqs = raw_requests()

    def shape(r):
        m = r.get("media") or {}
        kind = "movie" if (r.get("type") or m.get("mediaType")) == "movie" else "tv"
        tmdb = m.get("tmdbId")
        info = safe(title_info, kind, tmdb) if tmdb else None
        info = info or {"name": "?", "year": "", "poster": None, "backdrop": None, "overview": ""}
        state, label = request_state(r)
        dl = (m.get("downloadStatus") or []) + (m.get("downloadStatus4k") or [])
        size = sum(d.get("size") or 0 for d in dl)
        left = sum(d.get("sizeLeft") or 0 for d in dl)
        eta = min((d.get("estimatedCompletionTime") for d in dl if d.get("estimatedCompletionTime")), default=None)
        who = r.get("requestedBy") or {}
        seasons = sorted(s.get("seasonNumber") for s in r.get("seasons") or [] if s.get("seasonNumber") is not None)
        return {**info, "id": tmdb, "kind": kind, "requestId": r.get("id"), "created": r.get("createdAt"),
                "who": who.get("displayName") or who.get("jellyfinUsername") or who.get("username") or "?",
                "state": state, "stateLabel": label, "seasons": seasons,
                "progress": round(100 * (size - left) / size) if size else None, "eta": eta,
                "inJellyfin": bool(m.get("jellyfinMediaId")), "status": m.get("status") or 0}

    with ThreadPoolExecutor(8) as ex:
        items = list(ex.map(shape, reqs))
    people = sorted({i["who"] for i in items}, key=str.lower)
    with _sync_lock:
        sync = dict(_sync)
    sync["enabled"] = jellyfin_enabled()
    return {"items": items, "people": people, "days": REQUESTS_DAYS, "collection": COLLECTION_NAME,
            "collectionDays": COLLECTION_DAYS, "sync": sync}


# Jellyfin "Family Requests" collection: everyone's titles requested in the last COLLECTION_DAYS that are in the library, so every login (and
# Wholphin on the TVs) can see them. Kept in step every SYNC_MINUTES; only this app's collection is touched.

def jellyfin_key():
    return read_small(JELLYFIN_KEY_FILE)


def jellyfin_enabled():
    return len(jellyfin_key()) > 10


def jellyfin(method, path, params=None):
    if params:
        path += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(JELLYFIN_URL + path, method=method, data=b"" if method == "POST" else None)
    req.add_header("Authorization", f'MediaBrowser Client="TV Discover", Device="server", DeviceId="tv-discover", '
                                    f'Version="{VERSION}", Token="{jellyfin_key()}"')
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError(f"Jellyfin rejected the saved API key ({e.code})")
        raise RuntimeError(f"Jellyfin {e.code} on {path.split('?')[0]}: {e.read().decode(errors='replace')[:200]}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise RuntimeError(f"can't reach Jellyfin at {JELLYFIN_URL}: {e}")
    return json.loads(raw) if raw else {}


def sync_collection():
    if not _sync_run.acquire(blocking=False):
        return
    try:
        _sync_collection()
    finally:
        _sync_run.release()


def _sync_collection():
    if not jellyfin_enabled():
        with _sync_lock:
            _sync.update(enabled=False, message=f"no Jellyfin API key saved in {JELLYFIN_KEY_FILE}")
        return
    started = dt.datetime.now().isoformat(timespec="seconds")
    try:
        reqs = raw_requests(COLLECTION_DAYS)  # newest first
        wanted, seen = [], set()
        for r in reqs:
            jid = ((r.get("media") or {}).get("jellyfinMediaId") or "").replace("-", "").lower()
            if jid and jid not in seen:
                seen.add(jid)
                wanted.append(jid)
        admin = next((u for u in jellyfin("GET", "/Users") if (u.get("Policy") or {}).get("IsAdministrator")), None)
        if not admin:
            raise RuntimeError("no Jellyfin admin user found")
        uid = admin["Id"]
        # Only ids Jellyfin still has (a title deleted since the request would make the call fail).
        present = set()
        for i in range(0, len(wanted), 100):
            got = jellyfin("GET", "/Items", {"userId": uid, "ids": ",".join(wanted[i:i + 100]),
                                             "enableImages": "false"})
            present |= {x["Id"].replace("-", "").lower() for x in got.get("Items") or []}
        wanted = [w for w in wanted if w in present]
        found = jellyfin("GET", "/Items", {"userId": uid, "includeItemTypes": "BoxSet", "recursive": "true",
                                           "searchTerm": COLLECTION_NAME, "enableImages": "false"})
        coll = next((x for x in found.get("Items") or [] if x.get("Name") == COLLECTION_NAME), None)
        added = removed = 0
        if not coll:
            if not wanted:
                raise RuntimeError("nothing requested is in the library yet")
            coll = jellyfin("POST", "/Collections", {"name": COLLECTION_NAME, "ids": ",".join(wanted[:100])})
            added = min(len(wanted), 100)
            have = set(wanted[:100])
        else:
            kids = jellyfin("GET", "/Items", {"userId": uid, "parentId": coll["Id"], "enableImages": "false"})
            have = {x["Id"].replace("-", "").lower() for x in kids.get("Items") or []}
        cid = coll["Id"]
        add = [w for w in wanted if w not in have]
        drop = [h for h in have if h not in set(wanted)]
        for i in range(0, len(add), 100):
            jellyfin("POST", f"/Collections/{cid}/Items", {"ids": ",".join(add[i:i + 100])})
        for i in range(0, len(drop), 100):
            jellyfin("DELETE", f"/Collections/{cid}/Items", {"ids": ",".join(drop[i:i + 100])})
        added += len(add)
        removed = len(drop)
        with _sync_lock:
            _sync.update(enabled=True, lastRun=started, ok=True, count=len(wanted), added=added, removed=removed,
                         collectionId=cid, message=f"{len(wanted)} titles in \"{COLLECTION_NAME}\"")
        if add or drop:
            print(f"sync: {COLLECTION_NAME}: +{added} -{removed}, {len(wanted)} titles", flush=True)
    except Exception as e:  # noqa: BLE001 - report on the page and try again next time
        print(f"sync failed: {e}", flush=True)
        with _sync_lock:
            _sync.update(enabled=True, lastRun=started, ok=False, message=str(e))


def sync_loop():
    time.sleep(20)
    while True:
        sync_collection()
        time.sleep(SYNC_MINUTES * 60)


# ---------------------------------------------------------------- web server

def load_page():
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, "page.html")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read()
    return PAGE


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "charset" not in ctype else ""))
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def _route(self, method):
        u = urllib.parse.urlsplit(self.path)
        path = u.path.rstrip("/") or "/"
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        body = {}
        if method == "POST":
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                body = json.loads(self.rfile.read(min(n, 100_000)) or b"{}")
        try:
            if path == "/" and method == "GET":
                return self._send(200, load_page(), "text/html")
            if path == "/health":
                return self._send(200, "OK", "text/plain")
            if path == "/api/rows":
                return self._send(200, {"rows": rows()})
            if path == "/api/foryou":
                return self._send(200, for_you())
            if path == "/api/meta":
                return self._send(200, {**meta(), "ai": ai_enabled(), "aiModel": ai_model() if ai_enabled() else None})
            if path == "/api/discover":
                return self._send(200, discover(q))
            if path == "/api/search":
                return self._send(200, search(q.get("q", ""), q.get("kind", "tv")))
            if path == "/api/requests":
                return self._send(200, all_requests())
            if path == "/api/requests/sync" and method == "POST":
                sync_collection()
                return self._send(200, {"sync": {**_sync, "enabled": jellyfin_enabled()}})
            if path == "/api/movies/rows":
                return self._send(200, {"rows": movie_rows()})
            if path == "/api/movies/browse":
                return self._send(200, movie_browse(q))
            if path == "/api/movie":
                return self._send(200, movie_details(int(q["id"])))
            if path == "/api/movie/similar":
                return self._send(200, movie_similar(int(q["id"])))
            if path == "/api/similar":
                return self._send(200, similar(int(q["id"])))
            if path == "/api/show":
                return self._send(200, details(int(q["id"])))
            if path == "/api/describe" and method == "POST":
                return self._send(200, describe(str(body.get("text", ""))[:1000], body.get("hideLibrary") is True))
            if path == "/api/request" and method == "POST":
                if body.get("kind") == "movie":
                    return self._send(200, request_movie(int(body["id"])))
                return self._send(200, request_show(int(body["id"]), body.get("seasons", "all")))
            return self._send(404, {"error": "not found"})
        except SeerrError as e:
            return self._send(e.status if 400 <= e.status < 600 else 502, {"error": str(e)})
        except (KeyError, ValueError) as e:
            return self._send(400, {"error": f"bad request: {e}"})
        except Exception as e:  # noqa: BLE001
            print(f"error {method} {self.path}: {e!r}", flush=True)
            return self._send(500, {"error": str(e)})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def log_message(self, *a):
        pass


PAGE = "<!doctype html><title>TV Discover</title><p>page.html is missing.</p>"

if __name__ == "__main__":
    print(f"TV Discover {VERSION} on :{PORT}, Seerr {SEERR_URL}, region {REGION}", flush=True)
    threading.Thread(target=sync_loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
