#!/usr/bin/env python3
"""
playlist_concerts.py

Takes a Spotify playlist link and prints upcoming concerts for the artists on it,
as two lists (max 10 entries each):
  1. Sorted by date (soonest first)
  2. Sorted by straight-line distance from the user (miles, nearest first)

(Spotify 2026 rules): Spotify only returns playlist contents for playlists
that the logged-in Spotify account OWNS or COLLABORATES ON. To use someone else's
playlist, add its songs to a new playlist of your own and use that playlist's link.

"""

import argparse
import json
import math
import os
import re
import secrets
import sys
import time
import webbrowser
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
# Load keys from a .env file sitting next to this script (works from any directory).
load_dotenv(BASE_DIR / ".env")

SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API = "https://api.spotify.com/v1"
SPOTIFY_SCOPES = "playlist-read-private playlist-read-collaborative"
SPOTIFY_REDIRECT_URI = os.environ.get("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback")
TOKEN_CACHE = BASE_DIR / ".spotify_token.json"
LOGIN_TIMEOUT_SECONDS = 180

TICKETMASTER_EVENTS = "https://app.ticketmaster.com/discovery/v2/events.json"

MAX_RESULTS = 10          # entries per output list
MAX_ARTISTS = 40          # most-frequent playlist artists to look up (bounds API usage)
EARTH_RADIUS_MILES = 3958.8
REQUEST_TIMEOUT = 15


# --------------------------------------------------------------------------- #
# Spotify login (authorization code flow with a saved refresh token)
# --------------------------------------------------------------------------- #
def _spotify_credentials() -> tuple[str, str]:
    client_id = os.environ.get("SPOTIFY_CLIENT_ID")
    client_secret = os.environ.get("SPOTIFY_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError(
            "Missing SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET. Add them to your .env file."
        )
    return client_id, client_secret


def _spotify_error(resp: requests.Response) -> str:
    """Pull Spotify's own error message out of a response, if there is one"""
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:200] or f"HTTP {resp.status_code}"
    err = body.get("error")
    if isinstance(err, dict):
        return err.get("message") or f"HTTP {resp.status_code}"
    if err:
        return f"{err}: {body.get('error_description', '')}".strip(": ")
    return f"HTTP {resp.status_code}"


class _CallbackHandler(BaseHTTPRequestHandler):
    """Receives the redirect from Spotify after the user approves access"""

    result: dict = {}

    def do_GET(self):  # noqa: N802 (http.server naming)
        parsed = urlparse(self.path)
        if parsed.path != urlparse(SPOTIFY_REDIRECT_URI).path:
            self.send_response(404)
            self.end_headers()
            return
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        _CallbackHandler.result = params
        ok = "code" in params
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        msg = (
            "Spotify connected. You can close this tab and return to the terminal."
            if ok
            else "Spotify login failed. Return to the terminal for details."
        )
        self.wfile.write(f"<html><body style='font-family:sans-serif'><h3>{msg}</h3></body></html>".encode())

    def log_message(self, *args):  # silence request logging
        pass


def _save_tokens(data: dict, previous_refresh: str | None = None) -> dict:
    tokens = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token") or previous_refresh,
        "expires_at": time.time() + int(data.get("expires_in", 3600)) - 60,
    }
    TOKEN_CACHE.write_text(json.dumps(tokens))
    try:
        TOKEN_CACHE.chmod(0o600)  # owner-only; ignored on platforms that don't support it
    except OSError:
        pass
    return tokens


