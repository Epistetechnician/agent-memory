#!/usr/bin/env python3
"""Evidence-first search over local coding-agent history.

Stdlib-only, read-only SQLite access. The original harness database is never modified.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

DEFAULT_DB = Path.home() / ".local/share/devin/cli/sessions.db"
MIRROR_DB = Path.home() / ".local/share/agent-memory/mirror.db"
MAX_TEXT = 20000


def default_db() -> Path:
    """Prefer the mirror (complete, contentful FTS) when it exists."""
    return MIRROR_DB if MIRROR_DB.exists() else DEFAULT_DB

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(sk|pk)-(proj|ant|live|test)?-?[A-Za-z0-9_-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\b\s*[:=]\s*['\"]?[^\s'\",}]{8,}"), r"\1=[REDACTED]"),
]



USAGE_DB = Path.home() / ".local/share/agent-memory/usage.db"

def log_usage(cmd: str, args: argparse.Namespace, n_hits: int, ms: float) -> None:
    """Append one row per CLI invocation; survives mirror rebuilds (separate db)."""
    try:
        USAGE_DB.parent.mkdir(parents=True, exist_ok=True)
        u = sqlite3.connect(USAGE_DB)
        u.execute("CREATE TABLE IF NOT EXISTS usage_log (ts REAL, cmd TEXT, cwd TEXT, workspace TEXT, query TEXT, n_hits INT, ms REAL)")
        q = getattr(args, "query", None) or getattr(args, "task", None) or getattr(args, "evidence", None) or getattr(args, "contains", "") or ""
        u.execute("INSERT INTO usage_log VALUES (?,?,?,?,?,?,?)",
                  (time.time(), cmd, os.getcwd(), getattr(args, "workspace", "") or "", str(q)[:300], n_hits, ms))
        u.commit(); u.close()
    except Exception as _log_err:
        os.environ.setdefault("_AGENT_MEMORY_LOG_ERR", str(_log_err)[:120])  # logging must never break retrieval

def usage_report(days: int = 30) -> dict:
    if not USAGE_DB.exists():
        return {"ok": True, "days": days, "invocations": 0, "note": "no usage recorded yet"}
    u = sqlite3.connect(USAGE_DB)
    since = time.time() - days * 86400
    rows = u.execute("SELECT cmd, COUNT(*), SUM(n_hits>0), AVG(n_hits) FROM usage_log WHERE ts>? GROUP BY cmd", (since,)).fetchall()
    total = u.execute("SELECT COUNT(*) FROM usage_log WHERE ts>?", (since,)).fetchone()[0]
    zhit = u.execute("SELECT COUNT(*) FROM usage_log WHERE ts>? AND cmd IN ('search','pack','query') AND n_hits=0", (since,)).fetchone()[0]
    top_ws = u.execute("SELECT workspace, COUNT(*) c FROM usage_log WHERE ts>? AND workspace!='' GROUP BY workspace ORDER BY c DESC LIMIT 5", (since,)).fetchall()
    recent = u.execute("SELECT ts, cmd, substr(query,1,80), n_hits FROM usage_log ORDER BY ts DESC LIMIT 10").fetchall()
    u.close()
    return {"ok": True, "days": days, "invocations": total,
            "by_cmd": {r[0]: {"calls": r[1], "with_hits": r[2], "avg_hits": round(r[3] or 0, 1)} for r in rows},
            "zero_hit_searches": zhit,
            "top_workspaces": [{"workspace": w, "calls": c} for w, c in top_ws],
            "recent": [{"ts": t, "cmd": c, "query": q, "hits": n} for t, c, q, n in recent]}

def redact(text: str) -> tuple[str, bool]:
    out = text
    changed = False
    for pattern, replacement in SECRET_PATTERNS:
        new = pattern.sub(replacement, out)
        changed |= new != out
        out = new
    return out, changed


def iso(ts: int | float | None) -> str | None:
    if ts is None:
        return None
    # Devin CLI stores Unix seconds. Accept millisecond timestamps defensively.
    if ts > 10_000_000_000:
        ts = ts / 1000
    return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")


def connect(db: Path) -> sqlite3.Connection:
    if not db.exists():
        raise SystemExit(f"database not found: {db}")
    uri = f"file:{db}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only=ON")
    return con


def extract_text(payload: str) -> tuple[str, dict[str, Any]]:
    try:
        msg = json.loads(payload)
    except Exception:
        return payload, {"role": "unknown", "raw": True}
    parts: list[str] = []
    content = msg.get("content")
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                val = item.get("text") or item.get("content")
                if isinstance(val, str):
                    parts.append(val)
    for call in msg.get("tool_calls") or []:
        if isinstance(call, dict):
            name = call.get("name") or call.get("tool_name") or call.get("type") or "tool"
            args = call.get("input") or call.get("arguments") or call.get("args")
            parts.append(f"[tool_call {name}] {json.dumps(args, ensure_ascii=False)[:2000]}")
    text = "\n".join(p for p in parts if p)
    return text, {"role": msg.get("role") or "unknown", "message_id": msg.get("message_id")}


def fts_query(query: str, mode: str) -> str:
    if mode == "raw":
        return query
    if mode == "phrase":
        return '"' + query.replace('"', '""') + '"'
    tokens = re.findall(r"[A-Za-z0-9_]{2,}", query.lower())
    if not tokens:
        return '""'
    joiner = " OR " if mode == "any" else " AND "
    return joiner.join('"' + t.replace('"', '""') + '"' for t in tokens[:12])


def workspace_match(row_workspace: str | None, workspace_dirs: str | None, wanted: str | None) -> bool:
    if not wanted:
        return True
    wanted = os.path.abspath(os.path.expanduser(wanted)).rstrip("/")
    candidates = []
    if row_workspace:
        candidates.append(row_workspace)
    if workspace_dirs:
        try:
            val = json.loads(workspace_dirs)
            if isinstance(val, list):
                candidates.extend(str(x) for x in val)
        except Exception:
            candidates.append(workspace_dirs)
    for candidate in candidates:
        c = os.path.abspath(os.path.expanduser(str(candidate))).rstrip("/")
        if wanted == c or wanted.startswith(c + "/") or c.startswith(wanted + "/"):
            return True
    return False


def evidence_id(session: str, row_id: int) -> str:
    return f"devin:{session}:row:{row_id}"


def parse_evidence_id(eid: str) -> tuple[str, int]:
    m = re.fullmatch(r"devin:([^:]+):row:(\d+)", eid)
    if not m:
        raise SystemExit("expected evidence id devin:<session>:row:<row_id> or a numeric row id")
    return m.group(1), int(m.group(2))


def make_snippet(text: str, query: str, width: int = 420) -> str:
    compact = re.sub(r"\s+", " ", text)
    terms = [t.lower() for t in re.findall(r"[A-Za-z0-9_]{3,}", query)]
    pos = -1
    for term in terms:
        pos = compact.lower().find(term)
        if pos >= 0:
            break
    if pos < 0:
        return compact[:width]
    start = max(0, pos - width // 3)
    end = min(len(compact), start + width)
    prefix = "…" if start else ""
    suffix = "…" if end < len(compact) else ""
    return prefix + compact[start:end] + suffix


def session_rows(con: sqlite3.Connection, args: argparse.Namespace) -> list[dict[str, Any]]:
    rows = con.execute(
        "SELECT id, working_directory, backend_type, model, agent_mode, created_at, last_activity_at, title, workspace_dirs, hidden FROM sessions ORDER BY last_activity_at DESC LIMIT ?",
        (max(args.limit * 4, 100),),
    ).fetchall()
    cutoff = time.time() - args.days * 86400 if getattr(args, "days", None) else None
    out = []
    for r in rows:
        if cutoff and (r["last_activity_at"] or 0) < cutoff:
            continue
        if not workspace_match(r["working_directory"], r["workspace_dirs"], getattr(args, "workspace", None)):
            continue
        out.append({
            "session": r["id"],
            "title": r["title"],
            "workspace": r["working_directory"],
            "model": r["model"],
            "agent_mode": r["agent_mode"],
            "backend": r["backend_type"],
            "created_at": iso(r["created_at"]),
            "last_activity_at": iso(r["last_activity_at"]),
        })
        if len(out) >= args.limit:
            break
    return out


def row_to_hit(r: sqlite3.Row, session: sqlite3.Row, query: str, include_text: bool = False) -> dict[str, Any]:
    text, meta = extract_text(r["chat_message"])
    snippet, redacted = redact(make_snippet(text, query))
    hit = {
        "evidence_id": evidence_id(r["session_id"], r["row_id"]),
        "session": r["session_id"],
        "row_id": r["row_id"],
        "session_title": session["title"] if session else None,
        "workspace": session["working_directory"] if session else None,
        "timestamp": iso(r["created_at"]),
        "role": meta.get("role"),
        "snippet": snippet,
        "redaction_applied": redacted,
        "source": {"database": "devin-cli", "table": "message_nodes", "row_id": r["row_id"]},
    }
    if include_text:
        red_text, red2 = redact(text[:MAX_TEXT])
        hit["text"] = red_text
        hit["redaction_applied"] = redacted or red2
    return hit


def search(con: sqlite3.Connection, args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    q = fts_query(args.query, args.match)
    fetch = min(max(args.limit * 10, 100), 1000)
    try:
        rows = con.execute(
            """
            SELECT m.row_id, m.session_id, m.chat_message, m.created_at, bm25(message_search) AS rank
            FROM message_search
            JOIN message_nodes m ON m.row_id = message_search.rowid
            WHERE message_search MATCH ?
            ORDER BY rank ASC, m.created_at DESC
            LIMIT ?
            """,
            (q, fetch),
        ).fetchall()
    except sqlite3.Error as exc:
        return {"ok": False, "error": {"kind": "fts-query-error", "message": str(exc), "expanded_query": q}, "hits": []}
    sessions = {r["id"]: r for r in con.execute("SELECT id,title,working_directory,workspace_dirs FROM sessions")}
    cutoff = time.time() - args.days * 86400 if args.days else None
    hits = []
    seen_text = set()
    for r in rows:
        s = sessions.get(r["session_id"])
        if cutoff and (r["created_at"] or 0) < cutoff:
            continue
        if s and not workspace_match(s["working_directory"], s["workspace_dirs"], args.workspace):
            continue
        text, _ = extract_text(r["chat_message"])
        fingerprint = (r["session_id"], re.sub(r"\s+", " ", text.strip())[:4000])
        if fingerprint in seen_text:
            continue
        seen_text.add(fingerprint)
        hit = row_to_hit(r, s, args.query)
        hit["rank"] = r["rank"]
        hits.append(hit)
        if len(hits) >= args.limit:
            break
    return {
        "ok": True,
        "query": args.query,
        "expanded_query": q,
        "scope": {"workspace": args.workspace, "days": args.days},
        "hits": hits,
        "meta": {"search_ms": round((time.perf_counter() - started) * 1000, 2), "timed_out": False, "candidates": len(rows)},
    }


def read_evidence(con: sqlite3.Connection, args: argparse.Namespace) -> dict[str, Any]:
    if args.evidence.isdigit():
        row = con.execute("SELECT row_id,session_id FROM message_nodes WHERE row_id=?", (int(args.evidence),)).fetchone()
        if not row:
            raise SystemExit("evidence not found")
        session, row_id = row["session_id"], row["row_id"]
    else:
        session, row_id = parse_evidence_id(args.evidence)
    rows = con.execute(
        """
        SELECT row_id, session_id, chat_message, created_at FROM message_nodes
        WHERE session_id=? AND row_id BETWEEN ? AND ?
        ORDER BY row_id ASC
        """,
        (session, row_id - args.before, row_id + args.after),
    ).fetchall()
    s = con.execute("SELECT id,title,working_directory,workspace_dirs FROM sessions WHERE id=?", (session,)).fetchone()
    return {
        "ok": True,
        "evidence_id": evidence_id(session, row_id),
        "session": session,
        "session_title": s["title"] if s else None,
        "workspace": s["working_directory"] if s else None,
        "events": [row_to_hit(r, s, args.evidence, include_text=True) for r in rows],
    }


def structured_query(con: sqlite3.Connection, args: argparse.Namespace) -> dict[str, Any]:
    clauses, params = [], []
    if args.role:
        clauses.append("lower(m.chat_message) LIKE ?")
        params.append(f'%"role":"{args.role.lower()}"%')
    if args.contains:
        clauses.append("lower(m.chat_message) LIKE ?")
        params.append(f"%{args.contains.lower()}%")
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    rows = con.execute(
        f"SELECT m.row_id,m.session_id,m.chat_message,m.created_at FROM message_nodes m {where} ORDER BY m.created_at DESC LIMIT ?",
        (*params, max(args.limit * 5, 200)),
    ).fetchall()
    sessions = {r["id"]: r for r in con.execute("SELECT id,title,working_directory,workspace_dirs FROM sessions")}
    cutoff = time.time() - args.days * 86400 if args.days else None
    hits = []
    for r in rows:
        s = sessions.get(r["session_id"])
        if cutoff and (r["created_at"] or 0) < cutoff:
            continue
        if s and not workspace_match(s["working_directory"], s["workspace_dirs"], args.workspace):
            continue
        hits.append(row_to_hit(r, s, args.contains or args.role or ""))
        if len(hits) >= args.limit:
            break
    return {"ok": True, "hits": hits, "filters": {"role": args.role, "contains": args.contains, "workspace": args.workspace, "days": args.days}}


def pack(con: sqlite3.Connection, args: argparse.Namespace) -> dict[str, Any]:
    sargs = argparse.Namespace(**vars(args))
    sargs.query = args.task
    sargs.match = "any"
    result = search(con, sargs)
    chunks, used = [], 0
    for hit in result.get("hits", []):
        block = f"## {hit['evidence_id']}\nsession: {hit.get('session_title') or hit['session']}\nworkspace: {hit.get('workspace')}\ntime: {hit.get('timestamp')}\n\n{hit['snippet']}\n"
        if used + len(block) > args.budget:
            break
        chunks.append(block)
        used += len(block)
    return {"ok": result.get("ok", False), "task": args.task, "budget_chars": args.budget, "used_chars": used, "evidence_pack": "\n".join(chunks), "hits": result.get("hits", [])[: len(chunks)], "warning": "Evidence excerpts only. Open exact evidence before relying on details."}


def doctor(con: sqlite3.Connection, db: Path) -> dict[str, Any]:
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table','virtual table')")}
    required = {"sessions", "message_nodes", "message_search", "tool_call_state"}
    counts = {}
    for table in ["sessions", "message_nodes", "tool_call_state", "prompt_history"]:
        if table in tables:
            counts[table] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return {"ok": required <= tables, "database": str(db), "size_bytes": db.stat().st_size, "required_tables": sorted(required), "missing_tables": sorted(required - tables), "counts": counts, "read_only": True}


def evaluate(con: sqlite3.Connection, args: argparse.Namespace) -> dict[str, Any]:
    cases = []
    with open(args.cases, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                cases.append(json.loads(line))
    results = []
    for case in cases:
        ns = argparse.Namespace(query=case["question"], match=case.get("match", "any"), limit=args.limit, workspace=case.get("workspace"), days=case.get("days", 0))
        started = time.perf_counter()
        res = search(con, ns)
        hits = res.get("hits", [])
        haystack = "\n".join((h.get("snippet") or "") + " " + h.get("evidence_id", "") for h in hits).lower()
        terms = case.get("gold_terms", [])
        term_hit = bool(terms) and any(t.lower() in haystack for t in terms)
        ids = case.get("gold_evidence", [])
        id_hit = bool(ids) and any(x in haystack for x in ids)
        expected_none = case.get("expect_no_results", False)
        passed = (not hits) if expected_none else (term_hit or id_hit or not (terms or ids))
        results.append({"id": case.get("id"), "passed": passed, "hits": len(hits), "latency_ms": round((time.perf_counter() - started) * 1000, 2), "question": case["question"]})
    n = len(results)
    return {"ok": True, "cases": n, "passed": sum(r["passed"] for r in results), "pass_rate": sum(r["passed"] for r in results) / n if n else 0, "results": results}


def emit(obj: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, ensure_ascii=False))
        return
    if "hits" in obj:
        for h in obj["hits"]:
            print(f"{h['evidence_id']}  {h.get('timestamp','')}  {h.get('role','')}\n  {h.get('snippet','')}\n")
    elif "events" in obj:
        for h in obj["events"]:
            print(f"--- {h['evidence_id']} {h.get('role','')}\n{h.get('text','')}\n")
    else:
        print(json.dumps(obj, indent=2, ensure_ascii=False))


def build_mirror(src: sqlite3.Connection, dst: Path, batch: int = 4000) -> dict:
    """Build/rebuild-incrementally the canonical mirror: extracted plain text,
    contentful FTS5, same rowids so evidence ids stay stable. Source untouched."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    out = sqlite3.connect(dst)
    out.execute("PRAGMA journal_mode=WAL")
    out.executescript("""
    CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, working_directory TEXT, backend_type TEXT, model TEXT, agent_mode TEXT, created_at INTEGER, last_activity_at INTEGER, title TEXT, main_chain_id INTEGER, shell_last_seen_index INTEGER, cogs_json TEXT, workspace_dirs TEXT, hidden INTEGER, metadata TEXT);
    CREATE TABLE IF NOT EXISTS message_nodes (row_id INTEGER PRIMARY KEY, session_id TEXT, node_id INTEGER, parent_node_id INTEGER, chat_message TEXT, created_at INTEGER, metadata TEXT);
    CREATE TABLE IF NOT EXISTS tool_call_state (session_id TEXT, tool_call_id TEXT, tool_call_json TEXT, tool_call_update_json TEXT, source_node_ids TEXT);
    CREATE TABLE IF NOT EXISTS prompt_history (id INTEGER PRIMARY KEY, content TEXT, timestamp INTEGER, session_id TEXT, is_shell INTEGER);
    """)
    fts_exists = out.execute("SELECT count(*) FROM sqlite_master WHERE name='message_search'").fetchone()[0]
    if not fts_exists:
        out.execute("CREATE VIRTUAL TABLE message_search USING fts5(content, tokenize='unicode61')")
    hw = out.execute("SELECT COALESCE(MAX(row_id),0) FROM message_nodes").fetchone()[0]
    src_total = src.execute("SELECT MAX(row_id) FROM message_nodes").fetchone()[0] or 0
    # refresh sessions wholesale (small table)
    out.execute("DELETE FROM sessions")
    rows = src.execute("SELECT * FROM sessions").fetchall()
    cols = [d[0] for d in src.execute("SELECT * FROM sessions LIMIT 0").description]
    out.executemany(f"INSERT INTO sessions ({','.join(cols)}) VALUES ({','.join('?'*len(cols))})",
                    [tuple(r) for r in rows])
    out.commit()
    inserted = 0
    while True:
        batch_rows = src.execute(
            "SELECT row_id, session_id, node_id, parent_node_id, chat_message, created_at, metadata FROM message_nodes WHERE row_id > ? ORDER BY row_id LIMIT ?",
            (hw, batch)).fetchall()
        if not batch_rows:
            break
        for r in batch_rows:
            text, meta = extract_text(r["chat_message"])
            if not text.strip():
                text = " "  # keep rowid present so read context windows stay aligned
            out.execute("INSERT OR REPLACE INTO message_nodes VALUES (?,?,?,?,?,?,?)",
                        (r["row_id"], r["session_id"], r["node_id"], r["parent_node_id"], text, r["created_at"], r["metadata"]))
            out.execute("INSERT INTO message_search (rowid, content) VALUES (?,?)", (r["row_id"], text))
        hw = batch_rows[-1]["row_id"]
        inserted += len(batch_rows)
        out.commit()
    out.execute("PRAGMA optimize")
    out.commit()
    stats = {
        "ok": True, "mirror": str(dst), "inserted_rows": inserted,
        "high_water_row_id": hw, "source_max_row_id": src_total,
        "lag_rows": max(0, src_total - hw),
        "size_bytes": dst.stat().st_size,
        "build_ms": round((time.perf_counter() - t0) * 1000, 1),
        "sessions": out.execute("SELECT count(*) FROM sessions").fetchone()[0],
    }
    out.close()
    return stats


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent-memory", description="Evidence-first search over local coding-agent history")
    p.add_argument("--db", type=Path, default=None)
    p.add_argument("--json", action="store_true", default=True)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--workspace")
        sp.add_argument("--days", type=int, default=0)
        sp.add_argument("--limit", type=int, default=8)

    sp = sub.add_parser("build-mirror")
    sp.add_argument("--out", type=Path, default=MIRROR_DB)
    sp.add_argument("--batch", type=int, default=4000)
    sp = sub.add_parser("doctor")
    sp = sub.add_parser("sessions")
    common(sp)
    sp = sub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("--match", choices=["all", "any", "phrase", "raw"], default="all")
    common(sp)
    sp = sub.add_parser("read")
    sp.add_argument("evidence")
    sp.add_argument("--before", type=int, default=2)
    sp.add_argument("--after", type=int, default=3)
    sp = sub.add_parser("query")
    sp.add_argument("--role", choices=["user", "assistant", "system", "tool"])
    sp.add_argument("--contains")
    common(sp)
    sp = sub.add_parser("pack")
    sp.add_argument("task")
    sp.add_argument("--budget", type=int, default=6000)
    sp.add_argument("--match", choices=["all", "any", "phrase", "raw"], default="any")
    common(sp)
    sp = sub.add_parser("usage")
    sp.add_argument("--days", type=int, default=30)
    sp = sub.add_parser("eval")
    sp.add_argument("cases")
    sp.add_argument("--limit", type=int, default=5)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.db is None:
        args.db = DEFAULT_DB if args.cmd == "build-mirror" else default_db()
    con = connect(args.db)
    t0 = time.time()
    try:
        if args.cmd == "build-mirror":
            obj = build_mirror(con, args.out, args.batch)
        elif args.cmd == "doctor":
            obj = doctor(con, args.db)
            obj["mirror"] = str(MIRROR_DB) if MIRROR_DB.exists() else None
        elif args.cmd == "sessions":
            obj = {"ok": True, "sessions": session_rows(con, args)}
        elif args.cmd == "search":
            obj = search(con, args)
        elif args.cmd == "read":
            obj = read_evidence(con, args)
        elif args.cmd == "query":
            obj = structured_query(con, args)
        elif args.cmd == "pack":
            obj = pack(con, args)
        elif args.cmd == "eval":
            obj = evaluate(con, args)
        elif args.cmd == "usage":
            obj = usage_report(args.days)
        else:
            raise AssertionError(args.cmd)
        ms = (time.time() - t0) * 1000
        if args.cmd in ("search", "read", "query", "pack", "sessions"):
            n = len(obj.get("hits") or obj.get("rows") or obj.get("sessions") or obj.get("excerpts") or [])
            log_usage(args.cmd, args, n, ms)
        emit(obj, True)
        return 0 if obj.get("ok", True) else 2
    finally:
        con.close()


if __name__ == "__main__":
    raise SystemExit(main())
