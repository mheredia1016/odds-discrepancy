import os
import asyncio
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional
from collections import defaultdict

import aiohttp
import discord
from discord.ext import tasks

# ============================================================
# ENV CONFIG
# ============================================================

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
DISCORD_CHANNEL_ID = int(os.getenv("DISCORD_CHANNEL_ID", "0"))
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "").strip()

SPORT_KEYS = [
    s.strip() for s in os.getenv(
        "SPORT_KEYS",
        "basketball_nba,baseball_mlb,americanfootball_nfl,icehockey_nhl"
    ).split(",") if s.strip()
]

REGIONS = os.getenv("ODDS_REGIONS", "us").strip()
BOOKMAKERS = [
    s.strip() for s in os.getenv(
        "ODDS_BOOKMAKERS",
        "draftkings,fanduel,betmgm,espnbet,caesars,fliff"
    ).split(",") if s.strip()
]

FEATURED_MARKETS = [
    s.strip() for s in os.getenv(
        "FEATURED_MARKETS",
        "h2h,spreads,totals"
    ).split(",") if s.strip()
]

EXTRA_MARKETS = [
    s.strip() for s in os.getenv(
        "EXTRA_MARKETS",
        ",".join([
            "alternate_spreads",
            "alternate_totals",
            "player_points",
            "player_rebounds",
            "player_assists",
            "player_threes",
            "player_points_alternate",
            "player_rebounds_alternate",
            "player_assists_alternate",
            "player_threes_alternate",
            "player_shots_on_goal",
            "player_goals",
            "player_shots_on_goal_alternate",
            "player_goal_scorer_anytime",
            "batter_hits",
            "batter_total_bases",
            "batter_home_runs",
            "batter_rbis",
            "batter_runs_scored",
            "pitcher_strikeouts",
            "batter_hits_alternate",
            "batter_total_bases_alternate",
            "batter_home_runs_alternate",
            "pitcher_strikeouts_alternate",
            "player_pass_tds",
            "player_pass_yds",
            "player_rush_yds",
            "player_reception_yds",
            "player_receptions",
            "player_anytime_td",
            "player_pass_yds_alternate",
            "player_rush_yds_alternate",
            "player_reception_yds_alternate",
        ])
    ).split(",") if s.strip()
]

FEATURED_POLL_SECONDS = int(os.getenv("FEATURED_POLL_SECONDS", "90"))
EXTRA_POLL_SECONDS = int(os.getenv("EXTRA_POLL_SECONDS", "180"))

MIN_BOOKS_REQUIRED = int(os.getenv("MIN_BOOKS_REQUIRED", "3"))
PRICE_GAP_CENTS = float(os.getenv("PRICE_GAP_CENTS", "30"))
LINE_DIFF_POINTS = float(os.getenv("LINE_DIFF_POINTS", "1.5"))
CONSENSUS_MIN_OFFERS = int(os.getenv("CONSENSUS_MIN_OFFERS", "3"))
MAX_EVENT_HOURS_AHEAD = float(os.getenv("MAX_EVENT_HOURS_AHEAD", "36"))
ALERT_COOLDOWN_MINUTES = int(os.getenv("ALERT_COOLDOWN_MINUTES", "25"))
MAX_EVENTS_PER_SPORT_FOR_EXTRA = int(os.getenv("MAX_EVENTS_PER_SPORT_FOR_EXTRA", "20"))
REQUEST_SPACING_SECONDS = float(os.getenv("REQUEST_SPACING_SECONDS", "0.8"))

ODDS_API_BASE = "https://api.the-odds-api.com/v4"

# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s"
)
log = logging.getLogger("odds_discrepancy_bot")

# ============================================================
# DISCORD
# ============================================================

intents = discord.Intents.default()
client = discord.Client(intents=intents)

# ============================================================
# STATE
# ============================================================

last_alert_times: Dict[str, datetime] = {}
event_cache: Dict[str, dict] = {}
quota_state = {"remaining": None, "used": None}

# ============================================================
# HELPERS
# ============================================================

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def safe_float(value) -> Optional[float]:
    try:
        return float(value)
    except Exception:
        return None


def format_american(odds: float) -> str:
    val = int(round(float(odds)))
    return f"+{val}" if val > 0 else str(val)