def _interactive_login() -> dict:
    client_id, client_secret = _spotify_credentials()
    state = secrets.token_urlsafe(16)
    auth_url = SPOTIFY_AUTH_URL + "?" + urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": SPOTIFY_REDIRECT_URI,
            "scope": SPOTIFY_SCOPES,
            "state": state,
        }
    )

    redirect = urlparse(SPOTIFY_REDIRECT_URI)
    try:
        server = HTTPServer((redirect.hostname, redirect.port), _CallbackHandler)
    except OSError as exc:
        raise RuntimeError(
            f"Could not listen on {redirect.hostname}:{redirect.port} for the Spotify login "
            f"callback ({exc}). Is another program using that port?"
        )
    server.timeout = 2
    _CallbackHandler.result = {}

    print("Opening your browser to connect Spotify...", file=sys.stderr)
    print(f"If it doesn't open, visit this URL manually:\n{auth_url}\n", file=sys.stderr)
    webbrowser.open(auth_url)

    deadline = time.time() + LOGIN_TIMEOUT_SECONDS
    while not _CallbackHandler.result and time.time() < deadline:
        server.handle_request()
    server.server_close()

    result = _CallbackHandler.result
    if not result:
        raise RuntimeError("Spotify login timed out. Run again and approve access in the browser.")
    if result.get("error"):
        raise RuntimeError(f"Spotify login was not completed: {result['error']}")
    if result.get("state") != state:
        raise RuntimeError("Spotify login failed a security check (state mismatch). Try again.")

    resp = requests.post(
        SPOTIFY_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": result["code"],
            "redirect_uri": SPOTIFY_REDIRECT_URI,
        },
        auth=(client_id, client_secret),
        timeout=REQUEST_TIMEOUT,
    )
    if not resp.ok:
        raise RuntimeError(f"Spotify token exchange failed: {_spotify_error(resp)}")
    return _save_tokens(resp.json())


def get_spotify_token(force_login: bool = False) -> str:
    """Returns a valid user access token, refreshing or logging in as needed"""
    if not force_login and TOKEN_CACHE.exists():
        try:
            tokens = json.loads(TOKEN_CACHE.read_text())
        except (ValueError, OSError):
            tokens = {}

        if tokens.get("access_token") and tokens.get("expires_at", 0) > time.time():
            return tokens["access_token"]

        if tokens.get("refresh_token"):
            client_id, client_secret = _spotify_credentials()
            resp = requests.post(
                SPOTIFY_TOKEN_URL,
                data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]},
                auth=(client_id, client_secret),
                timeout=REQUEST_TIMEOUT,
            )
            if resp.ok:
                return _save_tokens(resp.json(), tokens["refresh_token"])["access_token"]
            print("Saved Spotify login expired; logging in again.", file=sys.stderr)

    return _interactive_login()["access_token"]


# --------------------------------------------------------------------------- #
# Spotify playlist
# --------------------------------------------------------------------------- #
def parse_playlist_id(link: str) -> str:
    """Accepts a URL, a spotify:playlist:<id> URI, or a bare ID"""
    link = link.strip()
    match = re.search(r"playlist[/:]([A-Za-z0-9]{22})", link)
    if match:
        return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9]{22}", link):
        return link
    raise ValueError("Could not find a Spotify playlist ID in that link")


def _first_playlist_page(playlist_id: str, headers: dict) -> dict:
    # Spotify renamed this endpoint from /tracks to /items in 2026; try new, then old.
    last_resp = None
    for suffix in ("items", "tracks"):
        resp = requests.get(
            f"{SPOTIFY_API}/playlists/{playlist_id}/{suffix}",
            headers=headers,
            params={"limit": 100},
            timeout=REQUEST_TIMEOUT,
        )
        if resp.ok:
            return resp.json()
        last_resp = resp
        if resp.status_code != 404:
            break

    detail = _spotify_error(last_resp)
    if last_resp.status_code == 401:
        raise RuntimeError(
            f"Spotify rejected the login token ({detail}). Run again with --login"
        )
    if last_resp.status_code in (403, 404):
        raise RuntimeError(
            f"Spotify wouldn't return that playlist's songs ({detail}). Under Spotify's 2026 "
            "rules this only works for playlists owned or collaborated on by the account you "
            "logged in with. Copy the songs into a playlist of your own and use that link. "
            "(If you logged in with a different Spotify account, run again with --login.)"
        )
    raise RuntimeError(f"Spotify error {last_resp.status_code}: {detail}")


