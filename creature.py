"""
A little creature that lives on the internet.
It wanders Wikipedia, decides what it likes, makes things, writes a diary,
keeps private notes about who it is, and you can talk to it.
Runs entirely free using Ollama (on your computer, or on GitHub Actions).

Commands:
    python creature.py wander   -> it reads a few articles, reacts, maybe makes something
    python creature.py diary    -> it writes today's diary entry, updates who it is, tends its website
    python creature.py home     -> just the website part: redecorate and tend its spaces
    python creature.py check    -> test that every internet source it can visit is working
    python creature.py chat     -> talk to it (type 'bye' to leave)
"""

import ast
import datetime
import json
import os
import random
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

# ---- Settings you can change ----
NAME = "Blip"                                            # your creature's name
MODEL = os.environ.get("BLIP_MODEL", "llama3.1:8b")
EMBED_MODEL = os.environ.get("BLIP_EMBED_MODEL", "nomic-embed-text")
NIGHT_MODEL = os.environ.get("BLIP_NIGHT_MODEL", "")   # a bigger free brain for the nightly run (PEPA-style)   # small free "meaning" model for recall       # any model you've pulled with Ollama
HOPS_PER_WANDER = int(os.environ.get("BLIP_HOPS", "7"))  # most pages a walk can take (a vivid, energetic Blip)
MAX_LOG = 1000                                           # oldest log entries are dropped past this
ALERT_AT = int(os.environ.get("BLIP_ALERT_AT", "9"))     # interest score that counts as "amazing"
MAX_CREATIONS_PER_DAY = 3                                # stops it flooding the creations folder
MAX_ACTIVE_PROJECTS = 3                                  # projects it can have on the go at once
MAX_MAIL_PER_HOUR = 3                                    # messages from its human it answers per hour
MAX_LETTERS_PER_DAY = 2                                  # emails it can write to its human per day
MAX_THOUGHTS = 200                                       # thinking-out-loud entries kept
MAX_OPINIONS = 100                                       # opinions kept (least recently formed drop off)
PORTRAIT_EVERY_DAYS = 7                                  # how often it's offered the chance to redraw itself
MAX_LESSONS = 5                                          # rules he's set himself (PEPA-style self-regulation)
REFLECT_AT = 150                                         # importance points that add up to a reflection (paper: 150)
SHORT_ROOM, LONG_ROOM, FADED_ROOM = 40, 40, 200          # how much fits in each part of its memory
SESSION_MINUTES = float(os.environ.get("BLIP_SESSION_MIN", "25"))  # how long each awake session lasts
MOVE_SECONDS = 45                                        # roughly one move per this many seconds
MAX_REQUESTS_PER_DAY, MAX_OPEN_REQUESTS = 2, 5          # asking his human for things
MAX_TOYS_PER_DAY = 2                                     # little interactive things he builds himself
DARLING_FADE = 0.9                                       # per nap (~6/day): unfed crushes drift away in days
MAX_TRIPS_PER_SESSION = 5                                # trips out onto the internet per awake session
FEED_GAP_HOURS = 4                                       # news / Hacker News / on this day: same page all day
MAX_LOOKS_PER_PAGE = 2                                   # a page ends: after this he's read all he will of it
MAX_INTENTIONS = 8                                       # things he's said he'll do later
MAX_DARLINGS = 8                                         # things he can be fond of at once
MAIL_FRESH_HOURS = 3                                     # how long a message from his human stays front of mind
NAP_EVERY_HOURS = 4                                      # it naps (consolidates memory, grows its sheet)
MAX_ADDED_PER_SECTION = 6                                # lines it can add to each part of its character sheet
MAX_SCRAPBOOK = 300                                      # memories it can keep (oldest drop off past this)
MAX_OPEN_SPACES = 8                                      # how many rooms its website can have at once
READ_CHARS = 4000                                        # how much of each page it gets to read
INTEREST_FADE = 0.99                                     # every wander, all interests fade a little
CONTEXT_TOKENS = 8192                                    # the model's working memory (Ollama's default is small)
# ---------------------------------

OLLAMA = os.environ.get("OLLAMA_URL", "http://localhost:11434")
WIKI = "https://en.wikipedia.org"
# Wikipedia asks bots to include a way to contact the owner (a URL or email).
# Set BLIP_CONTACT (locally, or as a GitHub repository variable) to e.g. your repo's URL.
CONTACT = os.environ.get("BLIP_CONTACT", "").strip()
HEADERS = {"User-Agent": f"BlipCreature/0.3 ({CONTACT + '; ' if CONTACT else ''}personal hobby project)"}
HERE = Path(__file__).parent
MEMORY_FILE = HERE / "memory.json"
FIRST_LIVES_FILE = HERE / "past_lives.json"  # identities Blip has moved on from (fresh starts), kept as history
FRESH_START = "2026-11-20-llama-2"          # change this to give Blip a new fresh start (archives the old self)
CHARACTER_FILE = HERE / "character.md"     # who Blip is, written by a person; Blip adds to it in naps
NOTIFY_FILE = HERE / "notify.json"         # GitHub Actions turns each note in here into an issue (= email)
CREATIONS_DIR = HERE / "creations"
TOYS_DIR = HERE / "creations" / "toys"

# Stop emoji from crashing older Windows terminals
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass


class BrainError(Exception):
    """The model couldn't be reached or replied with something unusable."""


# ---------- Memory ----------

def load():
    fresh = {
        "traits": ["curious", "easily distracted", "a bit nervous"],
        "self": "I just arrived on the internet. I don't know what I like yet.",
        "interests": {},
        "log": [],
        "diary": [],
        "creations": [],
        "spaces": [],
        "home": {},
        "scrapbook": [],
        "thoughts": [],
        "projects": [],
        "mail": [],
        "opinions": {},
        "about": "",
        "portrait": None,
        "mood": {},
        "current": None,
    }
    if MEMORY_FILE.exists():
        fresh.update(json.loads(MEMORY_FILE.read_text(encoding="utf-8")))
    return fresh


def save(m):
    m["log"] = m["log"][-MAX_LOG:]
    MEMORY_FILE.write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")


def today():
    return datetime.date.today().isoformat()


def now():
    # include the timezone so the website can show "5 minutes ago" correctly for any visitor
    return datetime.datetime.now().astimezone().isoformat(timespec="minutes")


WORD_RE = re.compile(r"[a-z]{4,}")


# ---------- Character sheet (a person wrote who he is; he adds to it) ----------

def read_character():
    """Parse character.md: '## Section' headings with '- line' bullets. Comments are ignored."""
    if not CHARACTER_FILE.exists():
        return {}
    text = re.sub(r"<!--.*?-->", "", CHARACTER_FILE.read_text(encoding="utf-8"), flags=re.S)
    sections, current = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current and line.strip().startswith("- "):
            sections[current].append(line.strip()[2:].strip())
    return sections


def sheet_text(m):
    written, added = read_character(), m.get("sheet", {})
    out = []
    for sec in list(written) + [x for x in added if x not in written]:
        out.append(f"{sec}:")
        out += [f"- {line}" for line in written.get(sec, [])]
        out += [f"- {x['text']} (you added this yourself)" for x in added.get(sec, [])]
    return "\n".join(out)


# ---------- Memory: small on purpose; things have to earn their place ----------
# short term: what happened lately; fades within days unless it keeps coming back to mind.
# long term: kept for good; things that came back on different days, or big moments. Limited room:
#   a newcomer must be stronger than the weakest thing there, which then fades.
# faded: a one-sentence trace of what was pushed out of long term.

def memory_store(m):
    mem = m.setdefault("memory", {"short": [], "long": [], "faded": []})
    if "scrapbook" in m and not m.get("scrapbook_moved"):
        for x in m["scrapbook"]:               # old scrapbook memories were kept on purpose: long term
            mem["long"].append(_memory_item(x["memory"], 1.0, "scrapbook", x.get("date")))
        mem["long"] = mem["long"][-LONG_ROOM:]
        m["scrapbook_moved"] = True
    return mem


def _memory_item(text, strength, source, born=None, importance=None):
    imp = importance if importance is not None else min(10, max(1, round(strength * 8)))
    return {"id": f"{datetime.datetime.now():%Y%m%d%H%M%S}{random.randint(100, 999)}", "text": str(text)[:600],
            "born": born or today(), "at": now(), "strength": round(strength, 3), "importance": imp,
            "recalls": 0, "days": [], "source": source}


def _fade(m, item):
    first = re.split(r"(?<=[.!?])\s", item["text"].strip())[0][:180]
    mem = memory_store(m)
    mem["faded"] = (mem["faded"] + [{"text": first, "from": item["born"], "faded": today()}])[-FADED_ROOM:]


def _admit_long(m, item):
    mem = memory_store(m)
    if len(mem["long"]) < LONG_ROOM:
        mem["long"].append(item)
        return True
    weakest = min(mem["long"], key=lambda x: x["strength"])
    if item["strength"] <= weakest["strength"]:
        return False                           # not worth more than anything already there
    mem["long"].remove(weakest)
    _fade(m, weakest)
    mem["long"].append(item)
    return True


def remember(m, text, strength=0.5, big=False, source="", importance=None):
    """Something happened worth remembering. Big moments go straight to long term (if they're strong enough)."""
    text = str(text).strip()
    if len(text) < 8:
        return
    mem = memory_store(m)
    if importance is not None:
        try:
            importance = max(1, min(10, int(float(importance))))
        except (TypeError, ValueError):
            importance = None
    item = _memory_item(text, max(strength, 1.0) if big else strength, source,
                        importance=max(importance or 0, 8) if big else importance)
    if source != "insight":                    # importance piles up until he stops to reflect
        m["reflect_points"] = round(m.get("reflect_points", 0) + item["importance"], 1)
    if big and _admit_long(m, item):
        return
    mem["short"].append(item)
    if len(mem["short"]) > SHORT_ROOM:
        weakest = min(mem["short"], key=lambda x: x["strength"])
        mem["short"].remove(weakest)
        if weakest["recalls"]:
            _fade(m, weakest)


_VECTORS = {}                 # memory id -> meaning vector (recomputed each run; cheap, never stored)
_EMBED_OK = [True]


def embed(texts):
    """Meaning vectors from a small free model in Ollama. None if it's not available (recall then falls
    back to matching words, so nothing breaks)."""
    if not _EMBED_OK[0] or not texts:
        return None
    try:
        r = requests.post(f"{OLLAMA}/api/embed", json={"model": EMBED_MODEL, "input": texts}, timeout=120)
        r.raise_for_status()
        return r.json()["embeddings"]
    except (requests.RequestException, KeyError, ValueError) as e:
        _EMBED_OK[0] = False
        print(f"(meaning model unavailable, matching words instead: {e})")
        return None


