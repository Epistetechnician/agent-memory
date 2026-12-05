"""Claude Code harness replication: same frozen-task chain as Devin benchmark.
Arms: none / scan (grep raw jsonl = harness-native) / mirror (sqlite FTS over extracted text).
All model steps via `claude -p --model sonnet --effort low`, batches of 20."""
import json, re, sqlite3, subprocess, sys
from pathlib import Path

DB = Path.home() / ".local/share/agent-memory/cc-mirror.db"
CC = Path.home() / ".claude/projects"
CLAUDE = ["/opt/homebrew/bin/claude", "-p", "--model", "sonnet", "--effort", "low"]
B = 20

def tasks():
    return [json.loads(l) for l in open("gold-cc.jsonl")]

def claude(prompt, timeout=1500):
    r = subprocess.run(CLAUDE, input=prompt, capture_output=True, text=True, timeout=timeout)
    return r.stdout

# ---------- query generation ----------
def qgen_prep():
    Path("ccq").mkdir(exist_ok=True)
    ts = tasks()
    for bi in range(0, 100, B):
        chunk = ts[bi:bi+B]
        lines = "\n".join(f"Q{i+1}: {t['question']}" for i, t in enumerate(chunk))
        p = ("Rewrite each question into search keywords for searching past session transcripts. "
             "Output ONLY lines like `Q<n>: keyword1 keyword2 keyword3` — distinctive identifiers, file names, project terms. No explanation.\n\n" + lines)
        Path(f"ccq/qgen-{bi//B}.txt").write_text(p)
    print("qgen prompts written: ccq/qgen-0..4.txt")

def qgen_parse():
    out = {}
    for i in range(5):
        f = Path(f"ccq/qout-{i}.txt")
        if not f.exists(): print(f"MISSING qout-{i}"); continue
        for ln in f.read_text().splitlines():
            m = re.match(r"Q(\d+):\s*(.+)", ln.strip())
            if m:
                out[(i, int(m.group(1))-1)] = m.group(2).strip()
    ts = tasks()
    with open("cc-queries.jsonl", "w") as f:
        for bi in range(5):
            for j in range(B):
                idx = bi*B+j
                t = ts[idx]
                t2 = dict(t); t2["query"] = out.get((bi, j), "")
                f.write(json.dumps(t2) + "\n")
    empty = sum(1 for v in out.values() if not v.strip())
    print(f"parsed {len(out)}/100 queries, {empty} empty")

# ---------- retrieval ----------
def scan_retrieve(t, query, max_chars=3000):
    """Harness-native: read raw jsonl files in workspace dir, rank lines by term hits."""
    wsdir = CC / t["ws_dir"]
    if not wsdir.exists(): return ""
    terms = [w.lower() for w in re.findall(r"[A-Za-z0-9_.]{4,}", query)][:8]
    if not terms: return ""
    scored = []
    scan_errs = []
    try:
        for fp in sorted(wsdir.glob("*.jsonl"), key=lambda p: -p.stat().st_mtime)[:40]:
            if fp.stat().st_size > 30_000_000: continue
            for ln in fp.open(errors="ignore"):
                if len(ln) > 100_000: continue
                low = ln.lower()
                sc = sum(low.count(tm) for tm in terms)
                if sc: scored.append((sc, ln))
    except Exception as e:
        scan_errs.append(str(e)[:80])
    scored.sort(key=lambda x: -x[0])
    out, total = [], 0
    for sc, ln in scored[:10]:
        try:
            d = json.loads(ln)
            c = d.get("message", {}).get("content", "")
            if isinstance(c, list):
                c = " ".join(x.get("text","") for x in c if isinstance(x, dict) and x.get("type")=="text")
            if not isinstance(c, str): continue
            snip = c[:600]
        except Exception as e:
            scan_errs.append(str(e)[:80]); continue
        if total + len(snip) > max_chars: break
        out.append(snip); total += len(snip)
    return "\n---\n".join(out)

def mirror_retrieve(t, query, max_chars=3000):
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    words = [w for w in re.findall(r"[A-Za-z0-9_.]{4,}", query)][:8]
    if not words: return ""
    qstr = " OR ".join(f'"{w}"' for w in words)
    try:
        hits = db.execute(
            "SELECT n.text FROM fts f JOIN nodes n ON n.row_id=f.rowid WHERE fts MATCH ? AND n.ws=? LIMIT 8",
            (qstr, t["ws_dir"])).fetchall()
    except Exception:
        try:
            hits = db.execute("SELECT n.text FROM fts f JOIN nodes n ON n.row_id=f.rowid WHERE fts MATCH ? LIMIT 8", (qstr,)).fetchall()
        except Exception: hits = []
    db.close()
    out, total = [], 0
    for (txt,) in hits:
        snip = txt[:600]
        if total + len(snip) > max_chars: break
        out.append(snip); total += len(snip)
    return "\n---\n".join(out)