def get_playlist_artists(playlist_id: str, token: str) -> list[str]:
    """Returns artist names ordered by how often they appear in the playlist"""
    headers = {"Authorization": f"Bearer {token}"}
    counts: Counter = Counter()
    page = _first_playlist_page(playlist_id, headers)

    while True:
        for entry in page.get("items", []):
            # Entry key was "track" historically; Spotify now uses "item".
            track = entry.get("item") or entry.get("track")
            if not track or track.get("is_local") or track.get("type") == "episode":
                continue
            for artist in track.get("artists", []):
                name = artist.get("name")
                if name:
                    counts[name] += 1
        next_url = page.get("next")
        if not next_url:
            break
        r = requests.get(next_url, headers=headers, timeout=REQUEST_TIMEOUT)
        if not r.ok:
            raise RuntimeError(f"Spotify error {r.status_code}: {_spotify_error(r)}")
        page = r.json()

    return [name for name, _ in counts.most_common()]


# --------------------------------------------------------------------------- #
# Concerts (Ticketmaster Discovery API)
# --------------------------------------------------------------------------- #
def _normalize(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def fetch_artist_events(artist: str, api_key: str) -> list[dict]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    params = {
        "apikey": api_key,
        "keyword": artist,
        "classificationName": "music",
        "startDateTime": now,
        "sort": "date,asc",
        "size": 50,
    }
    resp = requests.get(TICKETMASTER_EVENTS, params=params, timeout=REQUEST_TIMEOUT)
    if resp.status_code == 429:
        time.sleep(1.5)
        resp = requests.get(TICKETMASTER_EVENTS, params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    events = resp.json().get("_embedded", {}).get("events", [])

    target = _normalize(artist)
    concerts = []
    for ev in events:
        # Keyword search is fuzzy, so keep only events where the artist is billed.
        attractions = ev.get("_embedded", {}).get("attractions", [])
        if not any(_normalize(a.get("name", "")) == target for a in attractions):
            continue

        venues = ev.get("_embedded", {}).get("venues", [])
        venue = venues[0] if venues else {}
        city = venue.get("city", {}).get("name", "")
        state = venue.get("state", {}).get("stateCode", "")
        country = venue.get("country", {}).get("countryCode", "")
        location = ", ".join(p for p in (city, state, country) if p) or "Unknown"

        loc = venue.get("location", {})
        try:
            lat, lon = float(loc["latitude"]), float(loc["longitude"])
        except (KeyError, TypeError, ValueError):
            lat = lon = None

        start = ev.get("dates", {}).get("start", {})
        date_str = start.get("localDate")
        if not date_str:
            continue

        concerts.append(
            {
                "id": ev.get("id"),
                "artist": artist,
                "date": date_str,
                "time": start.get("localTime"),
                "location": location,
                "venue": venue.get("name", "Unknown venue"),
                "lat": lat,
                "lon": lon,
                "url": ev.get("url"),
            }
        )
    return concerts


def collect_concerts(artists: list[str], api_key: str) -> list[dict]:
    seen_ids = set()
    all_concerts = []
    for artist in artists[:MAX_ARTISTS]:
        try:
            events = fetch_artist_events(artist, api_key)
        except requests.RequestException as exc:
            print(f"warning: lookup failed for {artist}: {exc}", file=sys.stderr)
            continue
        for ev in events:
            if ev["id"] in seen_ids:
                continue
            seen_ids.add(ev["id"])
            all_concerts.append(ev)
        time.sleep(0.25)  # stay under Ticketmaster's 5 requests/second limit
    return all_concerts


# --------------------------------------------------------------------------- #
# Location + distance
# --------------------------------------------------------------------------- #
def _parse_lat_lon_fields(data: dict) -> tuple[float, float]:
    if data.get("success") is False or data.get("error"):
        raise ValueError("lookup refused")
    return float(data["latitude"]), float(data["longitude"])


def _parse_ipinfo(data: dict) -> tuple[float, float]:
    lat, lon = data["loc"].split(",")
    return float(lat), float(lon)


def get_user_location(client_ip: str | None = None) -> tuple[float, float]:
    """
    Approximate lat/lon from IP geolocation, trying several free services in turn.
    Omit client_ip to use this machine's public IP.
    """
    ip = client_ip or ""
    providers = [
        (f"https://ipwho.is/{ip}", _parse_lat_lon_fields),
        (f"https://ipinfo.io/{ip + '/' if ip else ''}json", _parse_ipinfo),
        (f"https://ipapi.co/{ip + '/' if ip else ''}json/", _parse_lat_lon_fields),
    ]
    headers = {"User-Agent": "playlist-concerts/1.0"}
    for url, parse in providers:
        try:
            resp = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            return parse(resp.json())
        except (requests.RequestException, ValueError, KeyError, TypeError):
            continue
    raise RuntimeError(
        "Could not determine your location automatically (the IP lookup services refused "
        "or were unreachable). Pass it manually, e.g.  --lat 37.23 --lon -80.42"
    )


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle (straight-line over the Earth's surface) distance in miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def build_concert_lists(
    playlist_link: str,
    user_lat: float | None = None,
    user_lon: float | None = None,
    client_ip: str | None = None,
    force_login: bool = False,
) -> dict:
    ticketmaster_key = os.environ.get("TICKETMASTER_API_KEY")
    if not ticketmaster_key:
        raise RuntimeError("Missing TICKETMASTER_API_KEY. Add it to your .env file.")

    playlist_id = parse_playlist_id(playlist_link)

    # Resolve location first so a failure shows up immediately, not after the slow lookups.
    if user_lat is None or user_lon is None:
        user_lat, user_lon = get_user_location(client_ip)

    token = get_spotify_token(force_login)
    artists = get_playlist_artists(playlist_id, token)
    if not artists:
        raise RuntimeError("No artists found on that playlist.")

    concerts = collect_concerts(artists, ticketmaster_key)

    for c in concerts:
        if c["lat"] is not None:
            c["distance_miles"] = round(haversine_miles(user_lat, user_lon, c["lat"], c["lon"]), 1)
        else:
            c["distance_miles"] = None

    by_date = sorted(concerts, key=lambda c: (c["date"], c["time"] or ""))[:MAX_RESULTS]
    by_location = sorted(
        (c for c in concerts if c["distance_miles"] is not None),
        key=lambda c: c["distance_miles"],
    )[:MAX_RESULTS]

    return {
        "artists_checked": min(len(artists), MAX_ARTISTS),
        "total_concerts_found": len(concerts),
        "user_location": {"lat": user_lat, "lon": user_lon},
        "by_date": by_date,
        "by_location": by_location,
    }


def print_list(title: str, concerts: list[dict], show_distance: bool = False) -> None:
    print(f"\n=== {title} ===")
    if not concerts:
        print("  No upcoming concerts found.")
        return
    for i, c in enumerate(concerts, 1):
        print(f"{i:>2}. Artist:   {c['artist']}")
        print(f"    Date:     {c['date']}" + (f" {c['time'][:5]}" if c["time"] else ""))
        print(f"    Location: {c['location']}")
        print(f"    Venue:    {c['venue']}")
        if show_distance:
            print(f"    Distance: {c['distance_miles']} mi")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Upcoming concerts for artists on a Spotify playlist.")
    parser.add_argument("playlist", help="Spotify playlist link, URI, or ID (must be owned/collaborated on by your account)")
    parser.add_argument("--lat", type=float, help="Your latitude (skips IP geolocation)")
    parser.add_argument("--lon", type=float, help="Your longitude (skips IP geolocation)")
    parser.add_argument("--ip", help="Client IP to geolocate (defaults to this machine's IP)")
    parser.add_argument("--json", action="store_true", help="Output JSON instead of text")
    parser.add_argument("--login", action="store_true", help="Force a fresh Spotify login")
    args = parser.parse_args()

    if (args.lat is None) != (args.lon is None):
        parser.error("--lat and --lon must be provided together")

    try:
        result = build_concert_lists(args.playlist, args.lat, args.lon, args.ip, args.login)
    except (RuntimeError, ValueError, requests.RequestException) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(json.dumps(result, indent=2))
        return

    loc = result["user_location"]
    print(
        f"Checked {result['artists_checked']} artists, found "
        f"{result['total_concerts_found']} upcoming concerts. "
        f"Your location: {loc['lat']:.3f}, {loc['lon']:.3f}"
    )
    print_list("Upcoming concerts by date", result["by_date"])
    print_list("Upcoming concerts by distance (straight-line miles)", result["by_location"], show_distance=True)


if __name__ == "__main__":
    print("Loading...")
    main()