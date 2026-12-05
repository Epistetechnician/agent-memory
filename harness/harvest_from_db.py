"""Harvest continuation tasks directly from partial cc-mirror.db nodes (pivot: corpus scan kept choking)."""
import json, re, sqlite3
from collections import Counter
from pathlib import Path

DB = Path.home() / ".local/share/agent-memory/cc-mirror.db"
CAND = re.compile(r"\b[A-Za-z][A-Za-z0-9_.]{7,90}\b")

def IDENT_findall(text):
    out = []
    for t in CAND.findall(text):
        if "_" in t or re.search(r"[a-z][A-Z]", t) or re.search(r"\.(py|rs|ts|js|go)$", t):
            out.append(t)
    return out


db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
rows = db.execute("SELECT row_id, ws, type, substr(text,1,5000) FROM nodes").fetchall()
print(f"{len(rows)} rows loaded", flush=True)

freq = Counter()
for rid, ws, typ, text in rows[::10]:
    for t in set(IDENT_findall(text or "")): freq[t] += 1

out, dropped, seen = [], [], set()
for rid, ws, typ, text in rows:
    if typ != "assistant": continue
    toks = [t for t in IDENT_findall(text or "") if 0 < freq[t] <= 8 and len(t) > 7]
    if len(toks) < 2: continue
    key = " ".join(sorted(toks)[:3])
    if key in seen: continue
    seen.add(key)
    gold = sorted(set(toks))[:4]
    topic = " ".join(sorted(set(toks))[:2])
    proj = ws.strip("-").split("-")[-1] or "this"
    q = f"In past work on the {proj} project, what was done or decided about {topic}?"
    qstr = " OR ".join(f'"{t}"' for t in gold[:3])
    try:
        hits = [x[0] for x in db.execute("SELECT rowid FROM fts WHERE fts MATCH ? LIMIT 8", (qstr,))]
    except Exception: hits = []
    ok = rid in hits
    task = {"task_id": f"cc-{rid}", "question": q, "workspace": ws,
            "gold_evidence": f"cc:row:{rid}", "gold_sentence": (text or "")[:300],
            "gold_terms": gold, "topic_terms": sorted(set(toks))[:2], "row_id": rid, "ws_dir": ws}
    (out if ok else dropped).append(task)
    if len(out) >= 130: break

with open("gold-cc.jsonl", "w") as f:
    for t in out[:100]: f.write(json.dumps(t) + "\n")
with open("gold-cc-dropped.jsonl", "w") as f:
    for t in dropped[:60]: f.write(json.dumps(t) + "\n")
print(f"validated {min(len(out),100)} kept, {len(dropped)} dropped")