def parse_commence_time(iso_str: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    except Exception:
        return None


def format_time(iso_str: str) -> str:
    dt = parse_commence_time(iso_str)
    if not dt:
        return iso_str
    return dt.strftime("%Y-%m-%d %I:%M %p UTC")


def event_is_soon_enough(event: dict) -> bool:
    dt = parse_commence_time(event.get("commence_time", ""))
    if not dt:
        return True
    delta_hours = (dt - now_utc()).total_seconds() / 3600
    return delta_hours <= MAX_EVENT_HOURS_AHEAD


def matchup_name(event: dict) -> str:
    away = event.get("away_team", "Away")
    home = event.get("home_team", "Home")
    return f"{away} @ {home}"


def cooldown_key(*parts: str) -> str:
    return "|".join(parts)


def in_cooldown(key: str) -> bool:
    ts = last_alert_times.get(key)
    if not ts:
        return False
    return (now_utc() - ts).total_seconds() < ALERT_COOLDOWN_MINUTES * 60


def mark_alert(key: str):
    last_alert_times[key] = now_utc()


def normalize_str(v) -> str:
    return str(v or "").strip()


def update_quota_from_headers(headers):
    quota_state["remaining"] = headers.get("x-requests-remaining")
    quota_state["used"] = headers.get("x-requests-used")


def get_deepest_link(book: dict = None, market: dict = None, outcome: dict = None) -> Optional[str]:
    objs = [outcome, market, book]
    for obj in objs:
        if not obj or not isinstance(obj, dict):
            continue

        for key in ("link", "url", "deepLink", "deep_link"):
            val = obj.get(key)
            if isinstance(val, str) and val.startswith("http"):
                return val

        links = obj.get("links")
        if isinstance(links, dict):
            for _, val in links.items():
                if isinstance(val, str) and val.startswith("http"):
                    return val
                if isinstance(val, dict):
                    for _, subval in val.items():
                        if isinstance(subval, str) and subval.startswith("http"):
                            return subval
        elif isinstance(links, list):
            for item in links:
                if isinstance(item, str) and item.startswith("http"):
                    return item
                if isinstance(item, dict):
                    for _, val in item.items():
                        if isinstance(val, str) and val.startswith("http"):
                            return val
    return None

# ============================================================
# API CALLS
# ============================================================

async def fetch_sport_featured_odds(session: aiohttp.ClientSession, sport_key: str) -> List[dict]:
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": REGIONS,
        "markets": ",".join(FEATURED_MARKETS),
        "oddsFormat": "american",
        "includeLinks": "true",
    }
    if BOOKMAKERS:
        params["bookmakers"] = ",".join(BOOKMAKERS)

    url = f"{ODDS_API_BASE}/sports/{sport_key}/odds"

    async with session.get(url, params=params, timeout=30) as resp:
        text = await resp.text()
        update_quota_from_headers(resp.headers)

        if resp.status != 200:
            log.error("Featured odds error %s for %s: %s", resp.status, sport_key, text[:400])
            return []

        try:
            data = await resp.json()
            log.info(
                "featured %s -> %d events | remaining=%s used=%s",
                sport_key, len(data), quota_state["remaining"], quota_state["used"]
            )
            return data
        except Exception:
            log.exception("Failed to parse featured JSON for %s", sport_key)
            return []


async def fetch_events(session: aiohttp.ClientSession, sport_key: str) -> List[dict]:
    params = {"apiKey": ODDS_API_KEY}
    url = f"{ODDS_API_BASE}/sports/{sport_key}/events"

    async with session.get(url, params=params, timeout=30) as resp:
        text = await resp.text()
        update_quota_from_headers(resp.headers)

        if resp.status != 200:
            log.error("Events error %s for %s: %s", resp.status, sport_key, text[:400])
            return []

        try:
            data = await resp.json()
            log.info(
                "events %s -> %d events | remaining=%s used=%s",
                sport_key, len(data), quota_state["remaining"], quota_state["used"]
            )
            return data
        except Exception:
            log.exception("Failed to parse events JSON for %s", sport_key)
            return []


