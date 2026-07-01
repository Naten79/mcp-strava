import json
import os
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, urlencode
import httpx
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from garminconnect import Garmin

load_dotenv()

# ─── CONFIG ───────────────────────────────────────────────────────────────────
CLIENT_ID     = os.environ["STRAVA_CLIENT_ID"]
CLIENT_SECRET = os.environ["STRAVA_CLIENT_SECRET"]
REDIRECT_URI  = "http://localhost:8765/callback"
TOKEN_FILE    = os.path.join(os.path.dirname(os.path.abspath(__file__)), "strava_token.json")
GARTH_DIR     = os.path.join(os.path.dirname(os.path.abspath(__file__)), "garth_tokens")
# ──────────────────────────────────────────────────────────────────────────────

mcp = FastMCP("Sports Coach")

# ─── AUTH ─────────────────────────────────────────────────────────────────────

def save_token(token_data: dict):
    with open(TOKEN_FILE, "w") as f:
        json.dump(token_data, f)

def load_token() -> dict | None:
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE) as f:
            return json.load(f)
    return None

def refresh_token(token_data: dict) -> dict:
    resp = httpx.post("https://www.strava.com/oauth/token", data={
        "client_id":     CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type":    "refresh_token",
        "refresh_token": token_data["refresh_token"],
    })
    new_token = resp.json()
    save_token(new_token)
    return new_token

def get_valid_token() -> dict | None:
    import time
    token = load_token()
    if not token:
        return None
    if token.get("expires_at", 0) < time.time():
        token = refresh_token(token)
    return token

def strava_get(endpoint: str, params: dict = {}) -> dict:
    token = get_valid_token()
    if not token:
        return {"error": "Non authentifié. Utilise l'outil `authenticate` d'abord."}
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    resp = httpx.get(f"https://www.strava.com/api/v3/{endpoint}",
                     headers=headers, params=params)
    return resp.json()

# ─── OAUTH FLOW ───────────────────────────────────────────────────────────────

class OAuthHandler(BaseHTTPRequestHandler):
    auth_code = None

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/callback":
            params = parse_qs(parsed.query)
            OAuthHandler.auth_code = params.get("code", [None])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<h2>Authentification Strava reussie ! Vous pouvez fermer cet onglet.</h2>")

    def log_message(self, *args):
        pass  # silence les logs HTTP

def run_oauth_flow() -> str | None:
    server = HTTPServer(("localhost", 8765), OAuthHandler)
    OAuthHandler.auth_code = None

    params = urlencode({
        "client_id":     CLIENT_ID,
        "redirect_uri":  REDIRECT_URI,
        "response_type": "code",
        "scope":         "read,activity:read_all",
    })
    auth_url = f"https://www.strava.com/oauth/authorize?{params}"
    webbrowser.open(auth_url)

    # Attend le callback (timeout 120s)
    server.timeout = 120
    while OAuthHandler.auth_code is None:
        server.handle_request()

    return OAuthHandler.auth_code

# ─── OUTILS MCP ───────────────────────────────────────────────────────────────

@mcp.tool()
def authenticate() -> str:
    """Connecte ton compte Strava via OAuth. À lancer une seule fois."""
    if get_valid_token():
        return "Déjà authentifié !"

    code = run_oauth_flow()
    if not code:
        return "Échec de l'authentification."

    resp = httpx.post("https://www.strava.com/oauth/token", data={
        "client_id":     CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "code":          code,
        "grant_type":    "authorization_code",
    })
    token_data = resp.json()
    save_token(token_data)
    athlete = token_data.get("athlete", {})
    return f"Authentifié en tant que {athlete.get('firstname', '')} {athlete.get('lastname', '')} !"

@mcp.tool()
def get_athlete() -> str:
    """Récupère ton profil Strava (nom, localisation, stats globales)."""
    data = strava_get("athlete")
    if "error" in data:
        return data["error"]
    return (
        f"Athlète : {data.get('firstname')} {data.get('lastname')}\n"
        f"Ville : {data.get('city')}, {data.get('country')}\n"
        f"Followers : {data.get('follower_count')} | Following : {data.get('friend_count')}\n"
        f"FTP : {data.get('ftp')} w | Poids : {data.get('weight')} kg"
    )

