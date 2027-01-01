"""Private offline snapshot. Only versioned catalog entries can become rules."""
import csv
import json
import re
import sqlite3
from pathlib import Path
from contextlib import closing

DATA = Path(__file__).with_name("data")
DB = Path.home()/".local/share/soulstone-sentinel/sentinel.sqlite3"
FIELDS = "id name alias kind target tags weight effect source".split()
STATES = {"proposal","choice","outcome","observation","review","tooltip"}


def require(ok):
    if not ok:
        raise ValueError("Ungültiger Sentinel-Datensatz")


def validate(run, cards):
    require((run["game"],run["patch"],run["class"],run["version"],run["goal"]) ==
            ("Soulstone Survivors","1.5d2","Sentinel",1,"survival_dps"))
    require(run["source"] and type(run["version"]) is int)
    ids, names = {}, set()
    for c in cards:
        require(set(c)==set(FIELDS) and all(isinstance(v,str) and v.strip()==v and
                v and v.isprintable() and len(v)<=120 for v in c.values()))
        require(re.fullmatch("[a-z][a-z0-9_]*",c["id"]) and c["id"] not in ids)
        aliases = {c[k].casefold() for k in ("name","alias")}
        require(names.isdisjoint(aliases))
        names.update(aliases)
        require(c["kind"] in {"active","passive"} and c["target"] in
                {"bar","skills","either","global","direction"})
        require((c["kind"]=="active")== (c["target"]=="bar"))
        require(c["weight"].isdecimal() and 0<=int(c["weight"])<=105)
        require(c["tags"] in {"active","passive","projectile","crit","mobility","bomb","shadow bomb lasting frontal physical"})
        ids[c["id"]]=c["kind"]
    require(len(set(run["bar"]))==len(run["bar"])==6 and run["desired"])
    require(all(ids[x]=="active" for x in run["bar"]+run["desired"]))
    require(len(set(map(tuple,run["facts"])))==len(run["facts"]))
    for when,state,skill,target,value,source in run["facts"]:
        require(state in STATES and skill in ids and (target in ("","projectile","bomb") or target in ids))
        require(all(isinstance(s,str) and s.isprintable() and s for s in (when,value,source)))
    return run,cards


def source():
    with (DATA/"catalog.csv").open(encoding="utf8") as f:
        return validate(json.loads((DATA/"run.json").read_text()),list(csv.DictReader(f)))


def migrate(db):
    version=db.execute("PRAGMA user_version").fetchone()[0]
    require(version in (0,1))
    db.execute("PRAGMA foreign_keys=ON")
    if version==0:
        db.executescript("""
        BEGIN IMMEDIATE;
        CREATE TABLE profile(game TEXT, patch TEXT, class TEXT, version INTEGER,
            goal TEXT, bar TEXT, desired TEXT, source TEXT);
        CREATE TABLE cards(id TEXT PRIMARY KEY, name TEXT UNIQUE, alias TEXT, kind TEXT,
            target TEXT, tags TEXT, weight TEXT, effect TEXT, source TEXT);
        CREATE TABLE facts(moment TEXT, state TEXT, skill TEXT REFERENCES cards(id),
            target TEXT, value TEXT, source TEXT, UNIQUE(moment,state,skill,target,value,source));
        CREATE TABLE review(id INTEGER PRIMARY KEY, observed_at INTEGER, category TEXT,
            CHECK(category IN ('unknown','ambiguous')));
        PRAGMA user_version=1;
        COMMIT;""")


def install(db, snapshot):
    run,cards=validate(*snapshot)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT count(*) FROM profile").fetchone()[0] and read(db)==snapshot:
            return
        # Replace only the derived seed, preserving private review entries.
        for table in ("facts","cards","profile"):
            db.execute("DELETE FROM "+table)
        db.execute("INSERT INTO profile VALUES (?,?,?,?,?,?,?,?)",
                   (*[run[k] for k in ("game","patch","class","version","goal")],
                    json.dumps(run["bar"]),json.dumps(run["desired"]),run["source"]))
        db.executemany("INSERT INTO cards VALUES (:id,:name,:alias,:kind,:target,:tags,:weight,:effect,:source)",cards)
        db.executemany("INSERT INTO facts VALUES (?,?,?,?,?,?)",run["facts"])
        require(snapshot==read(db))


def read(db):
    require(db.execute("PRAGMA user_version").fetchone()==(1,))
    profiles=db.execute("SELECT * FROM profile").fetchall()
    require(len(profiles)==1)
    run=dict(zip("game patch class version goal bar desired source".split(),profiles[0]))
    for key in ("bar","desired"):
        run[key]=json.loads(run[key])
    run["facts"]=[list(row) for row in db.execute("SELECT * FROM facts ORDER BY rowid")]
    return validate(run,[dict(zip(FIELDS,r)) for r in db.execute("SELECT * FROM cards ORDER BY rowid")])


def load(path=DB):
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=0.1)) as db:
        require(db.execute("PRAGMA quick_check").fetchall()==[("ok",)])
        snapshot=read(db)
        require(snapshot==source())
        return snapshot


def initialize():
    DB.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(not DB.parent.is_symlink() and not DB.is_symlink())
    DB.parent.chmod(0o700)
    DB.touch(mode=0o600,exist_ok=True)
    DB.chmod(0o600)
    with closing(sqlite3.connect(DB)) as db:
        migrate(db)


def save_reviews(entries):
    # No OCR strings or pictures. Only on shutdown, never on a frame.
    try:
        with closing(sqlite3.connect(DB.as_uri()+"?mode=rw",uri=True,timeout=.1)) as db, db:
            db.executemany("INSERT INTO review(observed_at,category) VALUES (?,?)",entries)
    except sqlite3.Error:
        print("Prüfhinweise nicht gespeichert")


# Only these stat lines can be re-read as a single number or a single pair.
# Nature's Guardian also has unrelated spawn delay and duration modifiers.
STAT_LABELS = {
    "Behemoth": ("max health",),
    "Relentless": ("cast frequency",),
    "Indomitable": ("block power",),
    "Multi Cast": ("multi cast chance", "multicast chance"),
    "Lethality": ("critical chance", "critical strike chance", "critical hit chance"),
    "Nature's Guardian": ("time to tame", "taming time"),
}