async def fetch_event_extra_odds(
    session: aiohttp.ClientSession,
    sport_key: str,
    event_id: str,
    market_keys: List[str],
) -> Optional[dict]:
    if not market_keys:
        return None

    params = {
        "apiKey": ODDS_API_KEY,
        "regions": REGIONS,
        "markets": ",".join(market_keys),
        "oddsFormat": "american",
        "includeLinks": "true",
    }
    if BOOKMAKERS:
        params["bookmakers"] = ",".join(BOOKMAKERS)

    url = f"{ODDS_API_BASE}/sports/{sport_key}/events/{event_id}/odds"

    async with session.get(url, params=params, timeout=30) as resp:
        text = await resp.text()
        update_quota_from_headers(resp.headers)

        if resp.status != 200:
            log.warning("Event odds error %s for %s %s: %s", resp.status, sport_key, event_id, text[:300])
            return None

        try:
            return await resp.json()
        except Exception:
            log.exception("Failed to parse event odds JSON for %s %s", sport_key, event_id)
            return None

# ============================================================
# NORMALIZATION
# ============================================================

def build_exact_selection_key(market_key: str, outcome: dict) -> str:
    desc = normalize_str(outcome.get("description"))
    name = normalize_str(outcome.get("name"))
    point = outcome.get("point")
    point_part = "" if point is None else str(point)
    return f"{market_key}|{desc}|{name}|{point_part}"


def build_line_family_key(market_key: str, outcome: dict) -> str:
    desc = normalize_str(outcome.get("description"))
    name = normalize_str(outcome.get("name"))
    return f"{market_key}|{desc}|{name}"


def human_bet_label(market_key: str, outcome: dict) -> str:
    desc = normalize_str(outcome.get("description"))
    name = normalize_str(outcome.get("name"))
    point = outcome.get("point")

    if desc and point is not None:
        return f"{desc} {name} {point}"
    if desc and name:
        return f"{desc} {name}"
    if point is not None and name:
        return f"{name} {point}"
    return desc or name or market_key


def flatten_event_rows(event: dict) -> List[dict]:
    rows = []
    for book in event.get("bookmakers", []):
        book_title = book.get("title", "Book")

        for market in book.get("markets", []):
            market_key = normalize_str(market.get("key"))
            market_name = normalize_str(market.get("name")) or market_key

            for outcome in market.get("outcomes", []):
                price = safe_float(outcome.get("price"))
                if price is None:
                    continue

                row = {
                    "market_key": market_key,
                    "market_name": market_name,
                    "book": book_title,
                    "price": price,
                    "point": outcome.get("point"),
                    "name": normalize_str(outcome.get("name")),
                    "description": normalize_str(outcome.get("description")),
                    "book_obj": book,
                    "market_obj": market,
                    "outcome_obj": outcome,
                    "exact_key": build_exact_selection_key(market_key, outcome),
                    "line_family_key": build_line_family_key(market_key, outcome),
                    "label": human_bet_label(market_key, outcome),
                    "link": get_deepest_link(book, market, outcome),
                }
                rows.append(row)
    return rows

# ============================================================
# DETECTORS
# ============================================================

def detect_price_discrepancies(event: dict) -> List[dict]:
    rows = flatten_event_rows(event)
    grouped: Dict[str, List[dict]] = defaultdict(list)
    alerts = []

    for row in rows:
        grouped[row["exact_key"]].append(row)

    for offers in grouped.values():
        if len(offers) < CONSENSUS_MIN_OFFERS:
            continue

        best = max(offers, key=lambda x: x["price"])
        avg_price = sum(x["price"] for x in offers) / len(offers)
        gap = best["price"] - avg_price

        if gap >= PRICE_GAP_CENTS:
            alerts.append({
                "type": "price_gap",
                "market_key": best["market_key"],
                "market_name": best["market_name"],
                "label": best["label"],
                "best_book": best["book"],
                "best_price": best["price"],
                "avg_price": avg_price,
                "gap": gap,
                "link": best.get("link"),
            })

    return alerts


def better_line_direction(market_key: str, name: str) -> Optional[str]:
    lower_name = name.lower()

    if lower_name == "over":
        return "lower"
    if lower_name == "under":
        return "higher"
    if "spread" in market_key or "handicap" in market_key:
        return "higher"

    return None