ANS_INSTR = ("You are answering questions about past coding sessions. For each question, answer specifically and concisely "
             "(2-4 sentences) using ONLY the evidence provided. If the evidence does not contain the answer, reply exactly: "
             "\"I don't have enough information from past sessions.\" Output ONLY lines like `A<n>: <answer>`.\n\n")

def assemble():
    ts = [json.loads(l) for l in open("cc-queries.jsonl")]
    Path("cca").mkdir(exist_ok=True)
    stats = {"scan_zero": 0, "mirror_zero": 0}
    for arm in ("none", "scan", "mirror"):
        for bi in range(5):
            chunk = ts[bi*B:(bi+1)*B]
            parts = []
            for i, t in enumerate(chunk):
                qnum = f"Q{i+1}"
                if arm == "none":
                    ev = "(no evidence provided)"
                elif arm == "scan":
                    ev = scan_retrieve(t, t["query"]) or "(no matching session content found)"
                    if ev.startswith("(no matching"): stats["scan_zero"] += 1
                else:
                    ev = mirror_retrieve(t, t["query"]) or "(no matching session content found)"
                    if ev.startswith("(no matching"): stats["mirror_zero"] += 1
                parts.append(f"{qnum}: {t['question']}\nEVIDENCE:\n{ev}\n")
            Path(f"cca/ans-{arm}-{bi}.txt").write_text(ANS_INSTR + "\n".join(parts))
    print("answer prompts written", stats)

def ans_parse():
    rows = []
    for arm in ("none", "scan", "mirror"):
        for bi in range(5):
            f = Path(f"cca/aout-{arm}-{bi}.txt")
            if not f.exists(): print(f"MISSING aout-{arm}-{bi}"); continue
            got = {}
            cur, buf = None, []
            for ln in f.read_text().splitlines():
                m = re.match(r"A(\d+):\s*(.*)", ln)
                if m:
                    if cur is not None: got[cur] = " ".join(buf).strip()
                    cur = int(m.group(1)); buf = [m.group(2)]
                elif cur is not None:
                    buf.append(ln.strip())
            if cur is not None: got[cur] = " ".join(buf).strip()
            ts = tasks()
            for j in range(B):
                rows.append({"arm": arm, "task_id": ts[bi*B+j]["task_id"], "idx": bi*B+j,
                             "answer": got.get(j+1, "")})
    with open("cc-answers.jsonl", "w") as f:
        for r in rows: f.write(json.dumps(r) + "\n")
    print(f"parsed {len(rows)} answers")

def judge_prep():
    ts = tasks()
    answers = {}
    for l in open("cc-answers.jsonl"):
        r = json.loads(l); answers[(r["arm"], r["idx"])] = r["answer"]
    Path("ccj").mkdir(exist_ok=True)
    for arm in ("none", "scan", "mirror"):
        for bi in range(5):
            parts = []
            for j in range(B):
                idx = bi*B+j; t = ts[idx]
                parts.append(f"J{j+1}\nQUESTION: {t['question']}\nGOLD EVIDENCE: {t['gold_sentence']}\n"
                             f"CANDIDATE ANSWER: {answers.get((arm, idx), '(missing)')}\n")
            p = ("You are grading answers about past coding sessions. For each item, output `J<n>: 1` if the candidate answer "
                 "is substantively correct and consistent with the gold evidence (specific facts/decisions match; paraphrase is fine), "
                 "or `J<n>: 0` if it is wrong, vague, generic, or an abstention. Abstentions ALWAYS score 0. Output ONLY the J lines.\n\n"
                 + "\n".join(parts))
            Path(f"ccj/judge-{arm}-{bi}.txt").write_text(p)
    print("judge prompts written")

def score():
    res = {}
    for arm in ("none", "scan", "mirror"):
        correct = total = 0
        for bi in range(5):
            f = Path(f"ccj/jout-{arm}-{bi}.txt")
            if not f.exists(): print(f"MISSING jout-{arm}-{bi}"); continue
            for ln in f.read_text().splitlines():
                m = re.match(r"J(\d+):\s*([01])", ln.strip())
                if m:
                    total += 1
                    correct += int(m.group(2))
        res[arm] = {"correct": correct, "total": total, "acc": round(correct/total, 3) if total else 0}
    json.dump(res, open("results-cc.json", "w"), indent=2)
    print(json.dumps(res, indent=2))

if __name__ == "__main__":
    cmd = sys.argv[1]
    {"qgen-prep": qgen_prep, "qgen-parse": qgen_parse, "assemble": assemble,
     "ans-parse": ans_parse, "judge-prep": judge_prep, "score": score}[cmd]()
