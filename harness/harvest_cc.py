"""Harvest continuation tasks from Claude Code JSONL sessions; self-validate against cc mirror FTS."""
import json, re, sqlite3
from pathlib import Path
from collections import Counter

CC = Path.home() / ".claude/projects"
DB = Path.home() / ".local/share/agent-memory/cc-mirror.db"
IDENT = re.compile(r"\b[a-z][a-zA-Z0-9]*(?:_[a-zA-Z0-9]+){1,5}\b|\b[A-Z][a-zA-Z0-9]*(?:[A-Z][a-zA-Z0-9]+)+\b|\b[a-z_]+\.(?:py|rs|ts|js|go)\b")

def rows_iter():
    for f in CC.glob("**/*.jsonl"):
        ws = f.parent.name
        try:
            if f.stat().st_size > 30_000_000: continue
            for i, ln in enumerate(f.open(errors="ignore")):
                if len(ln) > 100_000: continue
                try: d = json.loads(ln)
                except Exception: continue
                if d.get("type") not in ("user", "assistant"): continue
                m = d.get("message", {})
                c = m.get("content")
                if isinstance(c, list):
                    c = " ".join(x.get("text","") for x in c if isinstance(x, dict) and x.get("type")=="text")
                if not isinstance(c, str) or len(c) < 200: continue
                yield {"file": str(f), "line": i, "ws": ws, "type": d["type"], "text": c}
        except Exception: continue

def build_mirror(rows):
    DB.parent.mkdir(parents=True, exist_ok=True)
    if DB.exists(): DB.unlink()
    db = sqlite3.connect(DB)
    db.execute("CREATE TABLE nodes (row_id INTEGER PRIMARY KEY, file TEXT, line INT, ws TEXT, type TEXT, text TEXT)")
    db.execute("CREATE VIRTUAL TABLE fts USING fts5(content, content='')")
    for i, r in enumerate(rows):
        db.execute("INSERT INTO nodes VALUES (?,?,?,?,?,?)", (i, r["file"], r["line"], r["ws"], r["type"], r["text"][:20000]))
        db.execute("INSERT INTO fts (rowid, content) VALUES (?,?)", (i, r["text"][:20000]))
    db.commit()
    return db

def main():
    print("streaming scan+index...", flush=True)
    DB.parent.mkdir(parents=True, exist_ok=True)
    if DB.exists(): DB.unlink()
    db = sqlite3.connect(DB)
    db.execute("CREATE TABLE nodes (row_id INTEGER PRIMARY KEY, file TEXT, line INT, ws TEXT, type TEXT, text TEXT)")
    db.execute("CREATE VIRTUAL TABLE fts USING fts5(content, content='')")
    rows_meta = []
    n = 0
    for r in rows_iter():
        db.execute("INSERT INTO nodes VALUES (?,?,?,?,?,?)", (n, r["file"], r["line"], r["ws"], r["type"], r["text"][:12000]))
        db.execute("INSERT INTO fts (rowid, content) VALUES (?,?)", (n, r["text"][:12000]))
        rows_meta.append((n, r["ws"], r["type"], r["text"][:5000]))
        n += 1
        if n % 20000 == 0:
            db.commit(); print(f"{n} indexed", flush=True)
    db.commit()
    print(f"{n} messages indexed", flush=True)
    # global token frequency for rarity
    freq = Counter()
    for rid, ws, typ, text in rows_meta[::15]:
        for t in set(IDENT.findall(text)): freq[t] += 1
    out, dropped = [], []
    seen = set()
    for rid, ws, typ, text in rows_meta:
        if typ != "assistant": continue
        toks = [t for t in IDENT.findall(text) if 0 < freq[t] <= 8 and len(t) > 7]
        if len(toks) < 2: continue
        key = " ".join(sorted(toks)[:3])
        if key in seen: continue
        seen.add(key)
        gold = sorted(toks)[:4]
        topic = " ".join(sorted(toks)[:2])
        q = f"In past work on the {ws.strip('-').split('-')[-1] or 'this'} project, what was done or decided about {topic}?"
        # self-validate: gold tokens must retrieve this row in top-8
        qstr = " OR ".join(f'"{t}"' for t in gold[:3])
        try:
            hits = [x[0] for x in db.execute("SELECT rowid FROM fts WHERE fts MATCH ? LIMIT 8", (qstr,))]
        except Exception: hits = []
        ok = rid in hits
        task = {"task_id": f"cc-{rid}", "question": q, "workspace": ws,
                "gold_evidence": f"cc:row:{rid}", "gold_sentence": text[:300],
                "gold_terms": gold, "topic_terms": sorted(toks)[:2], "row_id": rid, "ws_dir": ws}
        (out if ok else dropped).append(task)
        if len(out) >= 130: break
    with open("gold-cc.jsonl", "w") as f:
        for t in out[:100]: f.write(json.dumps(t) + "\n")
    with open("gold-cc-dropped.jsonl", "w") as f:
        for t in dropped[:60]: f.write(json.dumps(t) + "\n")
    print(f"validated {min(len(out),100)} kept, {len(dropped)} dropped")
    db.close()

if __name__ == "__main__":
    main()