def detect_line_discrepancies(event: dict) -> List[dict]:
    rows = flatten_event_rows(event)
    grouped: Dict[str, List[dict]] = defaultdict(list)
    alerts = []

    for row in rows:
        if row["point"] is None:
            continue
        grouped[row["line_family_key"]].append(row)

    for offers in grouped.values():
        if len(offers) < MIN_BOOKS_REQUIRED:
            continue

        direction = better_line_direction(offers[0]["market_key"], offers[0]["name"])
        if direction is None:
            continue

        valid_offers = [o for o in offers if safe_float(o["point"]) is not None]
        if len(valid_offers) < MIN_BOOKS_REQUIRED:
            continue

        if direction == "higher":
            best = max(valid_offers, key=lambda x: float(x["point"]))
            worst = min(valid_offers, key=lambda x: float(x["point"]))
            diff = float(best["point"]) - float(worst["point"])
        else:
            best = min(valid_offers, key=lambda x: float(x["point"]))
            worst = max(valid_offers, key=lambda x: float(x["point"]))
            diff = float(worst["point"]) - float(best["point"])

        if diff >= LINE_DIFF_POINTS:
            alerts.append({
                "type": "line_gap",
                "market_key": best["market_key"],
                "market_name": best["market_name"],
                "label": f"{best['description']} {best['name']}".strip() or best["label"],
                "best_book": best["book"],
                "best_point": best["point"],
                "best_price": best["price"],
                "worst_book": worst["book"],
                "worst_point": worst["point"],
                "worst_price": worst["price"],
                "diff": diff,
                "link": best.get("link"),
            })

    return alerts

# ============================================================
# EMBEDS
# ============================================================

def build_price_gap_embed(event: dict, sport_key: str, alert: dict) -> discord.Embed:
    embed = discord.Embed(
        title="🚨 Big Odds Discrepancy",
        description=matchup_name(event)
    )
    embed.add_field(name="Sport", value=event.get("sport_title", sport_key), inline=True)
    embed.add_field(name="Market", value=alert["market_name"], inline=True)
    embed.add_field(name="Bet", value=alert["label"], inline=False)
    embed.add_field(name="Best Book", value=alert["best_book"], inline=True)
    embed.add_field(name="Best Price", value=format_american(alert["best_price"]), inline=True)
    embed.add_field(name="Consensus Avg", value=f"{alert['avg_price']:.1f}", inline=True)
    embed.add_field(name="Gap", value=f"{alert['gap']:.1f} cents", inline=True)
    embed.add_field(name="Start", value=format_time(event.get("commence_time", "")), inline=False)
    if alert.get("link"):
        embed.add_field(name="Bet Link", value=f"[Open Sportsbook]({alert['link']})", inline=False)
    if quota_state["remaining"] is not None:
        embed.set_footer(text=f"API remaining: {quota_state['remaining']}")
    return embed


def build_line_gap_embed(event: dict, sport_key: str, alert: dict) -> discord.Embed:
    embed = discord.Embed(
        title="📊 Big Line Discrepancy",
        description=matchup_name(event)
    )
    embed.add_field(name="Sport", value=event.get("sport_title", sport_key), inline=True)
    embed.add_field(name="Market", value=alert["market_name"], inline=True)
    embed.add_field(name="Bet", value=alert["label"], inline=False)
    embed.add_field(
        name="Best Number",
        value=f"{alert['best_point']} ({format_american(alert['best_price'])}) at {alert['best_book']}",
        inline=False
    )
    embed.add_field(
        name="Worst Number",
        value=f"{alert['worst_point']} ({format_american(alert['worst_price'])}) at {alert['worst_book']}",
        inline=False
    )
    embed.add_field(name="Difference", value=f"{alert['diff']:.1f}", inline=True)
    embed.add_field(name="Start", value=format_time(event.get("commence_time", "")), inline=False)
    if alert.get("link"):
        embed.add_field(name="Bet Link", value=f"[Open Sportsbook]({alert['link']})", inline=False)
    if quota_state["remaining"] is not None:
        embed.set_footer(text=f"API remaining: {quota_state['remaining']}")
    return embed

# ============================================================
# ALERT PIPELINE
# ============================================================

async def send_alert_if_new(channel: discord.TextChannel, key: str, embed: discord.Embed):
    if in_cooldown(key):
        return
    await channel.send(embed=embed)
    mark_alert(key)