@mcp.tool()
def get_recent_activities(nb: int = 10) -> str:
    """
    Récupère les dernières activités Strava.
    nb : nombre d'activités à récupérer (défaut 10, max 50)
    """
    activities = strava_get("athlete/activities", {"per_page": min(nb, 50)})
    if isinstance(activities, dict) and "error" in activities:
        return activities["error"]

    lines = []
    for a in activities:
        dist_km = round(a.get("distance", 0) / 1000, 2)
        duration_min = round(a.get("moving_time", 0) / 60, 1)
        avg_hr = a.get("average_heartrate", "N/A")
        elev = a.get("total_elevation_gain", 0)
        date = a.get("start_date_local", "")[:10]
        lines.append(
            f"[{date}] {a['type']} — {dist_km} km en {duration_min} min | "
            f"FC moy: {avg_hr} bpm | D+: {elev} m | {a['name']}"
        )
    return "\n".join(lines) if lines else "Aucune activité trouvée."

@mcp.tool()
def get_weekly_summary() -> str:
    """Résumé de la semaine en cours : volume, temps, types d'activités."""
    from datetime import datetime, timedelta
    import time

    now = datetime.now()
    start_of_week = now - timedelta(days=now.weekday())
    start_ts = int(start_of_week.replace(hour=0, minute=0, second=0).timestamp())

    activities = strava_get("athlete/activities", {
        "after": start_ts,
        "per_page": 50
    })
    if isinstance(activities, dict) and "error" in activities:
        return activities["error"]

    total_km = 0
    total_min = 0
    types: dict[str, int] = {}

    for a in activities:
        total_km  += a.get("distance", 0) / 1000
        total_min += a.get("moving_time", 0) / 60
        t = a.get("type", "Autre")
        types[t] = types.get(t, 0) + 1

    type_str = ", ".join(f"{v}x {k}" for k, v in types.items())
    return (
        f"Semaine du {start_of_week.strftime('%d/%m')} :\n"
        f"  Volume total : {round(total_km, 1)} km\n"
        f"  Temps total  : {round(total_min / 60, 1)} h\n"
        f"  Activités    : {len(activities)} ({type_str})"
    )

@mcp.tool()
def get_activity_detail(activity_id: int) -> str:
    """Détail complet d'une activité (allure, FC, puissance, segments...)."""
    a = strava_get(f"activities/{activity_id}")
    if "error" in a:
        return a["error"]

    dist_km   = round(a.get("distance", 0) / 1000, 2)
    duration  = round(a.get("moving_time", 0) / 60, 1)
    avg_speed = round(a.get("average_speed", 0) * 3.6, 1)
    avg_hr    = a.get("average_heartrate", "N/A")
    max_hr    = a.get("max_heartrate", "N/A")
    avg_watts = a.get("average_watts", "N/A")
    elev      = a.get("total_elevation_gain", 0)
    calories  = a.get("calories", "N/A")
    suffer    = a.get("suffer_score", "N/A")

    return (
        f"{a['name']} ({a['type']}) — {a['start_date_local'][:10]}\n"
        f"  Distance    : {dist_km} km\n"
        f"  Durée       : {duration} min\n"
        f"  Vitesse moy : {avg_speed} km/h\n"
        f"  FC moy/max  : {avg_hr} / {max_hr} bpm\n"
        f"  Puissance   : {avg_watts} w\n"
        f"  Dénivelé +  : {elev} m\n"
        f"  Calories    : {calories} kcal\n"
        f"  Suffer score: {suffer}"
    )

# ─── GARMIN AUTH ──────────────────────────────────────────────────────────────

def get_garmin_client() -> Garmin | None:
    token_file = os.path.join(GARTH_DIR, "garmin_tokens.json")
    if not os.path.exists(token_file):
        return None
    try:
        client = Garmin()
        client.login(tokenstore=GARTH_DIR)
        return client
    except Exception:
        return None

# ─── OUTILS MCP GARMIN ────────────────────────────────────────────────────────