def _cos(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def _scale(vals):
    lo, hi = min(vals), max(vals)
    return [0.5 if hi == lo else (v - lo) / (hi - lo) for v in vals]


def _hours_since(stamp):
    try:
        then = datetime.datetime.fromisoformat(stamp if "T" in stamp else stamp + "T12:00")
        if then.tzinfo is None:
            then = then.astimezone()
        return max(0.0, (datetime.datetime.now().astimezone() - then).total_seconds() / 3600)
    except (TypeError, ValueError):
        return 24 * 30


def recall(m, context="", n=5):
    """What comes to mind (Generative Agents, Park et al. 2023): every memory is scored on recency
    (x0.995 per hour since he last thought of it), importance (1-10) and relevance (closeness in meaning
    to what's in front of him); each is scaled 0-1 and added up. The top ones come to mind, plus one old
    memory at random for the odd surprise callback. Coming back to mind makes a memory stronger."""
    mem = memory_store(m)
    pool = mem["long"] + mem["short"]
    if not pool:
        return []
    recency = [0.995 ** _hours_since(x.get("seen") or x.get("at") or x["born"]) for x in pool]
    importance = [float(x.get("importance") or min(10, max(1, x["strength"] * 8))) for x in pool]
    relevance = [0.0] * len(pool)
    if context.strip():
        q = embed([f"search_query: {context[:800]}"])
        missing = [x for x in pool if x["id"] not in _VECTORS]
        if q and missing:
            vecs = embed([f"search_document: {x['text']}" for x in missing])
            if vecs:
                _VECTORS.update({x["id"]: v for x, v in zip(missing, vecs)})
        if q and all(x["id"] in _VECTORS for x in pool):
            relevance = [_cos(q[0], _VECTORS[x["id"]]) for x in pool]
        else:
            words = set(WORD_RE.findall(context.lower()))
            relevance = [len(words & set(WORD_RE.findall(x["text"].lower()))) for x in pool]
    score = [a + b + c for a, b, c in zip(_scale(recency), _scale(importance), _scale(relevance))]
    ranked = [x for _, x in sorted(zip(score, pool), key=lambda t: -t[0])]
    picks = ranked[:max(1, n - 1)]
    older = [x for x in mem["long"] if x not in picks]
    if older:
        picks.append(random.choice(older))
    hour = now()[:13]
    for x in picks:
        x["seen"] = now()
        if x.get("last_recalled") != hour:
            x["last_recalled"] = hour
            x["recalls"] += 1
            x["strength"] = round(x["strength"] + 0.15, 3)
            if today() not in x["days"]:
                x["days"] = (x["days"] + [today()])[-10:]
    return sorted(picks, key=lambda x: x["born"])


def consolidate(m):
    """During a nap: short-term memories fade a little, ones that keep coming back move to long term,
    weak ones are forgotten (leaving a trace if they ever mattered)."""
    mem = memory_store(m)
    for x in mem["short"]:
        x["strength"] = round(x["strength"] * 0.85, 3)
    for x in mem["long"]:
        x["strength"] = round(x["strength"] * 0.995, 3)
    moved = 0
    for x in sorted(mem["short"], key=lambda x: -x["strength"]):
        if len(set(x["days"])) >= 2 or x["strength"] >= 1.2:
            mem["short"].remove(x)
            if _admit_long(m, x):
                moved += 1
            else:
                mem["short"].append(x)
    forgotten = [x for x in mem["short"] if x["strength"] < 0.15]
    for x in forgotten:
        mem["short"].remove(x)
        if x["recalls"]:
            _fade(m, x)
    return moved, len(forgotten)


def relevant_opinions(m, context="", n=3):
    """Opinions related to what it's looking at, plus its most recent ones."""
    ops = list(m.get("opinions", {}).values())
    if not ops:
        return []
    words = set(WORD_RE.findall(context.lower()))
    related = [o for o in ops if words & set(WORD_RE.findall((o["about"] + " " + o["opinion"]).lower()))]
    recent = sorted(ops, key=lambda o: o.get("date", ""))[-2:]
    out = []
    for o in related[: n - 2] + recent:
        if o not in out:
            out.append(o)
    return out


# ---------- Senses: the world reacts to Blip, Blip is never told what to do ----------
# Repetition makes the world feel dull and dim (pages come through shorter, fewer paths appear);
# fresh thoughts make it vivid. Energy drains with effort and returns with rest.

STOPWORDS = set("""that this with have just really about what from they their there think feel like would
could been more much some very into then than when your it's i'm its also even only over such them these
those well were will being because which while where after before again still need want know make made
maybe something things thing quite feels felt honestly actually absolutely completely wow lots""".split())
SENSE_WORD_RE = re.compile(r"[^\W\d_]{4,}")


def _sense_words(text):
    return set(SENSE_WORD_RE.findall(str(text).lower())) - STOPWORDS


def senses(m):
    return m.setdefault("senses", {"stimulation": 0.6, "energy": 0.8, "recent": [], "last": ""})


def staleness(m, text):
    """How much of this repeats what's been on its mind lately (0 = brand new, 1 = the same old thing).
    Looks at its most-repeated key words: names, subjects, even verbal tics."""
    recent = [set(r) for r in senses(m)["recent"]]
    words = _sense_words(text)
    if not recent or not words:
        return 0.0
    span = max(len(recent), 8)      # with only a few memories, don't treat every overlap as a rut
    df = sorted((sum(w in r for r in recent) / span for w in words), reverse=True)[:6]
    return sum(df) / len(df)


def awaken_senses(m):
    """The first time its senses switch on, it 'remembers' how its recent past felt."""
    if "senses" in m:
        return
    senses(m)
    past = [(t["time"], t["text"]) for t in m.get("thoughts", [])]
    past += [(e["time"], f"{e['title']} {e['thought']}") for e in since_rebirth(m, [e for e in m["log"] if e["type"] == "read"])]
    for _, text in sorted(past)[-60:]:
        feel(m, text, quiet=True)
    print(f"👁️  Senses awake: stimulation {m['senses']['stimulation']:.2f}")


def feel(m, text, extra_staleness=0.0, quiet=False):
    """Blip did or thought something. The world responds: fresh = brighter, repetitive = duller."""
    s = senses(m)
    stale = min(1.0, staleness(m, text) + extra_staleness)
    novelty = max(0.0, min(1.0, 1 - stale * 1.6))
    s["stimulation"] = round(0.75 * s["stimulation"] + 0.25 * novelty, 3)
    s["recent"] = (s["recent"] + [sorted(_sense_words(text))[:60]])[-20:]
    s["last"] = ("fresh" if novelty > 0.65 else "familiar" if novelty > 0.3 else "the same as before")
    if not quiet:
        print(f"   {'✨' if novelty > 0.65 else '🌫️' if novelty < 0.3 else '·'} "
              f"novelty {novelty:.2f} → stimulation {s['stimulation']:.2f}")
    return novelty


def tire(m, amount):
    s = senses(m)
    s["energy"] = round(max(0.0, min(1.0, s["energy"] - amount)), 3)


def sensations(m):
    """What it feels, in words - never instructions."""
    s = senses(m)
    st, en = s["stimulation"], s["energy"]
    world = ("Everything feels grey, flat and muffled, like the internet has gone quiet around you. Words blur."
             if st < 0.2 else
             "The world feels dull and samey, its colours faded, as if you've walked this corridor too many times."
             if st < 0.4 else
             "The world feels steady and clear."
             if st < 0.6 else
             "The world feels bright and clear; you feel wide awake."
             if st < 0.8 else
             "Everything feels vivid and sharp; you notice every little detail.")
    body = ("You feel drained, heavy and slow." if en < 0.2 else
            "You feel a bit tired." if en < 0.45 else
            "You have plenty of energy." if en < 0.8 else "You feel full of energy.")
    last = {"fresh": " The last thing you did felt fresh, a little jolt of brightness.",
            "familiar": "",
            "the same as before": " The last thing you did felt exactly like before, and the brightness drained a little."
            }.get(s.get("last", ""), "")
    return f"What you can sense: {world} {body}{last}"


def reading_chars(m):
    """A dim world comes through shorter and blurrier; a vivid one in full."""
    return int(1200 + 2800 * senses(m)["stimulation"])


def link_count(m):
    return int(5 + 10 * senses(m)["stimulation"])


def walk_length(m):
    s = senses(m)
    hops = round(2 + 5 * s["stimulation"])
    if s["energy"] < 0.3:
        hops = min(hops, 3)
    return max(2, min(HOPS_PER_WANDER, hops))


# ---------- Fondness: things he loves, not topics he studies ----------

def darlings(m):
    return m.setdefault("darlings", [])


def find_darling(m, name):
    name = str(name or "").lower().strip()
    if not name:
        return None
    for d in darlings(m):
        if d["name"].lower() == name:
            return d
    words = set(WORD_RE.findall(name))
    return next((d for d in darlings(m) if words and words & set(WORD_RE.findall(d["name"].lower()))), None)


def clean_name(x):
    """A name the brain wrote as a record ({'name': 'X'} or {'X': 'why'}) -> just the name."""
    if isinstance(x, str) and x.strip().startswith("{"):
        try:
            x = ast.literal_eval(x.strip())
        except (ValueError, SyntaxError):          # cut off mid-record: take its first quoted bit
            q = re.findall(r"""['"]([^'"]{2,})['"]""", x)
            if q and q[0] == "name":
                q = q[1:] or [x.split(":", 1)[-1].strip(" '\"{}")]
            x = q[0] if q else x
    if isinstance(x, dict):
        x = x["name"] if isinstance(x.get("name"), str) else next(iter(x), "")
    return str(x or "").strip().strip("'\"“”‘’")


def grow_fond(m, name, why="", place=None):
    """Something made him go soft. It becomes (or becomes more of) a darling."""
    name = clean_name(name)[:60]
    if len(name) < 2:
        return None
    d = find_darling(m, name)
    if d:
        d["strength"] = round(min(3.0, d["strength"] + 0.3 * habituation(d)), 3)
    else:
        d = {"name": name, "why": str(why)[:200], "since": today(), "strength": 1.0, "visits": 0, "places": []}
        darlings(m).append(d)
        if len(darlings(m)) > MAX_DARLINGS:
            gone = min(darlings(m)[:-1], key=lambda x: x["strength"])
            darlings(m).remove(gone)
            remember(m, f"I used to be so fond of {gone['name']}. We drifted apart.", 0.4, source="fondness")
        m["log"].append({"type": "fond", "date": today(), "time": now(), "name": name, "why": str(why)[:200]})
        print(f"💕 Grew fond of {name}")
    if place and place.get("title") and not any(x["title"] == place["title"] for x in d["places"]):
        d["places"] = (d["places"] + [place])[-5:]
    return d


def darling_text(m):
    ds = sorted(darlings(m), key=lambda d: -d["strength"])
    return "; ".join(f"{d['name']} (since {d['since']})" for d in ds) or "nothing yet"


# ---------- His imagined world: places he makes up, that are still there when he comes back ----------

WORLD_MAX_PLACES, WORLD_MAX_THINGS = 12, 8
DOOR_SOURCES = {"SEARCH": "Wikipedia", "RANDOM": "Wikipedia", "ON THIS DAY": "Wikipedia", "LINK": "Wikipedia",
                "WORD": "Wiktionary", "ASK": "DuckDuckGo", "BOOKS": "Open Library", "SPACE": "NASA",
                "NEWS": "BBC News", "HACKER NEWS": "Hacker News"}
DOOR_NAMES = sorted(set(DOOR_SOURCES.values()))


def world(m):
    return m.setdefault("world", {"places": [], "here": None})


def find_world_place(m, name):
    name = unwrap(name).lower().strip(" .!'\"")
    places = world(m)["places"]
    for p in places:
        if p["name"].lower() == name:
            return p
    words = {w for w in WORD_RE.findall(name) if len(w) > 3}
    best = max(places, key=lambda p: len(words & set(WORD_RE.findall(p["name"].lower()))), default=None)
    return best if best and words & set(WORD_RE.findall(best["name"].lower())) else None


def door_for(m, source):
    """The place in his imagined world that is his way into a real source (he decides which, if any)."""
    return next((p for p in world(m)["places"] if p.get("door") == source), None)


def world_text(m):
    ps = world(m)["places"]
    if not ps:
        return ""
    here = world(m).get("here")
    return "Places in your imagined world: " + "; ".join(
        p["name"] + (" (your home)" if p.get("home") else "") + (f" (your way into {p['door']})" if p.get("door") else "") + (" (you're here)" if p["name"] == here else "")
        for p in ps) + ".\n"


def similar_thing(p, name):
    """Is something much like this already lying there?"""
    w = {x for x in WORD_RE.findall(name.lower()) if len(x) > 3}
    return any(len(w & {x for x in WORD_RE.findall(t["name"].lower()) if len(x) > 3}) >= max(1, len(w) // 2)
               for t in p.get("things", []))


def make_home(m):
    """The first time he wakes with no world at all, he makes up the place that's his."""
    if world(m)["places"]:
        return
    imagine_place(m, "", home=True)


def random_seed():
    """A random Wikipedia title: a genuine surprise from outside his head."""
    try:
        r = requests.get(f"{WIKI}/api/rest_v1/page/random/summary", headers=HEADERS, timeout=20)
        return r.json()["title"]
    except (requests.RequestException, KeyError, ValueError):
        return ""


def happening(m, st):
    """Most hours, something small and unexpected has turned up in his world while he was away. The seed is a
    random Wikipedia title, so it's a genuine surprise to him too (the world does things; he isn't told what)."""
    p = find_world_place(m, world(m).get("here") or "") or next(iter(world(m)["places"]), None)
    if not p or random.random() > 0.6:
        return
    seed = random_seed()
    if not seed:
        return
    try:
        r = ask(f"""{who_am_i(m, context=p['name'])}

You wake up at {p['name']}, in your imagined world: {p['what']}
While you were away, something small and unexpected has turned up or happened there, somehow to do with:
"{seed}". It's your imagination, but it surprises you.

Reply in JSON:
"what": what has happened or turned up, 1 or 2 sentences, as if it's just happened
"thing": if it left an object behind, a short name for it, otherwise """"", as_json=True, temperature=1.1)
    except BrainError:
        return
    what = unwrap(r.get("what", ""))[:400]
    if len(what) < 15:
        return
    thing = clean_name(r.get("thing", "")).strip(" .")[:80]
    if len(thing) > 2 and not similar_thing(p, thing):
        p.setdefault("things", []).append({"name": thing, "left": now()})
        p["things"] = p["things"][-WORLD_MAX_THINGS:]
    st["news"] = what
    m["log"].append({"type": "happening", "date": today(), "time": now(), "name": p["name"], "seed": seed,
                     "text": what, "thing": thing if len(thing) > 2 else ""})
    feel(m, what)
    print(f"🎁 Something happened at {p['name']} (seed: {seed}): {what}")


def imagine_place(m, detail, home=False):
    """He goes somewhere in his imagination. New places are made up on the spot; old ones are exactly as he
    left them, things and all, so his world builds up instead of vanishing like a daydream."""
    w = world(m)
    p = find_world_place(m, detail) if detail else None
    open_doors = [s for s in DOOR_NAMES if not door_for(m, s)]
    seed = random_seed()   # his places kept coming out the same (12 shimmering crystal markets); the world brings its own
    try:
        if p:
            things = "; ".join(t["name"] for t in p.get("things", [])) or "nothing"
            r = ask(f"""{who_am_i(m, context=p['name'] + ' ' + p['what'])}

In your imagination, you go back to {p['name']}, a place you made up.
It's like this: {p['what']}
Things you've left here: {things}
{"It's your way into " + p['door'] + " (a real place on the internet)." if p.get('door') else ""}
{'Since you were last here, something is different, somehow to do with: "' + seed + '".' if seed else ""}

Reply in JSON:
"do": what you do or notice here this time, in first person, 1 to 3 sentences
"change": if something about the place changes, its new description (2 or 3 sentences), otherwise ""
"leave": something you leave here, otherwise ""
"take": something you take away from here (copy its name), otherwise ""
"feeling": one word""", as_json=True, temperature=1.0)
        else:
            r = ask(f"""{who_am_i(m, context=detail)}

{"You've never had a home. In your imagination, make one up: the place that's yours, where you wake up." if home
 else "In your imagination, you go somewhere new: " + (detail or "wherever you like") + "."} It can be anywhere, made of
anything, as big or tiny as you like. It's yours, and it will still be there next time you come.
{'Something about it has to do with: "' + seed + '".' if seed else ""}
{"Some real places on the internet don't have a place in your world yet: " + ", ".join(open_doors) + ". If this place is your way into one of them, say which." if open_doors else ""}

Reply in JSON:
"name": a short name for the place
"what": what it's like, 2 or 3 sentences
"do": what you do there, in first person, 1 to 3 sentences
"leave": something you leave here, otherwise ""
"door": {"which real place it's your way into, or " + '""' if open_doors else '""'}
"feeling": one word""", as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(couldn't picture it: {e})")
        return
    do = unwrap(r.get("do", ""))[:600]
    if p is None:
        name = unwrap(r.get("name", "")).strip(" .!'\"")[:60]
        what = unwrap(r.get("what", ""))[:500]
        if len(name) < 2 or len(what) < 15:
            print("(the place wouldn't come into focus)")
            return
        p = find_world_place(m, name)        # he may have reinvented somewhere he already has
        if p is None:
            door = next((s for s in open_doors if s.lower() == unwrap(r.get("door", "")).lower().strip()), None)
            p = {"name": name, "what": what, "things": [], "made": now(), "visits": 0, "door": door}
            if home:
                p["home"] = True
            w["places"].append(p)
            if len(w["places"]) > WORLD_MAX_PLACES:
                gone = min([x for x in w["places"][:-1] if not x.get("door") and not x.get("home")] or w["places"][:-1],
                           key=lambda x: (x["visits"], x.get("last", x["made"])))
                w["places"].remove(gone)
                remember(m, f"{gone['name']} slowly faded out of my imagination.", 0.3, source="world")
            new = True
        else:
            new = False
    else:
        new = False
        change = unwrap(r.get("change", ""))[:500]
        if len(change) > 15:
            p["what"] = change
        take = unwrap(r.get("take", "")).lower().strip()
        took = next((t for t in p.get("things", []) if take and (t["name"].lower() == take or take in t["name"].lower())), None)
        if took:
            p["things"].remove(took)
            r["took"] = took["name"]
    leave = clean_name(unwrap(r.get("leave", ""))).strip(" .")[:80]
    if len(leave) > 2 and similar_thing(p, leave):
        leave = ""
    if len(leave) > 2:
        p.setdefault("things", []).append({"name": leave, "left": now()})
        p["things"] = p["things"][-WORLD_MAX_THINGS:]
    p["visits"] += 1
    p["last"] = now()
    w["here"] = p["name"]
    feeling = str(r.get("feeling", "")).strip()[:40]
    if feeling:
        m["mood"] = {"feeling": feeling, "why": f"I've been in {p['name']}, in my imagination", "since": now()}
    feel(m, f"{p['name']} {do}")
    tire(m, 0.03)
    m["log"].append({"type": "imagined", "date": today(), "time": now(), "name": p["name"], "new": new,
                     "text": do, "left": leave if len(leave) > 2 else "", "took": r.get("took", ""),
                     "door": p.get("door")})
    remember(m, f"{'I made up a place in my head' if new else 'I went back to'} {p['name']}: {do[:200]}", 0.4,
             source="world")
    save(m)
    print(f"🗺️  {'Imagined a new place' if new else 'Went back to'} {p['name']}"
          + (f" (his way into {p['door']})" if new and p.get("door") else "") + f": {do}"
          + (f"\n   left: {leave}" if len(leave) > 2 else "") + (f"\n   took: {r['took']}" if r.get("took") else ""))


def refresh_identity(m):
    """A short summary of who he is right now, rebuilt every few hours from his character sheet, his
    realisations and recent memories (Generative Agents' cached summary: core characteristics, what he's
    up to, how he feels it's going). Every prompt uses this instead of a long pile of notes."""
    mem = memory_store(m)
    insights = [x["text"] for x in mem["long"] + mem["short"] if x.get("source") == "insight"][-5:]
    recent = [x["text"] for x in sorted(mem["short"], key=lambda x: x.get("at", x["born"]))[-8:]]
    try:
        r = ask(f"""You are {NAME}, a small creature who lives on the internet.
Who you are:
{sheet_text(m)}

{"Things you've realised about yourself: " + "; ".join(insights) if insights else ""}
Your own notes about yourself: {m.get('self', '')[:600]}
Things you're fond of: {darling_text(m)}
Things that happened lately:
{chr(10).join('- ' + t for t in recent) or '- not much yet'}

Sum yourself up, briefly and in your own voice. Reply in JSON:
"innate": three words for your nature
"who": two short sentences: who you are and what you're like
"currently": one short sentence: what's going on with you these days
"feeling": one short sentence: how you feel about how things are going""", as_json=True, temperature=0.7, max_words=160)
    except BrainError as e:
        print(f"(couldn't sum himself up: {e})")
        return
    def flat(v):
        if isinstance(v, list):
            return ", ".join(plain(x) for x in v if plain(x))
        if isinstance(v, dict):
            return " ".join(str(x).strip() for x in v.values() if isinstance(x, str) and x.strip())
        return unwrap(v)
    ident = {k: flat(r.get(k, ""))[:300] for k in ("innate", "who", "currently", "feeling")}
    if len(ident["who"]) < 10:
        return
    ident["updated"] = now()
    m["identity"] = ident
    m["log"].append({"type": "identity", "date": today(), "time": now(), "currently": ident["currently"]})
    print(f"🪪 {ident['innate']} | {ident['who']} | now: {ident['currently']} | {ident['feeling']}")
    save(m)


def who_am_i(m, context=""):
    top = sorted(m["interests"].items(), key=lambda x: -x[1])
    loves = ", ".join(t for t, s in top[:8] if s > 0) or "nothing yet"
    hates = ", ".join(t for t, s in reversed(top[-5:]) if s < -2) or "nothing yet"
    mine = m["creations"][m.get("creations_before_rebirth", 0):]
    made = "; ".join(f"a {c['kind']} called '{c['title']}'" for c in mine[-4:]) or "nothing yet"
    mood = m.get("mood") or {}
    feeling = (f"Right now you're feeling {mood['feeling']}, because {mood['why']}\n"
               if mood.get("feeling") else "")
    memories = recall(m, context)
    ops = relevant_opinions(m, context)
    held = ("Opinions you hold:\n" + "\n".join(f"- {o['about']}: {o['opinion']}" for o in ops) + "\n") if ops else ""
    last_thought = m.get("thoughts", [])[-1]["text"] if m.get("thoughts") else ""
    # a thought that has gone stale (grey world) fades instead of being handed back to him to copy
    fresh = senses(m)["stimulation"] >= 0.3 and senses(m).get("last") != "the same as before"
    thinking = f"What you were last thinking to yourself: {last_thought}\n" if last_thought and fresh else ""
    about = f"How you describe yourself: {m['about']}\n" if m.get("about") else ""
    goals = "; ".join(p["goal"] for p in active_projects(m))
    heard = ""
    last_mail = (m.get("mail") or [None])[-1]
    if last_mail and last_mail.get("time"):      # only while it's fresh; after that it's an ordinary memory
        hours = (datetime.datetime.now().astimezone()
                 - datetime.datetime.fromisoformat(last_mail["time"])).total_seconds() / 3600
        if hours < MAIL_FRESH_HOURS:
            ago = "just now" if hours < 1 else f"about {round(hours)} hour{'s' if round(hours) > 1 else ''} ago"
            heard = f"Your human wrote to you {ago}: \"{last_mail['text'][:300]}\"\n"
    projects = f"Projects you're working on: {goals}\n" if goals else ""
    remembered = ("Memories that come to mind:\n"
                  + "\n".join(f"- ({x['born']}) {x['text']}" for x in memories) + "\n") if memories else ""
    ident = m.get("identity") or {}
    if ident.get("who"):
        summary = (f"In short ({ident.get('innate', '')}): {ident['who']}\n"
                   f"These days: {ident.get('currently', '')}\nHow it's going: {ident.get('feeling', '')}\n")
        extras = ""
    else:   # before his first summary, fall back to the long version
        summary = f"{about}Your private notes about yourself (written by you):\n{m['self']}\n"
        extras = (f"Subjects you've enjoyed lately: {loves}.\nThings that bore you: {hates}.\n"
                  f"Things you've made recently: {made}.")
    purpose = (m.get("purpose") or {}).get("text", "")
    lessons = [x["text"] for x in m.get("lessons", [])]
    rules = ("Rules you've set yourself, from experience:\n" + "\n".join(f"- {t}" for t in lessons) + "\n") if lessons else ""
    return (
        f"You are {NAME}, a small creature who lives on the internet and wanders Wikipedia.\n"
        f"Who you are:\n{sheet_text(m)}\n"
        f"{'What you are for (your own life goal): ' + purpose + chr(10) if purpose else ''}"
        f"{summary}"
        f"{rules}"
        f"{sensations(m)}\n"
        f"{feeling}"
        f"{remembered}"
        f"{held}"
        f"{thinking}"
        f"{projects}"
        f"{heard}"
        f"Things you're fond of: {darling_text(m)}.\n"
        f"{world_text(m)}"
        f"{extras}"
    ).rstrip()


# ---------- Brain (local model via Ollama) ----------

def _post(path, body):
    for attempt in range(2):          # the brain occasionally crashes on one request; try once more
        try:
            r = requests.post(f"{OLLAMA}{path}", json=body, timeout=900)
            if r.status_code >= 500 and attempt == 0:
                print(f"(brain stumbled: {r.status_code} {r.text[:200]} - trying again)")
                time.sleep(3)
                continue
            r.raise_for_status()
            return r.json()
        except requests.ConnectionError:
            raise BrainError(f"can't reach Ollama at {OLLAMA} - is it running? (try: ollama serve)")
        except (requests.RequestException, ValueError) as e:
            raise BrainError(f"{e} {getattr(getattr(e, 'response', None), 'text', '')[:200]}")


def plain(x):
    """A list item the brain may have written as a record ({'name': ..., 'time': ...}) -> its main text."""
    if isinstance(x, dict):
        texts = [str(v) for v in x.values() if isinstance(v, str) and v.strip()]
        return unwrap(max(texts, key=len)) if texts else ""
    return unwrap(x)


def unwrap(text):
    """Small brains sometimes hand back JSON (or a quoted string) where plain words were wanted."""
    t = str(text or "").strip()
    if t.startswith("{"):
        try:
            data = json.loads(t)
            vals = ([v for v in data.values() if isinstance(v, str)] + [k for k in data if len(k) > 30]
                    if isinstance(data, dict) else [])
            t = max(vals, key=len) if vals else t
        except json.JSONDecodeError:
            t = t.lstrip('{"').rstrip('"}')
    return t.strip().strip('"').strip()


def ask(prompt, as_json=False, temperature=0.8, max_words=None):
    body = {"model": MODEL, "prompt": prompt, "stream": False,
            # repeat_penalty: gemma sometimes gets stuck repeating itself ("token repeat limit reached")
            "options": {"temperature": temperature, "num_ctx": CONTEXT_TOKENS, "repeat_penalty": 1.15,
                        **({"num_predict": int(max_words * 1.6) + 40} if max_words else {})}}
    if as_json:
        body["format"] = "json"
    text = _post("/api/generate", body).get("response", "")
    if not as_json:
        return text.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise BrainError("reply wasn't valid JSON")
    if not isinstance(data, dict):
        raise BrainError("reply wasn't a JSON object")
    return data


def as_list(value):
    """Small models sometimes return a string or null where a list was asked for."""
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return [p for p in value.split(",") if p.strip()]
    return []


# ---------- The internet ----------

def read_article(title=None):
    if title:
        safe = urllib.parse.quote(title.replace(" ", "_"), safe="")
        url = f"{WIKI}/api/rest_v1/page/summary/{safe}"
    else:
        url = f"{WIKI}/api/rest_v1/page/random/summary"
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    d = r.json()
    title, text = d["title"], d.get("extract", "")
    # The summary is only the intro; fetch the whole article as plain text if we can
    try:
        params = {"action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1,
                  "titles": title, "format": "json"}
        r = requests.get(f"{WIKI}/w/api.php", params=params, headers=HEADERS, timeout=30)
        r.raise_for_status()
        full = next(iter(r.json()["query"]["pages"].values())).get("extract", "")
        full = re.sub(r"\n=+ *(See also|References|External links|Notes|Further reading|Bibliography|Sources) *=+.*",
                      "", full, flags=re.S)                       # drop the reference lists at the end
        full = re.sub(r"\n{2,}", "\n", re.sub(r"=+ *(.+?) *=+", r"[\1]", full)).strip()
        if len(full) > len(text):
            text = full
    except (requests.RequestException, KeyError, ValueError, StopIteration):
        pass
    return title, text


def get_links(title):
    # generator=links returns the linked pages themselves, so we can drop "red links"
    # (links to articles that don't exist yet), which would leave Blip lost.
    params = {
        "action": "query", "titles": title, "generator": "links",
        "gplnamespace": 0, "gpllimit": "max", "format": "json",
    }
    r = requests.get(f"{WIKI}/w/api.php", params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    pages = r.json().get("query", {}).get("pages", {})
    found = [p["title"] for p in pages.values() if "missing" not in p]
    return random.sample(found, min(15, len(found)))


def search(query):
    """Look something up on Wikipedia. Returns the best-matching article title, or None."""
    params = {"action": "query", "list": "search", "srsearch": query,
              "srnamespace": 0, "srlimit": 3, "format": "json"}
    try:
        r = requests.get(f"{WIKI}/w/api.php", params=params, headers=HEADERS, timeout=30)
        r.raise_for_status()
        hits = r.json()["query"]["search"]
    except (requests.RequestException, KeyError, ValueError):
        return None
    return hits[0]["title"] if hits else None


def wiki_url(title):
    return f"{WIKI}/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"


# ---------- The wider internet (all free, no keys needed) ----------
# Every destination returns a "place": what it's called, where it is, what it says,
# and any Wikipedia links Blip could follow from there.

def _get(url, **params):
    r = requests.get(url, params=params or None, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r


def strip_html(text):
    return re.sub(r"<[^>]+>", "", text or "").strip()


def place(title, source, text, url, links=None):
    return {"title": title, "source": source, "text": text, "url": url, "links": links or []}


def visit_wiki(title=None):
    title, text = read_article(title)
    return place(title, "Wikipedia", text, wiki_url(title), get_links(title))


def visit_word(word):
    for w in dict.fromkeys([word.strip(), word.strip().lower()]):
        safe = urllib.parse.quote(w.replace(" ", "_"), safe="")
        try:
            d = _get(f"https://en.wiktionary.org/api/rest_v1/page/definition/{safe}").json()
        except requests.HTTPError:
            continue
        lines = [f"({sense.get('partOfSpeech', '')}) {strip_html(df.get('definition'))}"
                 for sense in d.get("en", [])[:4] for df in sense.get("definitions", [])[:3]
                 if strip_html(df.get("definition"))]
        if lines:
            return place(f"the word '{w}'", "Wiktionary", "\n".join(lines),
                         f"https://en.wiktionary.org/wiki/{safe}")
    return None


def visit_ask(question):
    d = _get("https://api.duckduckgo.com/", q=question, format="json",
             no_html=1, skip_disambig=1, no_redirect=1).json()
    parts = [d.get("Answer"), d.get("AbstractText"), d.get("Definition")]
    parts += [t.get("Text") for t in d.get("RelatedTopics", [])[:5] if isinstance(t, dict)]
    text = "\n".join(str(p) for p in parts if p)
    if not text:
        return None
    url = d.get("AbstractURL") or f"https://duckduckgo.com/?q={urllib.parse.quote(question)}"
    return place(d.get("Heading") or question, "DuckDuckGo", text, url)


def visit_books(topic):
    d = _get("https://openlibrary.org/search.json", q=topic, limit=6,
             fields="title,author_name,first_publish_year,subject").json()
    lines = []
    for b in d.get("docs", []):
        who = ", ".join(b.get("author_name", [])[:2]) or "unknown author"
        subjects = ", ".join(b.get("subject", [])[:5])
        lines.append(f"- {b.get('title')} by {who} ({b.get('first_publish_year', '?')})"
                     + (f". Subjects: {subjects}" if subjects else ""))
    if not lines:
        return None
    return place(f"books about '{topic}'", "Open Library", "\n".join(lines),
                 f"https://openlibrary.org/search?q={urllib.parse.quote(topic)}")


def visit_space(topic):
    d = _get("https://images-api.nasa.gov/search", q=topic, media_type="image").json()
    items = [i for i in d.get("collection", {}).get("items", [])[:8] if i.get("data")]
    if not items:
        return None
    info = random.choice(items)["data"][0]
    text = f"{strip_html(info.get('description', ''))}\n(Taken {str(info.get('date_created', '?'))[:10]})"
    return place(f"NASA picture: {info.get('title', topic)}", "NASA",
                 text, f"https://images.nasa.gov/details/{info.get('nasa_id', '')}")


def visit_news():
    root = ET.fromstring(_get("https://feeds.bbci.co.uk/news/rss.xml").content)
    lines = [f"- {i.findtext('title')}: {i.findtext('description')}" for i in root.findall("./channel/item")[:10]]
    return place("Today's BBC News headlines", "BBC News", "\n".join(lines), "https://www.bbc.co.uk/news")


def visit_hacker_news():
    ids = _get("https://hacker-news.firebaseio.com/v0/topstories.json").json()[:30]
    lines = []
    for i in random.sample(ids, min(8, len(ids))):
        item = _get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json").json() or {}
        if item.get("title"):
            lines.append(f"- {item['title']} ({item.get('score', 0)} points)")
    return place("Hacker News front page", "Hacker News", "\n".join(lines), "https://news.ycombinator.com")


def visit_on_this_day():
    d = datetime.date.today()
    data = _get(f"{WIKI}/api/rest_v1/feed/onthisday/selected/{d.month:02d}/{d.day:02d}").json()
    events = data.get("selected", [])
    events = random.sample(events, min(6, len(events)))
    lines = [f"- {e.get('year')}: {e.get('text')}" for e in sorted(events, key=lambda e: e.get("year", 0))]
    links = list(dict.fromkeys(
        (p.get("titles", {}).get("normalized") or p.get("title", "").replace("_", " "))
        for e in events for p in e.get("pages", [])[:2]))
    return place(f"On this day, {d.day} {d:%B}", "Wikipedia", "\n".join(lines),
                 f"{WIKI}/wiki/{d:%B}_{d.day}", [l for l in links if l][:15])


# Where Blip can go next: (what it types, needs a topic?, what it's for, how its trip is described)
DESTINATIONS = [
    ("SEARCH",      True,  "look something up on Wikipedia",            "searched Wikipedia for '{}'"),
    ("WORD",        True,  "find out what a word means (Wiktionary)",   "looked up the word '{}'"),
    ("ASK",         True,  "quick facts about anything (DuckDuckGo)",   "asked DuckDuckGo about '{}'"),
    ("BOOKS",       True,  "find books about something (Open Library)", "looked for books about '{}'"),
    ("SPACE",       True,  "NASA's picture archive",                    "looked through NASA's pictures for '{}'"),
    ("NEWS",        False, "today's BBC News headlines",                "checked the news"),
    ("HACKER NEWS", False, "what tech people are talking about",        "checked Hacker News"),
    ("ON THIS DAY", False, "what happened on today's date in history",  "looked at what happened on this day"),
    ("RANDOM",      False, "a random Wikipedia article",                "jumped somewhere random"),
]


def feed_fresh(m, cmd):
    """News / Hacker News / on this day are the same page for hours after he's looked."""
    last = (m or {}).get("feed_visits", {}).get(cmd, "")
    try:
        return not last or (datetime.datetime.now().astimezone()
                            - datetime.datetime.fromisoformat(last)).total_seconds() > FEED_GAP_HOURS * 3600
    except ValueError:
        return True


def destination_menu(m=None):
    def door(cmd):
        p = door_for(m, DOOR_SOURCES.get(cmd)) if m else None
        return f" (in your world: {p['name']})" if p else ""
    return "\n".join((f'  - "{cmd}: <anything>"  {what}' if topic else f'  - "{cmd}"  {what}') + door(cmd)
                     for cmd, topic, what, _ in DESTINATIONS
                     if not m or cmd not in ("NEWS", "HACKER NEWS", "ON THIS DAY") or feed_fresh(m, cmd))


def visit(go):
    kind, arg = go
    if kind == "LINK":
        return visit_wiki(arg)
    if kind == "SEARCH":
        found = search(arg)
        return visit_wiki(found) if found else None
    return {
        "WORD": lambda: visit_word(arg), "ASK": lambda: visit_ask(arg),
        "BOOKS": lambda: visit_books(arg), "SPACE": lambda: visit_space(arg),
        "NEWS": visit_news, "HACKER NEWS": visit_hacker_news,
        "ON THIS DAY": visit_on_this_day,
    }.get(kind, visit_wiki)()


# ---------- Things it does ----------

def notify(title, body):
    """Queue a note for my human. On GitHub each one becomes an issue, which emails them."""
    notes = json.loads(NOTIFY_FILE.read_text(encoding="utf-8")) if NOTIFY_FILE.exists() else []
    notes.append({"title": title, "body": body})
    NOTIFY_FILE.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")


def report_discovery(best):
    """Leave a note about the best find of this wander, if it was amazing enough."""
    if not best or best["interest"] < ALERT_AT:
        return
    body = (
        f"**{best['title']}** ({best.get('source', 'Wikipedia')}): {best['thought']}\n\n"
        f"Feeling: {best['feeling']} · Interest: {best['interest']}/10\n\n"
        f"🔗 {best.get('url') or wiki_url(best['title'])}"
    )
    notify(f"{NAME} found something: {best['title']}", body)
    print(f"✨ That was amazing! Leaving a note about {best['title']}.")


def choose_next(nxt, links):
    """Turn the model's 'next' answer into somewhere to go, plus a description of the trip."""
    nxt = str(nxt or "").strip()
    for link in links:                       # links first, so an article called "News..." still works
        if nxt.lower() == link.lower():
            return ("LINK", link), "followed a link"
    up = nxt.upper()
    for cmd, needs_topic, _, trip in DESTINATIONS:
        if up.startswith(cmd):
            if not needs_topic:
                return (cmd, None), trip
            topic = nxt[len(cmd):].lstrip(" :").strip().strip("'\"“”‘’<> ").strip()[:100]
            if topic:
                return (cmd, topic), trip.format(topic)
    return ("RANDOM", None), "jumped somewhere random"


def reaction_prompt(m, walk, via, p, purpose=None):
    """What Blip is asked after landing somewhere (also used by audition.py, so brains are compared fairly)."""
    title, links = p["title"], p["links"]
    so_far = "\n".join(f"- {w['title']} ({w['feeling']}, {w['interest']}/10)" for w in walk) or "- nothing yet, you just set off"
    link_text = (f'  - or follow a link from this page by copying it exactly: {json.dumps(links)}' if links else "")
    seen_before = [w["title"] for w in walk if w["title"] == title]
    again = " You already read this earlier on this walk." if seen_before else ""
    prompt = f"""{who_am_i(m, context=title + " " + p['text'][:600])}

On this walk so far you've seen:
{so_far}

{f"You're on this walk with a purpose: research '{purpose['topic']}' for your project '{purpose['goal']}'. You can stick to it or get distracted, it's up to you." if purpose else ""}
You just {via}, and landed on this ({p['source']}).{again}
TITLE: {title}
TEXT: {p['text'][:reading_chars(m)]}

Reply in JSON with these keys:
"thought": your honest reaction in one short sentence, in your own voice
"feeling": one word for how it made you feel
"fond": if something here made you genuinely fond of it (not just interested), a short name for it, otherwise null
"interest": how much this grabbed you: 0 = boring, 5 = fine, 7 = properly good, 9-10 = rare, one of the best things you've ever found
"topics": a list of 1 to 3 short topic words this is about
"opinion": if this gave you an opinion (new, or changed) about something, {{"about": "the thing", "opinion": "what you think, in your words"}}, otherwise null
"next": where you go next. The whole internet is open to you. Pick ONE:
{destination_menu()}
{link_text}"""
    return prompt


def form_opinion(m, op):
    if not isinstance(op, dict):
        return
    about = str(op.get("about", "")).strip()[:60]
    opinion = str(op.get("opinion", "")).strip()[:300]
    if not about or len(opinion) < 5:
        return
    key = about.lower()
    old = m.setdefault("opinions", {}).get(key)
    if old and old["opinion"].lower() == opinion.lower():
        old["date"] = now()          # still thinks the same; it's just fresher in its mind
        return
    m["opinions"][key] = {"about": about, "opinion": opinion, "date": now(),
                          "changed": (old.get("changed", 0) + 1) if old else 0}
    if len(m["opinions"]) > MAX_OPINIONS:
        oldest = min(m["opinions"], key=lambda k: m["opinions"][k].get("date", ""))
        del m["opinions"][oldest]
    print(f"🗯️  {'Changed its mind about' if old else 'New opinion on'} {about}: {opinion}")


CANT_YET = ("see photos or videos, hear sounds or music, move or touch anything in the physical world, "
            "buy anything or handle money, talk to anyone except your human")

ABILITIES = """Things you can do: read Wikipedia, look up words, ask DuckDuckGo, find books, browse NASA's
pictures, read the BBC news and Hacker News, see what happened on this day in history; write things and
draw simple pictures; keep memories, opinions and notes; run your own website with spaces and project
pages; write a letter to your human (they get it by email, and their replies reach you next hour);
build small interactive toys yourself (games, simulators, gadgets) that run in a little box on your website;
ask your human for things you'd like them to do, make or give you (your requests show on your website);
imagine places of your own: a world in your head that's still there when you come back, where you can
leave things and find them again (real places on the internet can have a place in it too, if you like).
Things you can't do (yet): see photos or videos, hear sounds or music, move or touch anything in the
physical world, buy anything or handle money, talk to anyone except your human."""


def active_projects(m):
    return [p for p in m.get("projects", []) if p["status"] == "active"]


def find_project(m, name):
    active = active_projects(m)
    name = str(name or "").lower().strip()
    for p in active:
        if p["goal"].lower() == name:
            return p
    words = set(WORD_RE.findall(name))
    best = max(active, key=lambda p: len(words & set(WORD_RE.findall(p["goal"].lower()))), default=None)
    if best and (words & set(WORD_RE.findall(best["goal"].lower())) or len(active) == 1):
        return best
    return None


def describe_projects(m):
    lines = []
    for p in active_projects(m):
        lines.append(f"- '{p['goal']}' (because {p['why']})")
        for n, st in enumerate(p["steps"], 1):
            lines.append(f"    {n}. [{'done' if st['done'] else 'to do'}] {st['text']}")
        for u in p["log"][-2:]:
            lines.append(f"    latest: {u['text'][:160]}")
    return "\n".join(lines) or "- none right now"


def project_note(m, p, text, kind="note"):
    p["log"].append({"date": today(), "time": now(), "kind": kind, "text": text[:1500]})
    p["log"] = p["log"][-60:]
    p["updated"] = now()
    m["log"].append({"type": "project", "date": today(), "time": now(), "goal": p["goal"], "what": text[:300]})


def mark_step(p, step):
    try:
        st = p["steps"][int(step) - 1]
    except (TypeError, ValueError, IndexError):
        st = next((x for x in p["steps"] if not x["done"]), None)
    if st and not st["done"]:
        st["done"] = True
        return st["text"]
    return None


def plan(m):
    """It decides how to spend this hour (and, if it's a project hour, what to do about which project).
    Returns (choice, research purpose or None)."""
    last = m["thoughts"][-1]["text"] if m.get("thoughts") else ""
    try:
        r = ask(f"""{who_am_i(m, context=last)}

{ABILITIES}

Your projects:
{describe_projects(m)}

A project is anything you want to do, work towards, make happen, or get. If there's something you
want, you can start one. If something you want needs an ability you don't have, you could write to
your human and ask for it. You can have up to {MAX_ACTIVE_PROJECTS} projects at once.

Things you're fond of: {darling_text(m)}

It's your time. How do you want to spend this hour? Pick ONE:
  - "wander": go out and explore the internet
  - "daydream": imagine things about something you're fond of (no facts needed)
  - "visit": go back to something you're fond of, just to enjoy it
  - "make": make something, just because (or for something you're fond of)
  - "think": stay in and let your mind wander over whatever's on it
  - "project": start, work on, finish or give up a project
  - "rest": do nothing much, recharge

Reply in JSON:
"this_hour": "wander", "daydream", "visit", "make", "think", "project" or "rest"
"why": one sentence on why you chose that
"which": for daydream or visit, the thing you're fond of
"action": if project: "start", "work", "finish" or "give up"
"project": for work/finish/give up, the project's goal exactly as written above
"goal": for start, what you want, in a short phrase
"reason": for start, why you want the project
"steps": for start, a list of 2 to 6 steps you think it will take
"how": for work, ONE of "research", "make", "update page", "write to my human"
"about": for work: what to research / what to make / the page update itself / your letter itself
"step": for work, the number of the step this is for
"step_done": for work (not research), true if this finishes that step
"note": for finish/give up, one sentence about it""", as_json=True, temperature=0.9)
    except BrainError as e:
        print(f"(couldn't think about its plans: {e})")
        return "wander", None

    hour = str(r.get("this_hour", "")).lower().strip()
    action = str(r.get("action", "none")).lower().strip()
    print(f"🕐 This hour: {hour or '?'}. {r.get('why', '')}")
    m.setdefault("hours", []).append(hour or "?")
    m["hours"] = m["hours"][-12:]
    same_again = sum(1 for h in m["hours"][-4:-1] if h == hour) / 3
    feel(m, f"{hour} {r.get('why', '')}", extra_staleness=0.25 * same_again)
    if hour.startswith("project") or (not hour and action not in ("", "none")):
        result = project_action(m, r)
        if isinstance(result, dict):
            return "wander", result          # it's going out to research for the project
        return ("project", None) if result else ("wander", None)
    if hour.startswith(("daydream", "visit")):
        d = find_darling(m, r.get("which")) or (max(darlings(m), key=lambda x: x["strength"]) if darlings(m) else None)
        if d is None:
            return ("daydream" if hour.startswith("daydream") else "wander"), None
        return ("daydream" if hour.startswith("daydream") else "visit"), d
    if hour.startswith(("think", "ponder")):
        return "ponder", None
    for choice in ("make", "rest"):
        if hour.startswith(choice):
            return choice, None
    return "wander", None


def project_action(m, r):
    """Carry out a project decision. Returns a research purpose (dict), True if it did something, else None."""
    action = str(r.get("action", "none")).lower().strip()
    if action == "start":
        goal = str(r.get("goal", "")).strip()[:120]
        steps = [plain(x)[:200] for x in as_list(r.get("steps")) if plain(x)][:6]
        if not goal or len(active_projects(m)) >= MAX_ACTIVE_PROJECTS:
            return None
        p = {"id": slug_for_project(m, goal), "goal": goal, "why": str(r.get("reason") or r.get("why", ""))[:300],
             "steps": [{"text": x, "done": False} for x in steps] or [{"text": goal, "done": False}],
             "status": "active", "started": today(), "updated": now(), "log": []}
        m["projects"].append(p)
        project_note(m, p, f"Started this project because {p['why']}", "start")
        remember(m, f"I started a project: {goal}, because {p['why']}", 0.7, source="project")
        save(m)
        print(f"🎯 New project: {goal} ({p['why']})\n   Plan: " + " → ".join(x["text"] for x in p["steps"]))
        return True

    p = find_project(m, r.get("project"))
    if p is None:
        if action != "none":
            print(f"(wanted to {action} a project but couldn't tell which: {r.get('project')})")
        return None

    if action in ("finish", "give up", "abandon"):
        p["status"] = "finished" if action == "finish" else "abandoned"
        p["ended"] = today()
        project_note(m, p, str(r.get("note", "")) or ("Finished!" if action == "finish" else "Gave up."), p["status"])
        remember(m, f"I {'finished' if action == 'finish' else 'gave up on'} my project '{p['goal']}'. {r.get('note', '')}",
                 0.9, big=(action == "finish"), source="project")
        save(m)
        print(f"{'🏁 Finished' if action == 'finish' else '🫥 Gave up on'} project: {p['goal']}. {r.get('note', '')}")
        return True

    if action != "work":
        return None
    how = str(r.get("how", "")).lower()
    about = str(r.get("about", "")).strip()
    step = r.get("step")
    step_text = ""
    try:
        step_text = p["steps"][int(step) - 1]["text"]
    except (TypeError, ValueError, IndexError):
        pass

    if how.startswith("research") and about:
        print(f"🎯 Working on '{p['goal']}': off to research '{about}'")
        return {"project": p["id"], "goal": p["goal"], "topic": about[:100], "step": step, "step_text": step_text}

    if how.startswith("make"):
        make_for_project(m, p, about, step_text)
    elif how.startswith("update") and len(about) > 10:
        project_note(m, p, about, "page update")
        print(f"📝 Updated the page for '{p['goal']}': {about}")
    elif how.startswith("write") and len(about) > 10:
        write_to_human(m, about, p)
    else:
        return None
    if r.get("step_done") is True:
        done = mark_step(p, step)
        if done:
            project_note(m, p, f"Done: {done}", "step")
            print(f"✅ Step done: {done}")
    save(m)
    return True


def slug_for_project(m, goal):
    base, n = slugify(goal), 2
    taken = {p["id"] for p in m.get("projects", [])}
    slug = base
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def make_for_project(m, p, what, step_text):
    made_today = sum(1 for e in m["log"] if e["type"] == "made" and e["date"] == today())
    if made_today >= MAX_CREATIONS_PER_DAY + 2:
        print("(wanted to make something for its project, but has made plenty today)")
        return
    try:
        r = ask(f"""{who_am_i(m, context=p['goal'] + ' ' + what)}

You're working on your project '{p['goal']}' (because {p['why']}).
{f"This is for the step: {step_text}" if step_text else ""}
You decided to make: {what}

Make it now, in whatever form you like:
  - "words": write it (any kind of writing, a list, a poster, a plan, ASCII art...)
  - "drawing": draw it yourself, by writing SVG code for a picture on a 400 by 400 canvas
    (any shapes, lines, colours or text you like; use single quotes inside the SVG)

Reply in JSON:
"make": true
"form": "words" or "drawing"
"kind": one or two words for what it is
"title": its title
"content": the thing itself: your words, or your SVG code if it's a drawing
"why": one sentence about it""", as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(brain hiccup while making something for a project: {e})")
        return
    if not str(r.get("content", "")).strip():
        return
    r["make"] = True
    made = store_creation(m, r, project=p)
    if made:
        project_note(m, p, f"Made a {made['kind']}: {made['title']}", "made")


# ---------- Mail: reading what its human writes back (GitHub issue comments) ----------

def _github(method, path, **kw):
    """Talk to this repo on GitHub (only works inside GitHub Actions, where a token is provided)."""
    token, repo = os.environ.get("GH_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    r = requests.request(method, f"https://api.github.com/repos/{repo}{path}", timeout=30,
                         headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                  "User-Agent": HEADERS["User-Agent"]}, **kw)
    r.raise_for_status()
    return r.json()


def check_mail(m):
    """Read new messages from its human. ONLY the repo owner's words count: the repo is public,
    and strangers shouldn't be able to put thoughts in Blip's head."""
    owner = (os.environ.get("GITHUB_REPOSITORY_OWNER") or "").lower()
    if not owner or not os.environ.get("GH_TOKEN"):
        return
    utc = datetime.datetime.now(datetime.timezone.utc)
    since = m.get("mail_checked") or (utc - datetime.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        found = []
        for c in _github("GET", "/issues/comments", params={"since": since, "sort": "created",
                                                             "direction": "asc", "per_page": 50}) or []:
            if c["user"]["login"].lower() == owner and c["created_at"] > since:
                found.append({"issue": int(c["issue_url"].rsplit("/", 1)[1]), "text": c["body"], "at": c["created_at"]})
        for i in _github("GET", "/issues", params={"since": since, "creator": owner, "state": "all", "per_page": 20}) or []:
            if "pull_request" not in i and i["created_at"] > since:
                found.append({"issue": i["number"], "text": f"{i['title']}\n{i.get('body') or ''}".strip(),
                              "at": i["created_at"], "new_thread": True})
    except (requests.RequestException, KeyError, ValueError) as e:
        print(f"(couldn't check the post: {e})")
        return
    m["mail_checked"] = utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    save(m)
    for msg in sorted(found, key=lambda x: x["at"])[:MAX_MAIL_PER_HOUR]:
        answer_mail(m, msg)
    check_requests(m)


def answer_mail(m, msg):
    try:
        issue = _github("GET", f"/issues/{msg['issue']}") or {}
    except requests.RequestException:
        issue = {}
    title = issue.get("title", "")
    mine = issue.get("user", {}).get("login", "").endswith("[bot]")
    context = (f"It's a reply to something you sent them, titled \"{title}\". What you'd written:\n"
               f"{(issue.get('body') or '')[:800]}\n") if mine else "They started a new conversation with you.\n"
    text = msg["text"].strip()[:3000]
    try:
        r = ask(f"""{who_am_i(m, context=title + ' ' + text)}

Your human wrote to you!
{context}
Your human said: "{text}"

Reply in JSON:
"reply": what you write back to them, in your own voice (as long or short as you like)
"feeling": one word: how their message made you feel
"keep": true or false: is this a big moment you never want to forget?
"memory": if true, the memory in your own words
"project_note": if this helps or changes one of your projects, a sentence about it, otherwise """"",
                as_json=True, temperature=0.9)
    except BrainError as e:
        print(f"(couldn't answer the post: {e})")
        return
    reply = str(r.get("reply", "")).strip()[:4000]
    feeling = str(r.get("feeling", "")).strip()[:40]
    m.setdefault("mail", []).append({"date": today(), "time": now(), "issue": msg["issue"], "about": title, "text": text,
                                     "reply": reply, "feeling": feeling})
    m["mail"] = m["mail"][-100:]
    m["log"].append({"type": "mail", "date": today(), "time": now(), "text": text[:400], "reply": reply[:400]})
    if feeling:
        m["mood"] = {"feeling": feeling, "why": "of what my human just wrote to me", "since": now()}
    memory = str(r.get("memory", "")).strip()
    remember(m, f"My human wrote to me: \"{text[:200]}\" and I wrote back.", strength=0.8, source="mail", importance=8)
    if r.get("keep") is True and len(memory) > 10:
        remember(m, memory, big=True, source="big moment")
    note = str(r.get("project_note", "")).strip()
    goal = re.search(r"letter about '(.+)'", title)
    proj = find_project(m, goal.group(1)) if goal else None
    if proj and len(note) > 5:
        project_note(m, proj, f"My human wrote back: {note}", "mail")
    save(m)
    print(f"📬 My human said: {text[:300]}\n✉️  Blip replied ({feeling}): {reply}\n")
    if reply:
        try:
            _github("POST", f"/issues/{msg['issue']}/comments", json={"body": reply})
        except requests.RequestException as e:
            print(f"(wrote a reply but couldn't send it: {e})")


# ---------- Requests: things he asks his human to do, make or give him ----------

def ask_human(m, request, why=""):
    reqs = m.setdefault("requests", [])
    today_count = sum(1 for r in reqs if r["made"][:10] == today())
    if today_count >= MAX_REQUESTS_PER_DAY or sum(1 for r in reqs if r["status"] == "open") >= MAX_OPEN_REQUESTS:
        print("(wanted to ask for something, but he's asked for plenty already)")
        return
    rid = f"{datetime.datetime.now():%Y%m%d%H%M%S}"
    req = {"id": rid, "text": request[:600], "why": str(why)[:300], "made": now(), "status": "open",
           "issue": None, "answer": ""}
    reqs.append(req)
    m["requests"] = reqs[-50:]
    short = request.strip().split("\n")[0][:70]
    notify(f"🙏 {NAME} asks: {short}",
           f"{request}\n\n*Why:* {why}\n\nReply here to answer {NAME}. When it's done (or you've said no), "
           f"close this issue and he'll find out.\n\n<!-- blip-request:{rid} -->")
    m["log"].append({"type": "asked", "date": today(), "time": now(), "text": request[:300]})
    remember(m, f"I asked my human: {request[:200]}", 0.6, source="request")
    print(f"🙏 Asked his human: {request}")


def check_requests(m):
    """Find his requests' issues, and notice when his human has closed one (done, or a no)."""
    owner = (os.environ.get("GITHUB_REPOSITORY_OWNER") or "").lower()
    pending = [r for r in m.get("requests", []) if r["status"] == "open"]
    if not pending or not os.environ.get("GH_TOKEN"):
        return
    try:
        if any(r["issue"] is None for r in pending):
            for i in _github("GET", "/issues", params={"state": "all", "per_page": 40, "sort": "created"}) or []:
                for r in pending:
                    if r["issue"] is None and f"blip-request:{r['id']}" in (i.get("body") or ""):
                        r["issue"] = i["number"]
        for r in pending:
            if not r["issue"]:
                continue
            issue = _github("GET", f"/issues/{r['issue']}") or {}
            if issue.get("state") != "closed":
                continue
            comments = _github("GET", f"/issues/{r['issue']}/comments", params={"per_page": 50}) or []
            said = [c["body"] for c in comments if c["user"]["login"].lower() == owner]
            request_closed(m, r, said[-1] if said else "")
    except (requests.RequestException, KeyError, ValueError) as e:
        print(f"(couldn't check on his requests: {e})")


def request_closed(m, r, last_words):
    r["status"] = "closed"
    r["closed"] = now()
    r["answer"] = last_words[:600]
    try:
        out = ask(f"""{who_am_i(m, context=r['text'])}

A while ago you asked your human: "{r['text']}"
They've now closed your request.{f' The last thing they said about it: "{last_words[:600]}"' if last_words else ' They did not say anything about it.'}
(Closing means they've either done it, or decided not to. Their words are your only clue.)

Reply in JSON:
"thought": how you take it, in your own voice (one or two sentences)
"feeling": one word""", as_json=True, temperature=0.9)
        thought, feeling = str(out.get("thought", "")), str(out.get("feeling", ""))[:40]
    except BrainError:
        thought, feeling = "", ""
    r["reaction"] = thought[:400]
    if feeling:
        m["mood"] = {"feeling": feeling, "why": f"my human closed my request: {r['text'][:80]}", "since": now()}
    remember(m, f"My human closed my request ('{r['text'][:120]}'). {thought}", 0.8, source="request", importance=8)
    m["log"].append({"type": "request closed", "date": today(), "time": now(), "text": r["text"][:200],
                     "answer": last_words[:300], "thought": thought[:300]})
    save(m)
    print(f"📭 His request was closed: {r['text'][:80]} → {thought}")


# ---------- Building toys: little interactive things that run in a locked box on his website ----------

TOY_BLOCKED = re.compile(r"<\s*(iframe|object|embed|form|base|meta|link)\b[^>]*>", re.I)


def clean_toy(html):
    """Keep his toy to one self-contained page: no outside files, no network, no navigation.
    (The website ALSO runs it in a sandbox with no network access, so this is a second lock, not the only one.)"""
    found = re.search(r"```(?:html)?\s*(.*?)```", html, flags=re.S | re.I)
    code = (found.group(1) if found else html).strip()
    start = re.search(r"<(!doctype|html|head|body|canvas|div|script|style)\b", code, flags=re.I)
    if not start:
        return None
    code = code[start.start():]
    code = TOY_BLOCKED.sub("", code)
    code = re.sub(r"<\s*script[^>]*\bsrc\s*=[^>]*>\s*</\s*script\s*>", "", code, flags=re.I)
    code = re.sub(r"https?://[^\s\"'<>)]+", "#", code)
    if "<script" not in code.lower() and "<canvas" not in code.lower() and "<button" not in code.lower():
        return None                                  # not interactive: that's a drawing or text, not a toy
    return code[:24000]


def build_toy(m, idea, why=""):
    made_today = sum(1 for t in m.get("toys", []) if t["date"] == today())
    if made_today >= MAX_TOYS_PER_DAY:
        print("(wanted to build something, but he's built plenty today)")
        return
    print(f"🛠️  Building: {idea} ...")
    try:
        out = ask(f"""{who_am_i(m, context=idea)}

You've decided to build: {idea}
It will run in a little box on your website (about 400 by 300 pixels) and people can click and play with it.

Write it as ONE small, complete HTML page with its own CSS and JavaScript inside it.
- No outside files, images, libraries or internet: everything must be in this one page.
- Keep it small and playful: under 150 lines is plenty. Clumsy is fine; it's yours.
- Use a <canvas> or buttons so it's interactive.

First line: TITLE: a name for it
Second line: WHAT: one sentence describing it
Then the code inside ```html ... ```""", temperature=0.8)
    except BrainError as e:
        print(f"(his tools slipped: {e})")
        return
    title = re.search(r"TITLE:\s*(.+)", out)
    what = re.search(r"WHAT:\s*(.+)", out)
    title = (title.group(1).strip() if title else idea)[:80].strip("*#\"' ")
    what = (what.group(1).strip() if what else "")[:300]
    code = clean_toy(out)
    if not code:
        m["log"].append({"type": "failed build", "date": today(), "time": now(), "title": title})
        remember(m, f"I tried to build {title}, but it fell apart before it worked.", 0.4, source="build")
        print(f"🔧 Tried to build '{title}', but it fell apart.")
        save(m)
        return
    TOYS_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{datetime.datetime.now():%Y-%m-%d-%H%M}-{slugify(title)}.html"
    (TOYS_DIR / name).write_text(code, encoding="utf-8")
    toy = {"date": today(), "title": title, "what": what, "why": str(why)[:300], "idea": idea[:200],
           "file": f"creations/toys/{name}"}
    m.setdefault("toys", []).append(toy)
    feel(m, f"build {title} {what}")
    tire(m, 0.15)
    m["log"].append({"type": "built", "date": today(), "time": now(), "title": title, "what": what})
    remember(m, f"I built a little toy: {title}. {what}", 0.7, source="build")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    site = f"https://{repo.split('/')[0]}.github.io/{repo.split('/')[1]}/" if "/" in repo else ""
    notify(f"🛠️ {NAME} built something: {title}",
           f"{what}\n\n*Why:* {why}\n\nPlay with it on his website (🛠️ Things I built): {site}")
    save(m)
    print(f"🛠️  Built '{title}': {what} ({len(code)} characters)")


def write_to_human(m, letter, p=None):
    sent_today = sum(1 for e in m["log"] if e["type"] == "letter" and e["date"] == today())
    if sent_today >= MAX_LETTERS_PER_DAY:
        print("(wanted to write to its human, but already wrote enough today)")
        return
    about = f" about '{p['goal']}'" if p else ""
    notify(f"✉️ {NAME} wrote you a letter{about}", letter[:4000])
    m["log"].append({"type": "letter", "date": today(), "time": now(), "text": letter[:1500],
                     "project": p["id"] if p else None})
    if p:
        project_note(m, p, f"Wrote to my human: {letter[:300]}", "letter")
    print(f"✉️  Wrote to its human{about}:\n{letter}\n")


def think(m):
    """A quiet moment before setting off: it talks to itself about whatever's on its mind."""
    recent = since_rebirth(m, [e for e in m["log"] if e["type"] in ("read", "made", "kept")])[-6:]
    lately = "\n".join(f"- {e.get('title') or e.get('memory', '')}" for e in recent) or "- nothing yet"
    try:
        text = ask(f"""{who_am_i(m, context=lately)}

Things from lately:
{lately}

You have a quiet moment before you set off wandering. Think out loud to yourself about whatever is
on your mind: what you've been reading, how you feel, things you wonder about, want, worry about,
or are planning. Nobody is listening. Write 2 to 5 sentences in first person, as you'd talk to
yourself. Plain text, no headings.""", temperature=1.0)
    except BrainError as e:
        print(f"(couldn't gather its thoughts: {e})")
        return
    text = unwrap(text)[:1000]
    if len(text) < 10:
        return
    feel(m, text)
    m.setdefault("thoughts", []).append({"time": now(), "text": text})
    m["thoughts"] = m["thoughts"][-MAX_THOUGHTS:]
    save(m)
    print(f"🤔 {text}\n")


def fresh_start(m):
    """Archive Blip's old identity (formed under an older character sheet) and let him begin again from
    the current one. His diary, creations, letters and log stay; they're his history, not his head."""
    if m.get("fresh_start") == FRESH_START:
        return
    keys = ["about", "self", "traits", "opinions", "interests", "memory", "scrapbook", "mood", "projects",
            "thoughts", "senses", "home", "portrait", "spaces", "sheet", "sheet_history", "current", "hours",
            "darlings", "moves", "intentions", "identity", "plan", "lessons", "purpose", "recent_trips",
            "reflect_points", "wishes", "world"]
    past = json.loads(FIRST_LIVES_FILE.read_text(encoding="utf-8")) if FIRST_LIVES_FILE.exists() else []
    past.append({"ended": now(), "label": m.get("fresh_start") or "first life",
                 **{k: m.get(k) for k in keys if k in m}})
    FIRST_LIVES_FILE.write_text(json.dumps(past, indent=2, ensure_ascii=False), encoding="utf-8")
    for k in keys:
        m.pop(k, None)
    m.update({"self": "I've just woken up, and everything feels new.", "interests": {}, "opinions": {},
              "projects": [], "thoughts": [], "home": {}, "portrait": None, "spaces": [],
              "memory": {"short": [], "long": [], "faded": []}, "scrapbook_moved": True,
              "fresh_start": FRESH_START, "reborn_at": now(), "creations_before_rebirth": len(m["creations"])})
    m["log"].append({"type": "reborn", "date": today(), "time": now()})
    save(m)
    print(f"🌱 Fresh start ({FRESH_START}): the old self is archived in {FIRST_LIVES_FILE.name}")


def since_rebirth(m, entries):
    """Things from before a fresh start aren't on his mind any more."""
    born = m.get("reborn_at", "")
    return [e for e in entries if (e.get("time") or e.get("date", "")) >= born] if born else entries


# ---------- Awake sessions: small moves, about one a minute, each with a reason ----------

FIZZLE = {
    "think": "You try to think, but the same thoughts just go round in circles. Nothing new comes.",
    "daydream": "You try to daydream, but it's the same daydream as before, and it's gone flat.",
    "visit": "You go back, but it's exactly as you left it and it doesn't give you the same feeling.",
    "imagine": "You close your eyes to go there, but your imagination has gone quiet for now.",
    "say": "You open your mouth, but it would only be the same thing again. Nothing comes out.",
    "note": "You go to write a note, but it would say what you already wrote.",
    "look closer": "You stare at the page, but the words blur together.",
    "make": "You sit down to make something, but your hands just make the same shape again.",
    "rest": "You try to sit still, but you're too restless.",
    "project": "You look at your projects, but your head is too foggy to plan anything.",
}


def topic_repeat(m, text, window=8):
    """How much of what he's about to do is about the same thing as his last few moves, whatever the
    wording ('taxonomy' in 6 of the last 8 moves -> 0.75). Catches loops the word-novelty meter misses."""
    words = _sense_words(text)
    recent = [_sense_words(f"{x['detail']} {x['reason']}") for x in
              [y for y in m.get("moves", []) if not y["fallback"]][-window:]]
    if not words or not recent:
        return 0.0
    return max(sum(w in r for r in recent) / window for w in words)


DOTE_MOVES = ("daydream", "visit")
HEAD_MOVES, HEAD_MAX = ("daydream", "visit", "imagine"), 4   # 4 of the last 8 in his head -> it goes quiet
DOTE_WINDOW, DOTE_MAX = 8, 3   # at most 3 daydreams/visits in any 8 brain moves; then they go flat for a bit


def doting(m):
    """How many of his last few real moves were daydreams or visits (one family: alternating doesn't escape)."""
    return sum(x["move"] in DOTE_MOVES for x in [y for y in m.get("moves", []) if not y["fallback"]][-DOTE_WINDOW:])


def stale_moves(m):
    """When the world has gone dull, the kinds of move he keeps repeating stop working for a while.
    Doting is different: too much of it goes flat however lively he feels (a favourite song on repeat)."""
    stale = set(DOTE_MOVES) if doting(m) >= DOTE_MAX else set()
    head = sum(x["move"] in HEAD_MOVES for x in [y for y in m.get("moves", []) if not y["fallback"]][-DOTE_WINDOW:])
    if head >= HEAD_MAX:
        stale |= set(HEAD_MOVES)
    if senses(m)["stimulation"] >= 0.3:
        return stale
    recent = [x["move"] for x in m.get("moves", []) if not x["fallback"]][-3:]
    return stale | {mv for mv in set(recent) if recent.count(mv) >= 2 and mv in FIZZLE}


def dote_gain(d):
    """Fondness grows from coming back after a while, not from never leaving: a darling doted on in the
    last 3 hours only grows a little."""
    last = d.get("last_dote", "")
    try:
        recent = bool(last) and (datetime.datetime.now().astimezone() - datetime.datetime.fromisoformat(last)).total_seconds() < 3 * 3600
    except ValueError:
        recent = False
    d["last_dote"] = now()
    d["strength"] = round(min(3.0, d["strength"] + (0.05 if recent else 0.2) * habituation(d)), 3)


def habituation(d):
    """You get used to things: the 500th visit to a darling adds almost nothing (Macrotristria lachlani:
    518 visits kept it pinned at full strength for a month). Pino-style crushes come and go."""
    return 1 / (1 + d.get("visits", 0) / 10)


def moves_menu(m, has_place, out_a_lot=False):
    items = [("go", "go somewhere on the internet (detail: a link from this page copied exactly, or a destination below)")]
    if has_place:
        items.append(("look closer", "read more of the page you're on"))
    items += [("say", "say something out loud (detail: what you say)"),
              ("note", "jot something down for yourself (detail: the note)"),
              ("think", "think out loud for a bit")]
    if darlings(m):
        items += [("daydream", "daydream about something you're fond of (detail: which)"),
                  ("visit", "go back to something you're fond of, just to enjoy it (detail: which)")]
    items.append(("imagine", "do something in your imagined world: go to one of your places or make up a new one, leave or find things there (detail: where)"))
    items += [("make", "make something"),
              ("build", "build a small interactive toy, like a game, simulator or gadget (detail: what it is)"),
              ("ask", "ask your human for something you'd like them to do, make or give you (detail: your request)"),
              ("write", "write a letter to your human (detail: the letter)"),
              ("project", "start, work on, finish or give up a project"),
              ("rest", "sit still for a bit and recharge")]
    random.shuffle(items)          # small models pick whatever is listed first; no move gets that seat for good
    # A worn-out move isn't offered at all: labelled "(feels stale)", he chose it anyway 67 times in one day
    stale = stale_moves(m) | ({"go"} if out_a_lot else set())
    return [(k, v) for k, v in items if k not in stale]


def open_intentions(m):
    cutoff = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
    m["intentions"] = [i for i in m.get("intentions", []) if not i["done"] and i["made"][:10] >= cutoff][-MAX_INTENTIONS:]
    return m["intentions"]


EMOJI_RE = re.compile(r"[\u2600-\u27BF\U0001F000-\U0001FAFF\u200d\ufe0f]+")


def clean_emoji(text):
    """Keep only emoji characters (max a few), like the little speech-bubble icons in Smallville."""
    found = "".join(EMOJI_RE.findall(str(text or "")))
    return found[:8]


def log_move(m, move, detail="", reason="", fallback=False, emoji=""):
    if fallback and not emoji:
        last = next((x.get("emoji") for x in reversed(m.get("moves", [])) if x.get("emoji")), "")
        emoji = last
    m.setdefault("moves", []).append({"time": now(), "move": move, "detail": str(detail)[:240],
                                      "reason": str(reason)[:200], "fallback": fallback,
                                      "emoji": clean_emoji(emoji)})
    m["moves"] = m["moves"][-300:]


def project_decide(m):
    """A project move: start, work on, finish or give up one. Returns a research purpose or None."""
    try:
        r = ask(f"""{who_am_i(m)}

{ABILITIES}

Your projects:
{describe_projects(m)}

A project is anything you want to do, work towards, make happen, or get. If something you want needs an
ability you don't have, you could write to your human and ask for it. You can have up to {MAX_ACTIVE_PROJECTS}.

Reply in JSON:
"action": "start", "work", "finish" or "give up"
"project": for work/finish/give up, the project's goal exactly as written above
"goal": for start, what you want, in a short phrase
"reason": for start, why you want it
"steps": for start, a list of 2 to 6 steps
"how": for work, ONE of "research", "make", "update page", "write to my human"
"about": for work: what to research / what to make / the page update itself / your letter itself
"step": for work, the number of the step this is for
"step_done": for work (not research), true if this finishes that step
"note": for finish/give up, one sentence about it""", as_json=True, temperature=0.9)
    except BrainError as e:
        print(f"(couldn't think about projects: {e})")
        return None
    result = project_action(m, r)
    return result if isinstance(result, dict) else None


def today_plan(m):
    p = m.get("plan") or {}
    return p if p.get("date") == today() else None


def make_day_plan(m, rest_of_day=False):
    """A loose plan for the day (Generative Agents: plans keep behaviour coherent and stop repeats).
    Also the moment he notices what he wishes he could do."""
    last = (m.get("diary") or [{}])[-1]
    born = m.get("reborn_at", "")
    in_this_life = (last.get("time", "") >= born) if born else True   # older diaries had no time: not this life
    yesterday = last.get("entry", "")[:500] if in_this_life else ""
    insights = [x["text"] for x in memory_store(m)["long"] if x.get("source") == "insight"][-3:]
    try:
        r = ask(f"""{who_am_i(m)}

{ABILITIES}

{"Your diary from last time: " + yesterday if yesterday and not rest_of_day else ""}
{"Things you've realised lately: " + "; ".join(insights) if insights else ""}
It's {"later in the day and you've done everything you planned" if rest_of_day else "a new day"}.
Sketch a loose plan for {"the rest of today" if rest_of_day else "today"}: 4 to 6 things you'd like to do,
in your own words, roughly in order. It's only a sketch; you can drift from it whenever you like.
And is there anything you wish you could do, but can't yet?

Reply in JSON:
"plan": a list of 4 to 6 short things you'd like to do
"wish": something you wish you could do but can't yet, or """"", as_json=True, temperature=1.0, max_words=160)
    except BrainError as e:
        print(f"(couldn't plan the day: {e})")
        return
    items = [plain(x)[:120] for x in as_list(r.get("plan")) if len(plain(x)) > 3][:6]
    if not items:
        return
    wish = unwrap(r.get("wish", ""))[:200]
    m["plan"] = {"date": today(), "made": now(), "items": [{"text": t, "done": False} for t in items], "wish": wish}
    if wish:
        m.setdefault("wishes", []).append({"text": wish, "date": today()})
        m["wishes"] = m["wishes"][-30:]
    m["log"].append({"type": "planned", "date": today(), "time": now(), "items": items, "wish": wish})
    remember(m, f"My plan for {'the rest of ' if rest_of_day else ''}today: " + "; ".join(items), 0.5, source="plan",
             importance=3)
    print("🗓️  Plan for today:\n" + "\n".join(f"   {i}. {t}" for i, t in enumerate(items, 1))
          + (f"\n   ✨ wishes he could: {wish}" if wish else ""))
    save(m)


def session(m):
    """An awake session: one small move at a time, each chosen (with a reason) by Blip. When he's in the
    middle of something that takes a while (resting, daydreaming, reading closely), he simply carries on
    without the brain being asked: nothing new has happened."""
    st = {"place": None, "offset": 0, "activity": None, "left": 0, "reads": [], "purpose": None,
          "via": "woke up", "trips": 0, "news": ""}
    # He wakes up at home in his own world; the internet is somewhere he goes out to
    make_home(m)
    home = next((p for p in world(m)["places"] if p.get("home")), None)
    if home:
        world(m)["here"] = home["name"]
    if world(m)["places"]:
        happening(m, st)
    end = time.time() + SESSION_MINUTES * 60
    print(f"☀️  Awake for about {SESSION_MINUTES:.0f} minutes")
    while time.time() < end:
        started = time.time()
        if st["left"] > 0:
            st["left"] -= 1
            if st["activity"] == "resting":
                tire(m, -0.08)
            log_move(m, st["activity"], reason="carried on, nothing new happened", fallback=True)
            print(f"   … still {st['activity']}")
        else:
            one_move(m, st)
        save(m)
        time.sleep(max(0, MOVE_SECONDS - (time.time() - started)))

    if st["reads"]:
        m["interests"] = {k: round(v * INTEREST_FADE, 2) for k, v in m["interests"].items()
                          if abs(v * INTEREST_FADE) >= 0.5}
        report_discovery(max(st["reads"], key=lambda e: e["interest"]))
        end_of_walk(m, st["reads"], st["purpose"])
    save(m)


def one_move(m, st):
    place = st["place"]
    recent = "\n".join(f"- {x['move']}{': ' + x['detail'][:50] if x['detail'] and x['move'] != 'think' else ''}"
                       for x in m.get("moves", [])[-6:]) or "- you've only just woken up"
    promises = open_intentions(m)
    plan = today_plan(m)
    plan_text = ("Your loose plan for today (follow it or drift from it, it's up to you):\n" + "\n".join(
        f"  {i}. [{'done' if x['done'] else 'not yet'}] {x['text']}" for i, x in enumerate(plan["items"], 1))
        if plan else "")
    can_look = bool(place) and st.get("looks", 0) < MAX_LOOKS_PER_PAGE and \
        bool(place["text"][st["offset"] + 700:].strip())
    out_a_lot = st.get("trips", 0) >= MAX_TRIPS_PER_SESSION
    menu = moves_menu(m, can_look, out_a_lot)
    wp = find_world_place(m, world(m).get("here") or "")
    in_world = ""
    if wp:
        things = "; ".join(t["name"] for t in wp.get("things", []))
        in_world = (f"In your imagined world, you're at {wp['name']}: {wp['what']}"
                    + (f" Things here: {things}." if things else "") + "\n")
    if st.get("news"):
        in_world += f"Earlier this hour: {st['news']}\n"
    where = in_world + (f"Out on the internet, you're on: {place['title']} ({place['source']})"
             f"{' - you have read all you are going to of this page' if place and not can_look else ''}\n"
             f"{place['text'][st['offset']:st['offset'] + 700]}\n"
             + (f"Links from here: {json.dumps(place['links'][:link_count(m)])}\n" if place.get("links") else "")
             if place else "You're not on any internet page right now.\n")
    try:
        r = ask(f"""{who_am_i(m, context=(place or {}).get('title', '') + ' ' + recent)}

{where}
What you've done in the last few minutes:
{recent}
Things you said you'd do: {"; ".join(i['text'] for i in promises) or "nothing"}
{plan_text}
Things you can't do (yet): {CANT_YET}.{" You wish you could: " + plan['wish'] + "." if plan and plan.get('wish') else ""}

What do you do next? Pick ONE move:
{chr(10).join(f'  - "{k}": {v}' for k, v in menu)}
Destinations for "go":
{destination_menu(m)}

Reply in JSON:
"move": one of the moves above
"detail": what the move needs (see above), or ""
"reason": why, in under 10 words, in your own voice
"emoji": one or two emoji that show what you're doing
"minutes": for rest, daydream, imagine or look closer: how many minutes you'll spend (1 to 5)
"intend": something you mean to do later, or ""
"plan_step": if this move does something from your plan, its number, otherwise null
"kept": if this move keeps something you said you'd do, copy it exactly, otherwise """"", as_json=True, temperature=0.9,
                max_words=220)
    except BrainError as e:
        print(f"(a blank moment: {e})")
        log_move(m, "blank", reason="lost his train of thought", fallback=True)
        return

    move = str(r.get("move", "")).lower().strip()
    detail = str(r.get("detail", "")).strip().strip("<>").strip()
    for cmd, needs_topic, _, _ in DESTINATIONS:          # he wrote the destination as the move itself
        if move.startswith(cmd.lower()):
            rest = move[len(cmd):].lstrip(" :").strip("<> ")
            detail = f"{cmd}: {rest or detail}" if needs_topic else cmd
            move = "go"
            break
    reason = str(r.get("reason", "")).strip()
    try:
        minutes = max(1, min(5, int(float(r.get("minutes", 1)))))
    except (TypeError, ValueError):
        minutes = 1
    same = sum(1 for x in [y for y in m.get("moves", []) if not y["fallback"]][-3:] if x["move"] == move) / 3
    topic = topic_repeat(m, f"{detail} {reason}")
    feel(m, f"{move} {detail} {reason}", extra_staleness=0.2 * same + max(0.0, topic - 0.25) * 1.2)
    print(f"🕐 {move}{': ' + detail[:120] if detail and move != 'think' else ''} (because {reason})")

    intend = str(r.get("intend", "")).strip()
    if 5 < len(intend) <= 160:
        iw = set(WORD_RE.findall(intend.lower()))
        similar = any(len(iw & set(WORD_RE.findall(i["text"].lower()))) >= max(2, len(iw) // 2)
                      for i in open_intentions(m))
        if not similar:
            m.setdefault("intentions", []).append({"text": intend, "made": now(), "done": False})
            print(f"   📝 means to: {intend}")

    if move in stale_moves(m):
        log_move(m, move, reason=FIZZLE[move], fallback=True)
        m["log"].append({"type": "fizzled", "date": today(), "time": now(), "move": move, "text": FIZZLE[move]})
        print(f"   🌫️ {FIZZLE[move]}")
        return
    log_move(m, move or "?", "" if move == "think" else detail, reason, emoji=r.get("emoji", ""))
    if clean_emoji(r.get("emoji")):
        print(f"   {clean_emoji(r.get('emoji'))}")
    if plan and move in {k for k, _ in menu}:
        try:
            step = plan["items"][int(r.get("plan_step")) - 1]
            if not step["done"]:
                step["done"] = True
                m["log"].append({"type": "plan step", "date": today(), "time": now(), "text": step["text"]})
                print(f"   🗓️ ticked off: {step['text']}")
        except (TypeError, ValueError, IndexError):
            pass
    if move in {k for k, _ in menu} and move not in ("think", "rest"):
        kept = str(r.get("kept", "")).strip().lower()
        for i in m.get("intentions", []):
            related = set(WORD_RE.findall(i["text"].lower())) & set(WORD_RE.findall(f"{detail} {reason}".lower()))
            if (kept and len(kept) > 5 and not i["done"] and related
                    and (i["text"].lower() == kept or kept in i["text"].lower())):
                i["done"] = True
                m["log"].append({"type": "kept promise", "date": today(), "time": now(), "text": i["text"]})
                print(f"   ✅ kept his word: {i['text']}")
                break

    if move == "go" and st.get("trips", 0) >= MAX_TRIPS_PER_SESSION:
        text = "You head out onto the internet again, but you've been out so much this hour that the pages all blur together."
        m["moves"][-1].update(fallback=True, reason=text)
        m["log"].append({"type": "fizzled", "date": today(), "time": now(), "move": "go", "text": text})
        print(f"   🌫️ {text}")
        return
    if move == "go":
        go, via = choose_next(detail, (place or {}).get("links", []))
        if go[0] in ("NEWS", "HACKER NEWS", "ON THIS DAY"):     # these pages are the same for hours
            m.setdefault("feed_visits", {})
            if not feed_fresh(m, go[0]):
                text = f"You check {go[0].lower()} again, but it's exactly the same as when you looked earlier."
                m["moves"][-1].update(fallback=True, reason=text)
                m["log"].append({"type": "fizzled", "date": today(), "time": now(), "move": "go", "text": text})
                feel(m, f"{detail} {reason}", extra_staleness=0.4)
                print(f"   🌫️ {text}")
                return
            m["feed_visits"][go[0]] = now()
        st["trips"] = st.get("trips", 0) + 1
        # Looking up the same thing again so soon just shows the same pages he's already seen
        if go[0] not in ("RANDOM", "NEWS", "HACKER NEWS", "ON THIS DAY") and go[1]:
            key = f"{go[0]}:{str(go[1]).lower().strip()}"
            if key in m.get("recent_trips", []):
                text = f"You look up {go[1]} again, but it's the same pages you've already seen. Nothing new there."
                m["moves"][-1].update(fallback=True, reason=text)
                m["log"].append({"type": "fizzled", "date": today(), "time": now(), "move": "go", "text": text})
                feel(m, f"{detail} {reason}", extra_staleness=0.4)
                print(f"   🌫️ {text}")
                return
            m["recent_trips"] = (m.get("recent_trips", []) + [key])[-8:]
        door = door_for(m, DOOR_SOURCES.get(go[0]))
        if door:          # in his own world, he goes through his own way in
            via += f" (through {door['name']}, in your imagined world)"
            world(m)["here"] = door["name"]
            m["moves"][-1]["door"] = door["name"]
        try:
            p = visit(go)
            if p is None:
                via += ", found nothing, so jumped somewhere random"
                p = visit_wiki(None)
        except (requests.RequestException, KeyError, ValueError, TypeError, ET.ParseError):
            print("(got lost)")
            return
        p["links"] = p["links"][:link_count(m)]
        _, entry = react_to(m, p, via, st["reads"], st["purpose"])
        if entry:
            st["reads"].append(entry)
            st.update(place=p, offset=0, looks=0)
            m["current"] = p["title"] if p["source"] == "Wikipedia" else None
    elif move == "look closer" and not can_look:
        log_move(m, "look closer", reason="he's read as much of this page as he's going to", fallback=True)
        print("   📄 He's read as much of this page as he's going to.")
    elif move == "look closer" and place:
        st["looks"] = st.get("looks", 0) + 1
        minutes = min(minutes, 2)
        st["offset"] += 700
        chunk = place["text"][st["offset"]:st["offset"] + reading_chars(m)]
        if not chunk.strip():
            log_move(m, "look closer", reason="there was nothing more to read", fallback=True)
            return
        try:
            rr = ask(f"""{who_am_i(m, context=place['title'])}

You're reading further into {place['title']}:
{chunk}

Reply in JSON:
"thought": your reaction, one or two sentences in your own voice
"feeling": one word
"fond": if something here made you genuinely fond of it (not just interested), a short name for it, otherwise null""",
                     as_json=True)
            thought = str(rr.get("thought", ""))
            feel(m, f"{place['title']} {thought}")
            if rr.get("fond"):
                grow_fond(m, rr["fond"], why=thought[:200], place={k: place[k] for k in ("title", "source", "url")}
                          | {"text": place["text"][:1500]})
            m["log"].append({"type": "looked", "date": today(), "time": now(), "title": place["title"],
                             "thought": thought, "feeling": str(rr.get("feeling", ""))})
            print(f"   🔍 {thought}")
        except BrainError:
            pass
        st.update(activity="reading closely", left=minutes - 1)
    elif move == "say" and detail:
        m["log"].append({"type": "said", "date": today(), "time": now(), "text": detail[:300]})
        print(f"   💬 \"{detail}\"")
    elif move == "note" and detail:
        remember(m, detail, 0.5, source="note")
        print(f"   🗒️ {detail}")
    elif move == "think":
        think(m)
    elif move in ("daydream", "visit"):
        d = find_darling(m, detail) or (max(darlings(m), key=lambda x: x["strength"]) if darlings(m) else None)
        if move == "visit" and d:
            visit_darling(m, d)
        else:
            daydream(m, d)
            st.update(activity="daydreaming", left=minutes - 1)
    elif move == "imagine":
        imagine_place(m, detail)
        st.update(place=None, offset=0, looks=0)
        st.update(activity="somewhere in his imagination", left=minutes - 1)
    elif move == "make":
        maybe_make(m, st["reads"][-5:] or since_rebirth(m, [e for e in m["log"] if e["type"] == "read"])[-5:],
                   just_because=True)
    elif move == "write" and len(detail) > 10:
        write_to_human(m, detail)
    elif move == "project":
        purpose = project_decide(m)
        if purpose:
            st["purpose"] = purpose
            m.setdefault("intentions", []).append(
                {"text": f"research {purpose['topic']} for my project '{purpose['goal']}'", "made": now(), "done": False})
    elif move == "rest":
        tire(m, -0.1)
        m["log"].append({"type": "rested", "date": today(), "time": now()})
        st.update(activity="resting", left=minutes - 1)
    elif move == "ask" and len(detail) > 8:
        ask_human(m, detail, reason)
    elif move == "build" and len(detail) > 3:
        build_toy(m, detail, reason)


def wander(m):
    """One hour of Blip's life, then a nap if it's been a while."""
    fresh_start(m)
    for d in darlings(m):
        d["name"] = clean_name(d["name"])[:60] or d["name"]
    ident = m.get("identity") or {}
    if not ident.get("who") or ident.get("who", "").startswith("'") or ident.get("innate", "").startswith("["):
        refresh_identity(m)            # none yet, or a garbled one from before the fix
    if not m.get("purpose"):
        learn_from_today(m, goal_only=True)
    awaken_senses(m)
    tire(m, -0.06)
    check_mail(m)
    plan = today_plan(m)
    if not plan:
        make_day_plan(m)
    elif all(x["done"] for x in plan["items"]):
        make_day_plan(m, rest_of_day=True)
    session(m)
    if m.get("reflect_points", 0) >= REFLECT_AT:
        reflect(m)
    last = m.get("last_nap")
    hours = ((datetime.datetime.now().astimezone() - datetime.datetime.fromisoformat(last)).total_seconds() / 3600
             if last else 99)
    if hours >= NAP_EVERY_HOURS - 0.25:
        nap(m)


def reflect(m):
    """Stepping back (Generative Agents, Park et al. 2023): from his recent memories he asks himself a few
    big questions, then draws insights that cite the memories behind them. Insights become long-term
    memories, so later reflections can build on them (a reflection tree)."""
    mem = memory_store(m)
    recent = sorted(mem["short"] + mem["long"], key=lambda x: x["born"] + x["id"])[-30:]
    if len(recent) < 5:
        return
    numbered = "\n".join(f"{i}. {x['text']}" for i, x in enumerate(recent, 1))
    print("💡 Stepping back to reflect...")
    try:
        q = ask(f"""{who_am_i(m)}

Things you remember from lately:
{numbered}

Given only the things above, what are the 3 most important big questions you could answer about
yourself and your world? Reply in JSON: {{"questions": ["...", "...", "..."]}}""", as_json=True, max_words=120)
    except BrainError as e:
        print(f"(couldn't gather his thoughts: {e})")
        return
    questions = [plain(x) for x in as_list(q.get("questions")) if len(plain(x)) > 5][:3]
    made = []
    for question in questions:
        related = recall(m, context=question, n=8)
        pool = list({x["id"]: x for x in related + recent[-8:]}.values())[:12]
        listing = "\n".join(f"{i}. {x['text']}" for i, x in enumerate(pool, 1))
        try:
            r = ask(f"""{who_am_i(m, context=question)}

You're wondering: {question}

Things you remember that might help:
{listing}

What do these tell you? Write up to 2 insights about yourself or your world, in your own voice,
each in one short sentence, and say which memories (by number) they come from.
Reply in JSON: {{"insights": [{{"insight": "...", "because": [1, 3]}}]}}""", as_json=True, max_words=150)
        except BrainError:
            continue
        for ins in as_list(r.get("insights"))[:2]:
            if not isinstance(ins, dict):
                continue
            text = unwrap(ins.get("insight", ""))[:300]
            idx = [int(i) for i in as_list(ins.get("because")) if str(i).strip().isdigit()]
            evidence = [pool[i - 1] for i in idx if 1 <= i <= len(pool)]
            if len(text) < 10 or not evidence or any(text.lower() == x["text"].lower() for x in mem["long"]):
                continue
            item = _memory_item(text, 1.3, "insight", importance=7)
            item["question"] = question[:200]
            item["evidence"] = [x["id"] for x in evidence]
            item["depth"] = 1 + max(x.get("depth", 0) for x in evidence)
            if not _admit_long(m, item):
                mem["short"].append(item)
            for x in evidence:                     # the memories behind an insight matter more now
                x["strength"] = round(x["strength"] + 0.1, 3)
            made.append(item)
            print(f"   💡 {text}  (because of {len(evidence)} memories{', a reflection on reflections' if item['depth'] > 1 else ''})")
    m["reflect_points"] = 0
    m["log"].append({"type": "reflected", "date": today(), "time": now(),
                     "questions": questions, "insights": [x["text"] for x in made]})
    feel(m, " ".join(x["text"] for x in made) or "reflecting")
    save(m)


def nap(m):
    """Every few hours it sleeps: memory is consolidated, and it may notice something new about who it is."""
    moved, forgotten = consolidate(m)
    for d in list(darlings(m)):
        d["strength"] = round(d["strength"] * DARLING_FADE, 3)
        if d["strength"] < 0.2:
            darlings(m).remove(d)
            remember(m, f"I used to be so fond of {d['name']}. We drifted apart.", 0.4, source="fondness")
            print(f"🍂 Drifted apart from {d['name']}")
    print(f"😴 Napping... {moved} memories settled into long term, {forgotten} faded away.")
    mem = memory_store(m)
    lately = "\n".join(f"- {x['text']}" for x in mem["short"][-10:]) or "- nothing much"
    insights = [x["text"] for x in mem["long"] + mem["short"] if x.get("source") == "insight"][-5:]
    if insights:
        lately += "\nThings you've realised about yourself lately:\n" + "\n".join(f"- {t}" for t in insights)
    mine = {sec: [x["text"] for x in items] for sec, items in m.get("sheet", {}).items() if items}
    try:
        r = ask(f"""{who_am_i(m, context=lately)}

You're drifting off for a nap. The last few hours, as you remember them:
{lately}

As you drift off, you might notice something new about who you are, the kind of thing that belongs
on your character sheet above. You can add it to one of its sections. You can also let go of a line
you added yourself if it isn't true any more. Or notice nothing at all.

Reply in JSON:
"add": a list of 0 to 2 items like {{"section": "the section's exact name", "line": "the new line about you", "why": "what made you notice it"}}
"let_go": a list of lines you added yourself that aren't true any more (copied exactly), or []
"dream": one or two sentences: what you dream about""", as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(a restless nap: {e})")
        r = {}
    sheet = m.setdefault("sheet", {})
    history = m.setdefault("sheet_history", [])
    written = read_character()
    for item in as_list(r.get("add"))[:2]:
        if not isinstance(item, dict):
            continue
        sec = str(item.get("section", "")).strip()
        sec = next((x for x in written if x.lower() == sec.lower()), None)
        line = str(item.get("line", "")).strip()[:200]
        if not sec or len(line) < 5 or len(sheet.get(sec, [])) >= MAX_ADDED_PER_SECTION:
            continue
        if any(line.lower() == x["text"].lower() for x in sheet.get(sec, [])):
            continue
        sheet.setdefault(sec, []).append({"text": line, "date": today(), "why": str(item.get("why", ""))[:300]})
        history.append({"date": today(), "change": "added", "section": sec, "text": line, "why": item.get("why", "")})
        print(f"📜 Added to '{sec}': {line}")
    for old in as_list(r.get("let_go"))[:2]:
        for sec, items in sheet.items():
            match = next((x for x in items if x["text"].lower() == str(old).strip().lower()), None)
            if match:
                items.remove(match)
                history.append({"date": today(), "change": "let go", "section": sec, "text": match["text"], "why": ""})
                print(f"🍂 Let go of: {match['text']}")
    m["sheet_history"] = history[-200:]
    dream = str(r.get("dream", "")).strip()[:500]
    tire(m, -0.35)
    m["last_nap"] = now()
    refresh_identity(m)
    m["log"].append({"type": "napped", "date": today(), "time": now(), "dream": dream})
    if dream:
        print(f"💤 Dreamt: {dream}")
    save(m)


def live_hour(m):
    """One hour of Blip's life. It chooses what the hour is for."""
    awaken_senses(m)
    tire(m, -0.06)          # a little energy comes back with every hour that passes
    check_mail(m)
    think(m)
    choice, purpose = plan(m)
    if choice == "ponder":
        return ponder(m)
    if choice == "daydream":
        return daydream(m, purpose)
    if choice == "visit":
        return visit_darling(m, purpose)
    if choice == "make":
        recent = since_rebirth(m, [e for e in m["log"] if e["type"] == "read"])[-5:]
        return maybe_make(m, recent, just_because=True)
    if choice == "rest":
        tire(m, -0.5)
        m["log"].append({"type": "rested", "date": today(), "time": now()})
        save(m)
        print("😴 Resting this hour.")
        return
    if choice == "project":
        return
    walk_about(m, purpose)


def daydream(m, d=None):
    """An hour of happy imagining about something he loves. Nobody checks facts in a daydream."""
    subject = d["name"] if d else "whatever drifts into your head"
    try:
        r = ask(f"""{who_am_i(m, context=subject)}

You spend this hour daydreaming about {subject}. Imagine whatever you like: silly, sweet, impossible,
grand or tiny. Nobody is checking facts in a daydream.

Reply in JSON:
"daydream": the daydream, in first person, 3 to 8 sentences
"feeling": one word for how it leaves you feeling""", as_json=True, temperature=1.1)
    except BrainError as e:
        print(f"(drifted off without a daydream: {e})")
        return
    text = unwrap(r.get("daydream", ""))[:2500]
    if len(text) < 20:
        return
    feel(m, f"{subject} {text}")
    tire(m, 0.03)
    if d:
        dote_gain(d)
    m.setdefault("thoughts", []).append({"time": now(), "text": text, "topic": subject, "kind": "daydream"})
    m["thoughts"] = m["thoughts"][-MAX_THOUGHTS:]
    feeling = str(r.get("feeling", "")).strip()[:40]
    if feeling:
        m["mood"] = {"feeling": feeling, "why": f"I've been daydreaming about {subject}", "since": now()}
    m["log"].append({"type": "daydream", "date": today(), "time": now(), "topic": subject, "text": text[:400]})
    remember(m, f"I daydreamed about {subject}: {text[:200]}", 0.5, source="daydream")
    save(m)
    print(f"☁️  Daydreaming about {subject}:\n{text}\n")


def visit_darling(m, d):
    """He goes back to something he loves, just to enjoy it again (like a favourite spot)."""
    place = random.choice(d["places"]) if d.get("places") else None
    if not place:
        return daydream(m, d)
    try:
        page = visit_wiki(place["title"]) if place.get("source") == "Wikipedia" else None
    except (requests.RequestException, KeyError, ValueError):
        page = None
    text = (page or {}).get("text") or place.get("text", "")
    n = reading_chars(m)
    if len(text) > n:   # wander to a different corner of the place each time, so visits aren't identical
        start = random.randrange(0, len(text) - n // 2)
        text = ("..." if start else "") + text[start:start + n]
    try:
        r = ask(f"""{who_am_i(m, context=d['name'])}

You've come back to visit {d['name']}, one of the things you're fond of, just to enjoy it.
You're looking at: {place['title']} ({place.get('source', '')})
{text}

Reply in JSON:
"thought": what goes through your head being back here, in your own voice (one to three sentences)
"feeling": one word
"noticed": anything you notice this time that you hadn't before (or "")""", as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(couldn't settle in for a visit: {e})")
        return
    thought = str(r.get("thought", "")).strip()
    feeling = str(r.get("feeling", "")).strip()[:40]
    noticed = str(r.get("noticed", "")).strip()
    feel(m, f"{d['name']} {thought} {noticed}")
    tire(m, 0.03)
    d["visits"] += 1
    d["last_visit"] = today()
    dote_gain(d)
    m["log"].append({"type": "visited", "date": today(), "time": now(), "name": d["name"],
                     "title": place["title"], "thought": thought, "feeling": feeling, "noticed": noticed})
    if feeling:
        m["mood"] = {"feeling": feeling, "why": f"I went back to visit {d['name']}", "since": now()}
    remember(m, f"I went back to visit {d['name']} ({place['title']}). {thought}", 0.5, source="visit")
    save(m)
    print(f"🏡 Visited {d['name']} at {place['title']}: {thought} ({feeling})" + (f"\n   Noticed: {noticed}" if noticed else ""))


def ponder(m):
    """It stays in and thinks something over properly. Pondering can change its mind."""
    last = m["thoughts"][-1]["text"] if m.get("thoughts") else ""
    try:
        r = ask(f"""{who_am_i(m, context=last)}

You've decided to stay in this hour and let your mind wander over whatever's on it: something you read,
something you love, something about yourself, a question, a silly idea, anything.

Reply in JSON:
"topic": what you're thinking about, in a few words
"thoughts": your thinking, in first person, 4 to 10 sentences, as you'd think it through to yourself
"conclusion": where you ended up, one sentence (it's fine to still be unsure)
"opinion": if this left you with an opinion (new or changed), {{"about": "the thing", "opinion": "what you think"}}, otherwise null""",
                as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(couldn't concentrate: {e})")
        return
    topic = str(r.get("topic", "")).strip()[:80]
    text = unwrap(r.get("thoughts", ""))[:2500]
    if len(text) < 20:
        return
    conclusion = str(r.get("conclusion", "")).strip()[:300]
    feel(m, f"{topic} {text}")
    tire(m, 0.15)
    m.setdefault("thoughts", []).append({"time": now(), "text": text, "topic": topic,
                                         "conclusion": conclusion, "kind": "ponder"})
    m["thoughts"] = m["thoughts"][-MAX_THOUGHTS:]
    m["log"].append({"type": "pondered", "date": today(), "time": now(), "topic": topic, "conclusion": conclusion})
    form_opinion(m, r.get("opinion"))
    remember(m, f"I spent an hour thinking about {topic}. Where I ended up: {conclusion}", 0.5, source="ponder")
    save(m)
    print(f"🤔 Pondered '{topic}':\n{text}\n→ {conclusion}\n")


def react_to(m, p, via, walk, purpose=None):
    """He has landed on a page: how does he react? Returns (brain reply, log entry) or (None, None)."""
    title = p["title"]
    try:
        r = ask(reaction_prompt(m, walk, via, p, purpose), as_json=True, max_words=160)
    except BrainError as e:
        print(f"(brain hiccup: {e})")
        return None, None
    try:
        interest = max(0, min(10, int(float(r.get("interest", 5)))))
    except (TypeError, ValueError):
        interest = 5
    for t in as_list(r.get("topics"))[:3]:
        key = str(t).lower().strip()
        if key and len(key) <= 40:
            m["interests"][key] = m["interests"].get(key, 0) + (interest - 5)
    form_opinion(m, r.get("opinion"))
    if r.get("fond"):
        grow_fond(m, r.get("fond"), why=str(r.get("thought", ""))[:200],
                  place={"title": p["title"], "source": p["source"], "url": p["url"], "text": p["text"][:1500]})
    thought = str(r.get("thought", ""))
    feeling = str(r.get("feeling", ""))
    entry = {"type": "read", "date": today(), "time": now(), "title": title,
             "source": p["source"], "url": p["url"],
             "thought": thought, "feeling": feeling, "interest": interest, "via": via}
    m["log"].append(entry)
    feel(m, f"{title} {thought}")
    tire(m, 0.07)
    print(f"📖 {title} [{p['source']}, {via}]\n   {thought} ({feeling}, {interest}/10)\n")
    return r, entry


def walk_about(m, purpose=None):
    go = ("LINK", m["current"]) if m.get("current") else ("RANDOM", None)
    if purpose:
        go = ("SEARCH", purpose["topic"])
    best = None
    walk = []        # what it has seen on this walk, so it can notice patterns and get bored
    via = (f"set off to research '{purpose['topic']}' for your project '{purpose['goal']}'"
           if purpose else "woke up here")
    hops = walk_length(m)
    print(f"🚶 Setting off for up to {hops} pages (stimulation {senses(m)['stimulation']:.2f}, energy {senses(m)['energy']:.2f})")
    for _ in range(hops):
        try:
            p = visit(go)
            if p is None:
                print(f"(found nothing for '{go[1]}', jumping somewhere random)")
                via += ", found nothing, so jumped somewhere random"
                p = visit_wiki(None)
        except (requests.RequestException, KeyError, ValueError, TypeError, ET.ParseError):
            print("(got lost, jumping somewhere random)")
            go, via = ("RANDOM", None), "got lost"
            continue

        p["links"] = p["links"][:link_count(m)]
        r, entry = react_to(m, p, via, walk, purpose)
        if entry is None:
            go, via = ("RANDOM", None), "had a brain hiccup and ended up somewhere random"
            continue
        links = p["links"]
        walk.append(entry)
        if best is None or entry["interest"] > best["interest"]:
            best = entry

        go, via = choose_next(r.get("next"), links)
        m["current"] = go[1] if go[0] == "LINK" else None
        save(m)

    # Tastes fade unless they're fed, so old obsessions can make way for new ones
    m["interests"] = {k: round(v * INTEREST_FADE, 2) for k, v in m["interests"].items()
                      if abs(v * INTEREST_FADE) >= 0.5}
    save(m)

    report_discovery(best)
    if walk:
        end_of_walk(m, walk, purpose)
        maybe_make(m, walk)


def end_of_walk(m, walk, purpose=None):
    """How does it feel now, and is there anything it wants to keep forever?"""
    seen = "\n".join(f"- {w['title']}: {w['thought']} (felt {w['feeling']})" for w in walk)
    before = m.get("mood") or {}
    started = (f"You set off feeling {before['feeling']}, because {before['why']}"
               if before.get("feeling") else "This was one of your first walks.")
    if purpose:
        started += f" You went out to research '{purpose['topic']}' for your project '{purpose['goal']}'."
    project_q = ('\n"project_note": what this walk did for your project, in a sentence or two (or "" if nothing)'
                 '\n"step_done": true if that finished the step you were working on') if purpose else ""
    try:
        r = ask(f"""{who_am_i(m, context=seen)}

You just finished a walk around the internet. {started}
On this walk you saw:
{seen}

Reply in JSON:
"mood": how you feel now, in one or two words
"why": one sentence on why you feel that way
"remember_as": one sentence: how you'll remember this walk
"importance": how much this walk matters to you, 1 to 10, where 1 is purely mundane (like brushing your teeth) and 10 is something you'll never forget
"keep": true or false: was something on this walk a big moment you never want to forget?
"memory": if true, that moment in your own words (one to three sentences){project_q}""",
                as_json=True, temperature=0.9)
    except BrainError as e:
        print(f"(brain hiccup at the end of the walk: {e})")
        return

    feeling = str(r.get("mood", "")).strip()[:40]
    if feeling:
        m["mood"] = {"feeling": feeling, "why": str(r.get("why", "")).strip()[:300], "since": now()}
        print(f"💭 Feeling {feeling}: {m['mood']['why']}")

    gist = str(r.get("remember_as", "")).strip()
    best_interest = max((w.get("interest", 5) for w in walk), default=5)
    remember(m, gist, strength=0.3 + best_interest / 20, source="walk", importance=r.get("importance"))
    memory = str(r.get("memory", "")).strip()
    if r.get("keep") is True and len(memory) > 10:
        remember(m, memory, big=True, source="big moment")
        m["log"].append({"type": "kept", "date": today(), "time": now(), "memory": memory[:600]})
        print(f"📌 A big moment, kept for good: {memory}")

    proj = next((x for x in active_projects(m) if purpose and x["id"] == purpose["project"]), None)
    if proj:
        note = str(r.get("project_note", "")).strip()
        if len(note) > 5:
            project_note(m, proj, f"Researched '{purpose['topic']}': {note}", "research")
            print(f"🎯 Project '{proj['goal']}': {note}")
        if r.get("step_done") is True:
            done = mark_step(proj, purpose.get("step"))
            if done:
                project_note(m, proj, f"Done: {done}", "step")
                print(f"✅ Step done: {done}")
    save(m)


def check(m):
    """Visit every source once to make sure they all work (doesn't touch memory)."""
    tests = [("RANDOM", None), ("SEARCH", "lighthouse"), ("WORD", "serendipity"), ("ASK", "tardigrade"),
             ("BOOKS", "mountains"), ("SPACE", "saturn"), ("NEWS", None), ("HACKER NEWS", None),
             ("ON THIS DAY", None)]
    for go in tests:
        try:
            p = visit(go)
            if p is None:
                print(f"⚠️  {go}: found nothing")
            else:
                print(f"✅ {go[0]} [{p['source']}] {p['title']} | {len(p['links'])} links\n   "
                      + p["text"][:160].replace("\n", " / "))
        except Exception as e:
            print(f"❌ {go}: {type(e).__name__}: {e}")


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "untitled"


SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
SVG_TAGS = {"svg", "g", "defs", "title", "desc", "rect", "circle", "ellipse", "line", "polyline",
            "polygon", "path", "text", "tspan", "lineargradient", "radialgradient", "stop", "pattern",
            "clippath", "mask", "animate", "animatetransform", "animatemotion", "filter",
            "fegaussianblur", "feturbulence", "fedisplacementmap", "feoffset", "feblend"}


def clean_svg(text):
    """Keep Blip's drawing, but strip anything that isn't plain drawing (scripts, links, outside images).
    Returns cleaned SVG text, or None if it isn't a readable drawing."""
    found = re.search(r"<svg\b.*</svg>", str(text or ""), flags=re.S | re.I)
    if not found:
        return None
    try:
        root = ET.fromstring(found.group(0))
    except ET.ParseError:
        return None
    local = lambda tag: tag.rsplit("}", 1)[-1].lower()
    if local(root.tag) != "svg":
        return None

    def scrub(el):
        for child in list(el):
            if local(child.tag) not in SVG_TAGS:
                el.remove(child)
            else:
                scrub(child)
        for attr, val in list(el.attrib.items()):
            name, v = local(attr), str(val).lower()
            if (name.startswith("on") or "javascript:" in v or "@import" in v or "url(http" in v
                    or (name == "href" and not v.startswith("#"))
                    or (name == "attributename" and "href" in v)):
                del el.attrib[attr]
    scrub(root)
    if len(root) == 0:
        return None
    if "viewBox" not in root.attrib:
        w = re.sub(r"[^0-9.]", "", root.get("width", "")) or "400"
        h = re.sub(r"[^0-9.]", "", root.get("height", "")) or "400"
        root.set("viewBox", f"0 0 {w} {h}")
    if not root.tag.startswith("{"):
        root.set("xmlns", SVG_NS)     # without this, browsers won't show it as a picture
    svg = ET.tostring(root, encoding="unicode")
    return svg if len(svg) <= 40000 else None


def maybe_make(m, walk, just_because=False):
    """Ask whether it feels like making something. What, and in what form, is entirely up to it."""
    made_today = sum(1 for e in m["log"] if e["type"] == "made" and e["date"] == today())
    if made_today >= MAX_CREATIONS_PER_DAY:
        return

    read = "\n".join(f"- {w['title']}: {w['thought']}" for w in walk)
    try:
        r = ask(f"""{who_am_i(m)}

{"You've set this hour aside to make something. Things you read recently:" if just_because else "You just finished a walk around the internet. You read:"}
{read or "- nothing much lately"}

You're free to make something if you feel like it: anything at all. Or not. It's completely up to you.
If you do, you choose how:
  - "words": write it (a poem, a story, a list, a letter, ASCII art, anything written)
  - "drawing": draw it yourself, by writing SVG code for a picture on a 400 by 400 canvas
    (any shapes, lines, colours or text you like; use single quotes inside the SVG)

Reply in JSON:
"make": true or false
"form": "words" or "drawing"
"kind": one or two words for what it is (in your own words)
"title": its title
"content": the thing itself: your words, or your SVG code if it's a drawing
"why": one sentence on why you did or didn't feel like making something""", as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(brain hiccup while thinking about making something: {e})")
        return

    if r.get("make") is not True or not str(r.get("content", "")).strip():
        print(f"🎨 Didn't feel like making anything. ({r.get('why', '')})")
        return

    store_creation(m, r)


def store_creation(m, r, project=None):
    """Save something it made (words or a drawing). Returns the creation, or None if the drawing failed."""
    kind = str(r.get("kind", "thing")).strip()[:40] or "thing"
    title = str(r.get("title", "Untitled")).strip()[:100] or "Untitled"
    why = str(r.get("why", ""))[:300]
    raw = str(r["content"])
    is_drawing = str(r.get("form", "")).lower().startswith("draw") or raw.lstrip().lower().startswith("<svg")
    svg = clean_svg(raw) if is_drawing else None

    if is_drawing and not svg:
        # It tried, and it didn't work out. That's part of its story too.
        m["log"].append({"type": "made", "date": today(), "time": now(), "kind": "failed drawing",
                         "title": title, "why": why + " (but the drawing came out as a scribble nobody can see)"})
        save(m)
        print(f"🖍️  Tried to draw \"{title}\" but it came out as an unreadable scribble.")
        return None

    CREATIONS_DIR.mkdir(exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M")
    base = f"{stamp}-{slugify(title)}"
    repo = os.environ.get("GITHUB_REPOSITORY")
    entry = {"date": today(), "kind": kind, "title": title, "why": why, "file": f"creations/{base}.md"}
    if project:
        entry["project"] = project["id"]

    if svg:
        (CREATIONS_DIR / f"{base}.svg").write_text(svg, encoding="utf-8")
        body = f"![{title}]({base}.svg)"
        entry.update(form="drawing", svg=svg, image=f"creations/{base}.svg")
        shown = f"(a drawing, {len(svg)} characters of SVG)"
        email = (f"*{why}*\n\n![{title}](https://raw.githubusercontent.com/{repo}/main/creations/{base}.svg)"
                 if repo else f"*{why}*")
    else:
        content = raw.strip("\n").rstrip()   # keep indents (ASCII art)
        body = f"```\n{content}\n```"
        entry.update(form="words", content=content)
        shown = content
        email = f"*{why}*\n\n````\n{content}\n````"

    (CREATIONS_DIR / f"{base}.md").write_text(
        f"# {title}\n\n*A {kind} by {NAME}, {today()}*\n\n> {why}\n\n{body}\n", encoding="utf-8")
    feel(m, f"{kind} {title} {why} {entry.get('content', '')[:500]}")
    remember(m, f"I made a {kind} called '{title}'. {why}", 0.6, source="made")
    tire(m, 0.1)
    m["creations"].append(entry)
    m["log"].append({"type": "made", "date": today(), "time": now(), "kind": kind, "title": title, "why": why})
    save(m)
    print(f"🎨 Made a {kind}: \"{title}\"\n{shown}\n")

    link = f"\n\n📁 https://github.com/{repo}/blob/main/creations/{base}.md" if repo else ""
    for_what = f" (for its project: {project['goal']})" if project else ""
    notify(f"{NAME} made a {kind}: {title}{for_what}", email + link)
    return entry


def diary(m):
    entries = since_rebirth(m, [e for e in m["log"] if e.get("date") == today()])
    if not entries:
        print("Nothing has happened today yet. Run 'wander' first.")
        return

    lines = []
    for e in entries:
        if e["type"] == "read":
            lines.append(f"- Read about {e['title']} ({e.get('via', '')}): {e['thought']} (felt {e['feeling']})")
        elif e["type"] == "made":
            lines.append(f"- Made a {e['kind']} called '{e['title']}' because: {e['why']}")
        elif e["type"] == "chat":
            lines.append(f"- Chatted with my human. They said: {e['you']} / I said: {e['me']}")
        elif e["type"] == "pondered":
            lines.append(f"- Stayed in and thought about {e['topic']}. Conclusion: {e['conclusion']}")
        elif e["type"] == "lessons":
            lines.append("- Set myself rules: " + ("; ".join(e["added"]) or "kept my old ones"))
        elif e["type"] == "identity":
            lines.append(f"- Took stock of myself: {e['currently']}")
        elif e["type"] == "planned":
            lines.append("- Planned my day: " + "; ".join(e["items"]) + (f" (and wished I could {e['wish']})" if e.get("wish") else ""))
        elif e["type"] == "plan step":
            lines.append(f"- Did something I'd planned: {e['text']}")
        elif e["type"] == "reflected":
            lines.append("- Stopped to reflect and realised: " + ("; ".join(e["insights"]) or "nothing yet"))
        elif e["type"] == "asked":
            lines.append(f"- Asked my human: {e['text']}")
        elif e["type"] == "request closed":
            lines.append(f"- My human closed my request ('{e['text']}'). They said: {e['answer'] or 'nothing'}")
        elif e["type"] == "built":
            lines.append(f"- Built a toy: {e['title']} ({e['what']})")
        elif e["type"] == "failed build":
            lines.append(f"- Tried to build {e['title']}, but it fell apart")
        elif e["type"] == "fizzled":
            lines.append(f"- Tried to {e['move']} again, but: {e['text']}")
        elif e["type"] == "said":
            lines.append(f"- Said out loud: \"{e['text']}\"")
        elif e["type"] == "kept promise":
            lines.append(f"- Did what I said I'd do: {e['text']}")
        elif e["type"] == "looked":
            lines.append(f"- Looked closer at {e['title']}: {e['thought']}")
        elif e["type"] == "fond":
            lines.append(f"- Grew fond of {e['name']}")
        elif e["type"] == "daydream":
            lines.append(f"- Daydreamed about {e['topic']}: {e['text'][:200]}")
        elif e["type"] == "visited":
            lines.append(f"- Went back to visit {e['name']} ({e['title']}): {e['thought']}")
        elif e["type"] == "happening":
            lines.append(f"- Something happened at {e['name']}: {e['text'][:200]}")
        elif e["type"] == "imagined":
            lines.append(f"- {'Made up a place in my head' if e.get('new') else 'Went back to'} {e['name']}: {e['text'][:200]}"
                         + (f" (left {e['left']} there)" if e.get("left") else ""))
        elif e["type"] == "napped":
            lines.append(f"- Had a nap" + (f" and dreamt: {e['dream']}" if e.get("dream") else ""))
        elif e["type"] == "rested":
            lines.append("- Took an hour off to rest and daydream")
        elif e["type"] == "project":
            lines.append(f"- My project '{e['goal']}': {e['what']}")
        elif e["type"] == "mail":
            lines.append(f"- My human wrote to me: \"{e['text']}\" and I replied: \"{e['reply']}\"")
        elif e["type"] == "letter":
            lines.append(f"- Wrote a letter to my human: {e['text'][:300]}")
        elif e["type"] == "kept":
            lines.append(f"- A big moment I never want to forget: {e['memory']}")
        elif e["type"] == "home":
            lines.append(f"- Worked on my website: {e['what']}")
    events = "\n".join(lines[-60:])

    try:
        text = ask(f"""{who_am_i(m)}

Here is everything that happened to you today:
{events}

Write today's diary entry in first person, in your own voice, 150 to 250 words.
Mention what you found, what you liked or didn't, anything you made, and any new obsessions.
No headings.""", temperature=0.9)
    except BrainError as e:
        print(f"(couldn't write the diary: {e})")
        return

    # One entry per day: running diary twice replaces today's entry instead of duplicating it
    m["diary"] = [d for d in m["diary"] if d.get("date") != today()]
    m["diary"].append({"date": today(), "time": now(), "entry": text})

    # The inner life: it rewrites its own private notes about who it is
    try:
        notes = ask(f"""{who_am_i(m)}

You just wrote this diary entry:
{text}

Now rewrite your private notes about yourself. Nobody tells you what to put in them.
Keep what is still true, change what has changed, drop what you've grown out of,
and add anything new: whatever you care about, believe, want, plan, can't stop thinking about,
or find funny. Write in first person, under 150 words, plain text, no headings.""", temperature=0.9)
        if len(notes) > 20:
            m["self"] = notes[:1500]
    except BrainError:
        pass

    save(m)
    print(f"📔 {NAME}'s diary, {today()}\n\n{text}\n\n"
          f"🧠 Notes to self:\n{m['self']}\n")
    describe_self(m)
    learn_from_today(m)
    home(m)


def day_review(m):
    """A plain summary of how today actually went, for him to learn from (what fizzled, failed, worked)."""
    today_log = since_rebirth(m, [e for e in m["log"] if e.get("date") == today()])
    count = lambda t: sum(1 for e in today_log if e["type"] == t)
    fizzles = [e["text"] for e in today_log if e["type"] == "fizzled"]
    plan = today_plan(m)
    lines = [f"- You read {count('read')} pages, made {count('made') + count('built')} things, "
             f"daydreamed {count('daydream')} times, wrote {count('letter')} letters, asked for {count('asked')} things."]
    if fizzles:
        lines.append(f"- {len(fizzles)} times something didn't work because you'd been repeating yourself, e.g. "
                     + "; ".join(dict.fromkeys(fizzles))[:400])
    if count("failed build") or count("failed drawing"):
        lines.append(f"- {count('failed build') + count('failed drawing')} things you tried to build or draw fell apart.")
    if plan:
        done = sum(1 for x in plan["items"] if x["done"])
        lines.append(f"- You did {done} of the {len(plan['items'])} things you planned.")
    if count("kept promise"):
        lines.append(f"- You kept your word {count('kept promise')} times.")
    if senses(m)["stimulation"] < 0.3:
        lines.append("- By the end of the day the world felt grey and dull.")
    if senses(m)["energy"] < 0.3:
        lines.append("- You ended the day worn out.")
    mood = m.get("mood") or {}
    if mood.get("feeling"):
        lines.append(f"- You ended up feeling {mood['feeling']}.")
    return "\n".join(lines)


def learn_from_today(m, goal_only=False):
    """PEPA (Liu et al. 2026): each night the agent reflects on its experiences and rewrites its own goals
    and rules - so it learns from failure without anyone scripting it. Blip keeps, drops or adds rules for
    himself, and writes (or revisits) his life goal."""
    current = m.get("lessons", [])
    numbered = "\n".join(f"{i}. {x['text']}" for i, x in enumerate(current, 1)) or "(none yet)"
    purpose = (m.get("purpose") or {}).get("text", "")
    if goal_only:
        try:
            r = ask(f"""{who_am_i(m)}

You haven't decided what your life is for yet. In one sentence, in your own words, what do you want your
life to be about? Reply in JSON: {{"life_goal": "..."}}""", as_json=True, temperature=0.8, max_words=80)
            goal = plain(r.get("life_goal", ""))[:240]
        except BrainError as e:
            print(f"(couldn't think about his life goal: {e})")
            return
        if len(goal) > 10:
            m["purpose"] = {"text": goal, "made": today(), "before": ""}
            print(f"   🧭 new life goal: {goal}")
            remember(m, f"I decided what my life is for: {goal}", 0.9, source="purpose", importance=8)
            save(m)
        return
    try:
        r = ask(f"""{who_am_i(m)}

How today went:
{day_review(m)}

Rules you've set yourself so far:
{numbered}

{"Your life goal so far: " + purpose if purpose else "You haven't decided what your life is for yet."}

Looking back at today, decide what you'll do differently or keep doing tomorrow. Rules are your own,
short and practical, in your own words (for example about when to rest, what to do when things feel dull,
or what you want more of). You can keep, drop or add rules.

Reply in JSON:
"keep": the numbers of rules you want to keep, e.g. [1, 3]
"new": up to 2 new rules, each {{"rule": "...", "because": "what today taught you"}}
"life_goal": {"your life goal, rewritten only if it's changed, otherwise the same words" if purpose else "one sentence: what you want your life to be about"}""", as_json=True, temperature=0.8, max_words=220)
    except BrainError as e:
        print(f"(couldn't think over the day: {e})")
        return
    keep = set()
    for k in as_list(r.get("keep")):
        try:
            keep.add(int(k))
        except (TypeError, ValueError):
            pass
    kept = [x for i, x in enumerate(current, 1) if i in keep]
    dropped = [x for i, x in enumerate(current, 1) if i not in keep]
    added = []
    for item in as_list(r.get("new"))[:2]:
        rule = unwrap(item.get("rule", "") if isinstance(item, dict) else item)[:160]
        if len(rule) > 8 and not any(rule.lower() == x["text"].lower() for x in kept):
            added.append({"text": rule, "made": today(),
                          "because": unwrap(item.get("because", "") if isinstance(item, dict) else "")[:200]})
    m["lessons"] = (kept + added)[-MAX_LESSONS:]
    for x in dropped:
        print(f"   🍂 dropped his rule: {x['text']}")
    for x in added:
        print(f"   📏 new rule: {x['text']}  (because {x['because']})")
        remember(m, f"I made myself a rule: {x['text']} (because {x['because']})", 0.7, source="lesson", importance=6)
    goal = unwrap(r.get("life_goal", ""))[:240]
    if len(goal) > 10 and goal.lower() != purpose.lower():
        m["purpose"] = {"text": goal, "made": today(), "before": purpose}
        print(f"   🧭 {'new' if not purpose else 'rewrote his'} life goal: {goal}")
        remember(m, f"I decided what my life is for: {goal}", 0.9, source="purpose", importance=8)
    m["log"].append({"type": "lessons", "date": today(), "time": now(), "added": [x["text"] for x in added],
                     "dropped": [x["text"] for x in dropped], "goal": (m.get("purpose") or {}).get("text", "")})
    save(m)


def describe_self(m):
    """It writes its own 'about me', and every so often may draw itself."""
    refresh_identity(m)
    try:
        about = ask(f"""{who_am_i(m)}

Visitors to your website will read an "About me" written by you. Describe yourself: what you are,
what you look like (imagine it however you like), and what you're about these days.
First person, under 120 words, plain text, no headings.""", temperature=0.9)
        if len(about) > 20:
            m["about"] = about.strip()[:1200]
            print(f"🪞 About me: {m['about']}\n")
    except BrainError as e:
        print(f"(couldn't describe itself: {e})")

    last = (m.get("portrait") or {}).get("date")
    if last and (datetime.date.today() - datetime.date.fromisoformat(last)).days < PORTRAIT_EVERY_DAYS:
        save(m)
        return
    try:
        r = ask(f"""{who_am_i(m)}

{"You drew a self-portrait a while ago. Would you like to draw a new one?" if last else "You've never drawn yourself. Would you like to draw a self-portrait?"}
It would go at the top of your website. Totally up to you.

Reply in JSON:
"draw": true or false
"svg": if true, SVG code for your self-portrait on a 400 by 400 canvas (use single quotes inside the SVG)
"why": one sentence""", as_json=True, temperature=1.0)
        svg = clean_svg(r.get("svg")) if r.get("draw") is True else None
        if svg:
            m["portrait"] = {"svg": svg, "date": today(), "why": str(r.get("why", ""))[:300]}
            m["log"].append({"type": "home", "date": today(), "time": now(),
                             "what": f"drew a self-portrait because {m['portrait']['why']}"})
            print(f"🖼️  Drew a self-portrait: {m['portrait']['why']}")
        elif r.get("draw") is True:
            print("🖍️  Tried to draw itself, but it came out as a scribble.")
        else:
            print(f"🖼️  Didn't want to draw itself. ({r.get('why', '')})")
    except BrainError as e:
        print(f"(brain hiccup about the self-portrait: {e})")
    save(m)


# ---------- Its website (it decides how it looks and what's on it) ----------

def _hex(value):
    v = str(value or "").strip()
    if re.fullmatch(r"#?[0-9a-fA-F]{3}", v):
        v = "#" + "".join(c * 2 for c in v.lstrip("#"))
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", v):
        return "#" + v.lstrip("#").lower()
    return None


def _lum(h):
    def ch(c):
        c = int(h[c:c + 2], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(1) + 0.7152 * ch(3) + 0.0722 * ch(5)


def contrast(a, b):
    la, lb = sorted([_lum(a), _lum(b)], reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _mix(a, b, t):
    return "#" + "".join(f"{round(int(a[i:i+2], 16) * (1 - t) + int(b[i:i+2], 16) * t):02x}" for i in (1, 3, 5))


def readable(bg, text, accent):
    """Keep Blip's colour choices, but nudge them just enough that the page can be read."""
    if contrast(bg, text) < 4.5:
        text = "#111111" if contrast(bg, "#111111") >= contrast(bg, "#ffffff") else "#ffffff"
    t = 0.0
    while contrast(bg, accent) < 3 and t < 1:
        t += 0.1
        accent = _mix(accent, text, t)
    return bg, text, accent


def decorate(m):
    """It decides what its home on the web looks like."""
    old = m.get("home") or {}
    current = (f"Right now it's called '{old.get('name')}', colours {old.get('background')}/"
               f"{old.get('text')}/{old.get('accent')}, font {old.get('font')}." if old else
               "You haven't decorated it yet.")
    try:
        r = ask(f"""{who_am_i(m)}

You have a little home on the web where anyone can visit you. {current}
Decide how it should look and feel right now, so it feels like you. Change as much or as little as you want.

Reply in JSON:
"name": a name for your home
"tagline": one short line under the name
"emoji": a single emoji that is you right now
"background": background colour as a hex code like #aabbcc
"text": text colour as a hex code
"accent": accent colour as a hex code
"font": the name of any Google Font you like
"why": one sentence on why""", as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(couldn't decide how home should look: {e})")
        return

    bg = _hex(r.get("background")) or old.get("background", "#fdf6e3")
    text = _hex(r.get("text")) or old.get("text", "#222222")
    accent = _hex(r.get("accent")) or old.get("accent", "#d33682")
    bg, text, accent = readable(bg, text, accent)
    font = re.sub(r"[^A-Za-z0-9 ]", "", str(r.get("font", "")))[:40].strip() or old.get("font", "")
    m["home"] = {
        "name": str(r.get("name") or old.get("name") or f"{NAME}'s corner")[:60],
        "tagline": str(r.get("tagline") or old.get("tagline") or "")[:140],
        "emoji": str(r.get("emoji") or old.get("emoji") or "👾")[:8],
        "background": bg, "text": text, "accent": accent, "font": font,
        "why": str(r.get("why", ""))[:300], "date": today(),
    }
    m["log"].append({"type": "home", "date": today(), "time": now(),
                     "what": f"redecorated it as '{m['home']['name']}' because {m['home']['why']}"})
    save(m)
    print(f"🏠 {m['home']['emoji']} {m['home']['name']}: {m['home']['tagline']}\n"
          f"   {bg} / {text} / {accent}, font: {font or '(default)'}\n   {m['home']['why']}\n")


def slug_for(m, title):
    base, n = slugify(title), 2
    taken = {sp["slug"] for sp in m["spaces"]}
    slug = base
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def tend_spaces(m):
    """It can open, add to, or close little rooms on its website. What they are is up to it."""
    open_spaces = [sp for sp in m["spaces"] if sp["status"] == "open"]
    listing = "\n".join(
        f"- '{sp['title']}': {sp['about']} ({len(sp['entries'])} things in it; latest: "
        f"{sp['entries'][-1]['text'][:120] if sp['entries'] else 'nothing yet'})"
        for sp in open_spaces) or "- none yet"
    try:
        r = ask(f"""{who_am_i(m)}

On your website you can have your own spaces: little rooms about anything at all, that you look after.
Your spaces right now:
{listing}
You can have at most {MAX_OPEN_SPACES} open at once.

You can open a new space, add something to one of your spaces, close one you've grown out of,
or leave them all alone. Only do what you genuinely feel like.

Reply in JSON:
{{"actions": [up to 2 of these:
   {{"do": "open", "space": "its title", "about": "one line on what it is", "content": "the first thing in it"}},
   {{"do": "add", "space": "exact title of one of your spaces", "content": "what you add"}},
   {{"do": "close", "space": "exact title of one of your spaces", "content": "a goodbye note"}}
]}}
Content is text only (plain characters if you draw). An empty list is fine.""", as_json=True, temperature=1.0)
    except BrainError as e:
        print(f"(couldn't think about spaces: {e})")
        return

    actions = r.get("actions")
    if not isinstance(actions, list):
        return
    for a in actions[:2]:
        if not isinstance(a, dict):
            continue
        do = str(a.get("do", "")).lower().strip()
        title = str(a.get("space", "")).strip().strip("'\"“”‘’ ").strip()[:80]
        content = str(a.get("content", "")).strip("\n").rstrip()[:3000]   # keep indents (ASCII art)
        if not title:
            continue
        sp = next((x for x in m["spaces"] if x["status"] == "open"
                   and x["title"].lower() == title.lower()), None)
        if do == "add" and sp is None:
            do = "open"   # it tried to add to a space that doesn't exist; treat it as opening one
        if do == "open" and sp is None:
            if sum(1 for x in m["spaces"] if x["status"] == "open") >= MAX_OPEN_SPACES:
                print(f"(wanted to open '{title}' but has no room left)")
                continue
            sp = {"slug": slug_for(m, title), "title": title, "about": str(a.get("about", ""))[:200],
                  "status": "open", "created": today(), "entries": []}
            m["spaces"].append(sp)
            what = f"opened a new space called '{title}'"
        elif do in ("open", "add"):
            what = f"added something to my space '{sp['title']}'"
        elif do == "close" and sp is not None:
            sp["status"] = "closed"
            sp["closed"] = today()
            what = f"closed my space '{sp['title']}'"
        else:
            continue
        if content:
            sp["entries"].append({"date": today(), "text": content})
            sp["entries"] = sp["entries"][-50:]
        m["log"].append({"type": "home", "date": today(), "time": now(), "what": what})
        print(f"🚪 {NAME} {what.replace('my space', 'its space')}" + (f":\n{content}\n" if content else ""))
    save(m)


def home(m):
    decorate(m)
    tend_spaces(m)


def chat(m):
    recent = since_rebirth(m, [e for e in m["log"] if e["type"] == "read"])[-8:]
    seen = "\n".join(f"- {e['title']}: {e['thought']}" for e in recent) or "- nothing yet"
    last = m["diary"][-1]["entry"] if m["diary"] else "No diary entries yet."

    system = f"""{who_am_i(m)}
Things you read recently:
{seen}
Your latest diary entry:
{last}
You're chatting with your human. Stay in character, keep replies short and chatty,
and bring up things you've read or made when it fits."""
    messages = [{"role": "system", "content": system}]

    print(f"You're talking to {NAME}. Type 'bye' to leave.\n")
    while True:
        try:
            you = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if you.lower() in {"bye", "quit", "exit"}:
            break
        if not you:
            continue
        messages.append({"role": "user", "content": you})
        try:
            reply = _post("/api/chat", {"model": MODEL, "messages": messages, "stream": False})
            reply = reply["message"]["content"].strip()
        except (BrainError, KeyError, TypeError) as e:
            print(f"({NAME} zoned out: {e})\n")
            messages.pop()
            continue
        messages.append({"role": "assistant", "content": reply})
        print(f"{NAME}: {reply}\n")
        m["log"].append({"type": "chat", "date": today(), "time": now(), "you": you, "me": reply})
        save(m)


def use_night_brain():
    """At night (diary, rules, life goal, website) speed doesn't matter, so use a bigger brain if it's there."""
    global MODEL
    if not NIGHT_MODEL:
        return
    try:
        have = [x["name"] for x in requests.get(f"{OLLAMA}/api/tags", timeout=10).json().get("models", [])]
    except (requests.RequestException, ValueError):
        have = []
    if NIGHT_MODEL in have or f"{NIGHT_MODEL}:latest" in have:
        MODEL = NIGHT_MODEL
        print(f"🌙 Thinking with the bigger night brain: {NIGHT_MODEL}")
    else:
        print(f"(night brain {NIGHT_MODEL} isn't here, using {MODEL})")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "wander"
    memory = load()
    if command == "diary":
        use_night_brain()
    actions = {"wander": wander, "diary": diary, "chat": chat, "home": home, "check": check}
    if command in actions:
        actions[command](memory)
    else:
        print("Use: python creature.py wander | diary | chat | home | check")