async def process_event(channel: discord.TextChannel, sport_key: str, event: dict):
    if not event.get("id"):
        return
    if not event_is_soon_enough(event):
        return
    if len(event.get("bookmakers", [])) < MIN_BOOKS_REQUIRED:
        return

    price_alerts = detect_price_discrepancies(event)
    line_alerts = detect_line_discrepancies(event)

    for alert in price_alerts:
        key = cooldown_key(
            "price",
            sport_key,
            str(event["id"]),
            alert["market_key"],
            alert["label"],
            alert["best_book"],
        )
        embed = build_price_gap_embed(event, sport_key, alert)
        await send_alert_if_new(channel, key, embed)

    for alert in line_alerts:
        key = cooldown_key(
            "line",
            sport_key,
            str(event["id"]),
            alert["market_key"],
            alert["label"],
            alert["best_book"],
            str(alert["best_point"]),
        )
        embed = build_line_gap_embed(event, sport_key, alert)
        await send_alert_if_new(channel, key, embed)

# ============================================================
# POLLERS
# ============================================================

@tasks.loop(seconds=FEATURED_POLL_SECONDS)
async def poll_featured_loop():
    channel = client.get_channel(DISCORD_CHANNEL_ID)
    if channel is None:
        log.error("Discord channel not found: %s", DISCORD_CHANNEL_ID)
        return

    async with aiohttp.ClientSession() as session:
        for sport_key in SPORT_KEYS:
            try:
                events = await fetch_sport_featured_odds(session, sport_key)

                for event in events:
                    event_id = event.get("id")
                    if event_id:
                        event_cache[event_id] = {
                            "id": event_id,
                            "sport_key": sport_key,
                            "sport_title": event.get("sport_title", sport_key),
                            "commence_time": event.get("commence_time"),
                            "home_team": event.get("home_team"),
                            "away_team": event.get("away_team"),
                        }

                    await process_event(channel, sport_key, event)

                await asyncio.sleep(REQUEST_SPACING_SECONDS)
            except Exception:
                log.exception("featured poll failed for %s", sport_key)


@tasks.loop(seconds=EXTRA_POLL_SECONDS)
async def poll_extra_loop():
    channel = client.get_channel(DISCORD_CHANNEL_ID)
    if channel is None:
        log.error("Discord channel not found: %s", DISCORD_CHANNEL_ID)
        return

    async with aiohttp.ClientSession() as session:
        for sport_key in SPORT_KEYS:
            try:
                events = await fetch_events(session, sport_key)
                if not events:
                    await asyncio.sleep(REQUEST_SPACING_SECONDS)
                    continue

                filtered_events = [e for e in events if event_is_soon_enough(e)]
                filtered_events = filtered_events[:MAX_EVENTS_PER_SPORT_FOR_EXTRA]

                for summary in filtered_events:
                    event_id = summary.get("id")
                    if not event_id:
                        continue

                    event_cache[event_id] = {
                        "id": event_id,
                        "sport_key": sport_key,
                        "sport_title": summary.get("sport_title", sport_key),
                        "commence_time": summary.get("commence_time"),
                        "home_team": summary.get("home_team"),
                        "away_team": summary.get("away_team"),
                    }

                    event_odds = await fetch_event_extra_odds(
                        session=session,
                        sport_key=sport_key,
                        event_id=event_id,
                        market_keys=EXTRA_MARKETS,
                    )

                    await asyncio.sleep(REQUEST_SPACING_SECONDS)

                    if not event_odds:
                        continue

                    for k, v in event_cache[event_id].items():
                        event_odds.setdefault(k, v)

                    if len(event_odds.get("bookmakers", [])) < MIN_BOOKS_REQUIRED:
                        continue

                    await process_event(channel, sport_key, event_odds)

            except Exception:
                log.exception("extra poll failed for %s", sport_key)

# ============================================================
# DISCORD EVENTS
# ============================================================

@client.event
async def on_ready():
    log.info("Logged in as %s", client.user)
    if not poll_featured_loop.is_running():
        poll_featured_loop.start()
    if not poll_extra_loop.is_running():
        poll_extra_loop.start()

# ============================================================
# STARTUP
# ============================================================

def validate_env():
    if not DISCORD_TOKEN:
        raise RuntimeError("Missing DISCORD_TOKEN")
    if not ODDS_API_KEY:
        raise RuntimeError("Missing ODDS_API_KEY")
    if not DISCORD_CHANNEL_ID:
        raise RuntimeError("Missing DISCORD_CHANNEL_ID")


if __name__ == "__main__":
    validate_env()
    client.run(DISCORD_TOKEN)