@mcp.tool()
def garmin_status() -> str:
    """Vérifie si le compte Garmin est connecté. Si non, indique comment s'authentifier."""
    client = get_garmin_client()
    if not client:
        return (
            "Non authentifié Garmin.\n"
            "Lance cette commande dans ton terminal (tes identifiants restent locaux) :\n\n"
            "    uv run garmin_login.py\n\n"
            "Chemin du projet : " + os.path.dirname(os.path.abspath(__file__))
        )
    try:
        name = client.get_full_name()
        return f"Garmin connecté : {name}"
    except Exception as e:
        return f"Token expiré ou invalide. Relance garmin_login.py. ({e})"

@mcp.tool()
def get_garmin_activities(nb: int = 10) -> str:
    """Récupère les dernières activités Garmin Connect. nb : nombre (défaut 10, max 50)."""
    client = get_garmin_client()
    if not client:
        return "Non authentifié Garmin. Utilise authenticate_garmin d'abord."

    activities = client.get_activities(0, min(nb, 50))
    lines = []
    for a in activities:
        dist_km = round((a.get("distance") or 0) / 1000, 2)
        duration_min = round((a.get("duration") or 0) / 60, 1)
        avg_hr = a.get("averageHR", "N/A")
        elev = a.get("elevationGain", 0)
        date = (a.get("startTimeLocal") or "")[:10]
        sport = a.get("activityType", {}).get("typeKey", "?")
        name = a.get("activityName", "")
        lines.append(
            f"[{date}] {sport} — {dist_km} km en {duration_min} min | "
            f"FC moy: {avg_hr} bpm | D+: {elev} m | {name}"
        )
    return "\n".join(lines) if lines else "Aucune activité trouvée."

@mcp.tool()
def get_garmin_sleep(days: int = 7) -> str:
    """Données de sommeil Garmin des N derniers jours (total, profond, REM, score)."""
    from datetime import datetime, timedelta
    client = get_garmin_client()
    if not client:
        return "Non authentifié Garmin. Utilise authenticate_garmin d'abord."

    lines = []
    for i in range(days):
        date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        try:
            data = client.get_sleep_data(date)
            daily = data.get("dailySleepDTO", {})
            total_h = round((daily.get("sleepTimeSeconds") or 0) / 3600, 1)
            deep_h  = round((daily.get("deepSleepSeconds") or 0) / 3600, 1)
            rem_h   = round((daily.get("remSleepSeconds") or 0) / 3600, 1)
            score   = (daily.get("sleepScores") or {}).get("overall", {}).get("value", "N/A")
            lines.append(f"[{date}] Total: {total_h}h | Profond: {deep_h}h | REM: {rem_h}h | Score: {score}")
        except Exception:
            lines.append(f"[{date}] Données indisponibles")
    return "\n".join(lines)

@mcp.tool()
def get_garmin_body_battery(days: int = 7) -> str:
    """Body Battery Garmin des N derniers jours (charge/décharge)."""
    from datetime import datetime, timedelta
    client = get_garmin_client()
    if not client:
        return "Non authentifié Garmin. Utilise authenticate_garmin d'abord."

    end   = datetime.now().strftime("%Y-%m-%d")
    start = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    try:
        data = client.get_body_battery(start, end)
        lines = []
        for day in data:
            lines.append(
                f"[{day.get('date', '?')}] "
                f"Chargé: {day.get('charged', 'N/A')} | Drainé: {day.get('drained', 'N/A')}"
            )
        return "\n".join(lines) if lines else "Données indisponibles."
    except Exception as e:
        return f"Erreur body battery : {e}"

@mcp.tool()
def get_garmin_hrv(days: int = 7) -> str:
    """Variabilité cardiaque (HRV) Garmin des N derniers jours."""
    from datetime import datetime, timedelta
    client = get_garmin_client()
    if not client:
        return "Non authentifié Garmin. Utilise authenticate_garmin d'abord."

    lines = []
    for i in range(days):
        date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        try:
            data    = client.get_hrv_data(date)
            summary = data.get("hrvSummary", {})
            lines.append(
                f"[{date}] HRV nuit: {summary.get('lastNight', 'N/A')} ms | "
                f"Moy. semaine: {summary.get('weeklyAvg', 'N/A')} ms | "
                f"Statut: {summary.get('status', 'N/A')}"
            )
        except Exception:
            lines.append(f"[{date}] HRV indisponible")
    return "\n".join(lines)

# ─── LANCEMENT ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run(transport="stdio")