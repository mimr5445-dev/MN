from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .store import Store, initialize_store, new_id, read_config, utc_now


def emit(value: Any) -> None:
    if isinstance(value, (dict, list)):
        print(json.dumps(value, ensure_ascii=False, indent=2))
    else:
        print(value)


def get_store(args: argparse.Namespace) -> Store:
    root = Path(getattr(args, "project_root", ".") or ".").resolve()
    return Store(root)


def cmd_init(args: argparse.Namespace) -> int:
    root = Path(args.project_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    state_dir = root / ".mn"
    state_dir.mkdir(parents=True, exist_ok=True)
    config_path = state_dir / "config.json"
    protocol_path = state_dir / "AGENT_PROTOCOL.md"
    if not config_path.exists():
        config = {
            "mn_version": __version__,
            "project_name": args.name or root.name,
            "project_root": ".",
            "knowledge_scope": "project",
            "created_at": utc_now(),
            "settings": {
                "require_task_evidence": True,
                "allow_global_knowledge_promotion": False,
            },
        }
        config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not protocol_path.exists():
        source = Path(__file__).parent / "templates" / "AGENT_PROTOCOL.md"
        shutil.copyfile(source, protocol_path)
    initialize_store(root)
    emit({"status": "initialized", "project": args.name or root.name, "state": str(state_dir), "database": str(state_dir / "mn.sqlite3"), "protocol": str(protocol_path)})
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.connect() as conn:
        counts = {}
        for table, key in (("agents", "active_agents"), ("tasks", "tasks"), ("knowledge", "knowledge"), ("forum_topics", "forum_topics"), ("skills", "skills")):
            if table == "agents":
                row = conn.execute("SELECT COUNT(*) FROM agents WHERE status='active'").fetchone()
            else:
                row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            counts[key] = row[0]
        task_states = {r[0]: r[1] for r in conn.execute("SELECT status,COUNT(*) FROM tasks GROUP BY status")}
    config = read_config(store.project_root)
    emit({"project": config.get("project_name", store.project_root.name), "mn_version": __version__, **counts, "task_states": task_states})
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    store = get_store(args)
    checks: list[dict[str, str]] = []
    config_path = store.state_dir / "config.json"
    protocol_path = store.state_dir / "AGENT_PROTOCOL.md"
    checks.append({"check": "configuration", "status": "ok" if config_path.is_file() else "missing"})
    checks.append({"check": "agent_protocol", "status": "ok" if protocol_path.is_file() else "missing"})
    checks.append({"check": "database", "status": "ok" if store.db_path.is_file() else "missing"})
    try:
        with store.connect() as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            version = conn.execute("SELECT version FROM schema_info LIMIT 1").fetchone()
        checks.append({"check": "database_integrity", "status": "ok" if integrity == "ok" else str(integrity)})
        checks.append({"check": "schema_version", "status": "ok" if version and version[0] <= 1 else "unsupported"})
    except sqlite3.Error as exc:
        checks.append({"check": "database_integrity", "status": f"error: {exc}"})
    passed = all(item["status"] == "ok" for item in checks)
    emit({"status": "healthy" if passed else "needs_attention", "checks": checks})
    return 0 if passed else 2


def cmd_agent_start(args: argparse.Namespace) -> int:
    store = get_store(args)
    agent_id = new_id("agt")
    now = utc_now()
    with store.transaction(immediate=True) as conn:
        conn.execute("INSERT INTO agents(id,name,role,status,started_at,last_seen) VALUES(?,?,?,?,?,?)", (agent_id, args.name, args.role or "", "active", now, now))
        store.record_event(conn, "agent.started", agent_id, {"name": args.name, "role": args.role or ""})
    emit({"agent_id": agent_id, "name": args.name, "status": "active"})
    return 0


def cmd_agent_list(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.connect() as conn:
        rows = conn.execute("SELECT id,name,role,status,started_at,last_seen FROM agents ORDER BY started_at DESC").fetchall()
    emit([dict(row) for row in rows])
    return 0


def cmd_agent_stop(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.transaction(immediate=True) as conn:
        cur = conn.execute("UPDATE agents SET status='inactive',last_seen=? WHERE id=?", (utc_now(), args.agent_id))
        if cur.rowcount == 0:
            raise ValueError(f"Unknown agent: {args.agent_id}")
        store.record_event(conn, "agent.stopped", args.agent_id)
    emit({"agent_id": args.agent_id, "status": "inactive"})
    return 0


def cmd_task_create(args: argparse.Namespace) -> int:
    store = get_store(args)
    task_id, now = new_id("tsk"), utc_now()
    with store.transaction(immediate=True) as conn:
        conn.execute("INSERT INTO tasks(id,title,description,status,created_at,updated_at) VALUES(?,?,?,?,?,?)", (task_id, args.title, args.description or "", "open", now, now))
        store.record_event(conn, "task.created", args.agent or "", {"task_id": task_id, "title": args.title})
    emit({"task_id": task_id, "status": "open", "title": args.title})
    return 0


def cmd_task_list(args: argparse.Namespace) -> int:
    store = get_store(args)
    query = "SELECT id,title,description,status,owner_agent,created_at,updated_at FROM tasks"
    params: tuple[Any, ...] = ()
    if args.status:
        query += " WHERE status=?"
        params = (args.status,)
    query += " ORDER BY created_at DESC"
    with store.connect() as conn:
        rows = conn.execute(query, params).fetchall()
    emit([dict(row) for row in rows])
    return 0


def cmd_task_claim(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.transaction(immediate=True) as conn:
        agent = conn.execute("SELECT status FROM agents WHERE id=?", (args.agent,)).fetchone()
        if not agent or agent[0] != "active":
            raise ValueError("The agent does not exist or is not active.")
        task = conn.execute("SELECT status,owner_agent FROM tasks WHERE id=?", (args.task_id,)).fetchone()
        if not task:
            raise ValueError(f"Unknown task: {args.task_id}")
        if task["status"] == "completed":
            raise ValueError("A completed task cannot be claimed.")
        if task["owner_agent"] and task["owner_agent"] != args.agent:
            raise ValueError(f"Task is already owned by {task['owner_agent']}.")
        conn.execute("UPDATE tasks SET status='in_progress',owner_agent=?,updated_at=? WHERE id=?", (args.agent, utc_now(), args.task_id))
        store.record_event(conn, "task.claimed", args.agent, {"task_id": args.task_id})
    emit({"task_id": args.task_id, "owner_agent": args.agent, "status": "in_progress"})
    return 0


def cmd_task_complete(args: argparse.Namespace) -> int:
    store = get_store(args)
    evidence = args.evidence.strip()
    if not evidence:
        raise ValueError("Completion requires concrete evidence.")
    with store.transaction(immediate=True) as conn:
        task = conn.execute("SELECT status,owner_agent FROM tasks WHERE id=?", (args.task_id,)).fetchone()
        if not task:
            raise ValueError(f"Unknown task: {args.task_id}")
        if task["owner_agent"] != args.agent:
            raise ValueError("Only the current task owner can complete this task.")
        if task["status"] not in ("in_progress", "blocked"):
            raise ValueError(f"Task cannot be completed from state: {task['status']}")
        conn.execute("UPDATE tasks SET status='completed',evidence=?,updated_at=?,completed_at=? WHERE id=?", (evidence, utc_now(), utc_now(), args.task_id))
        store.record_event(conn, "task.completed", args.agent, {"task_id": args.task_id, "evidence": evidence})
    emit({"task_id": args.task_id, "status": "completed", "evidence": evidence})
    return 0


def cmd_handoff(args: argparse.Namespace) -> int:
    store = get_store(args)
    handoff_id, now = new_id("hnd"), utc_now()
    with store.transaction(immediate=True) as conn:
        task = conn.execute("SELECT status,owner_agent FROM tasks WHERE id=?", (args.task_id,)).fetchone()
        if not task:
            raise ValueError(f"Unknown task: {args.task_id}")
        if task["owner_agent"] != args.from_agent:
            raise ValueError("The source agent is not the current task owner.")
        target = conn.execute("SELECT status FROM agents WHERE id=?", (args.to_agent,)).fetchone()
        if not target or target[0] != "active":
            raise ValueError("The receiving agent does not exist or is not active.")
        conn.execute("INSERT INTO handoffs(id,task_id,from_agent,to_agent,summary,blockers,next_step,created_at) VALUES(?,?,?,?,?,?,?,?)", (handoff_id, args.task_id, args.from_agent, args.to_agent, args.summary, args.blockers or "", args.next_step, now))
        conn.execute("UPDATE tasks SET owner_agent=?,status='in_progress',updated_at=? WHERE id=?", (args.to_agent, now, args.task_id))
        store.record_event(conn, "task.handed_off", args.from_agent, {"task_id": args.task_id, "to_agent": args.to_agent, "handoff_id": handoff_id})
    emit({"handoff_id": handoff_id, "task_id": args.task_id, "from_agent": args.from_agent, "to_agent": args.to_agent, "status": "transferred"})
    return 0


def cmd_knowledge_add(args: argparse.Namespace) -> int:
    store = get_store(args)
    knowledge_id, now = new_id("knw"), utc_now()
    tags = [tag.strip() for tag in (args.tags or "").split(",") if tag.strip()]
    if args.scope == "global":
        config = read_config(store.project_root)
        if not config.get("settings", {}).get("allow_global_knowledge_promotion", False):
            raise ValueError("Global knowledge is disabled for this project. Record it in project scope first.")
    with store.transaction(immediate=True) as conn:
        conn.execute("INSERT INTO knowledge(id,title,content,scope,status,source,evidence,confidence,tags,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (knowledge_id, args.title, args.content, args.scope, "recorded", args.source or "", "", args.confidence, json.dumps(tags), now, now))
        store.record_event(conn, "knowledge.recorded", args.agent or "", {"knowledge_id": knowledge_id, "scope": args.scope})
    emit({"knowledge_id": knowledge_id, "status": "recorded", "scope": args.scope})
    return 0


def cmd_knowledge_search(args: argparse.Namespace) -> int:
    store = get_store(args)
    term = f"%{args.query}%"
    with store.connect() as conn:
        rows = conn.execute("SELECT id,title,content,scope,status,source,confidence,tags,created_at FROM knowledge WHERE title LIKE ? OR content LIKE ? ORDER BY updated_at DESC", (term, term)).fetchall()
    emit([dict(row) for row in rows])
    return 0


def cmd_knowledge_list(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.connect() as conn:
        rows = conn.execute("SELECT id,title,scope,status,source,confidence,created_at FROM knowledge ORDER BY created_at DESC").fetchall()
    emit([dict(row) for row in rows])
    return 0


def cmd_knowledge_verify(args: argparse.Namespace) -> int:
    store = get_store(args)
    if not args.evidence.strip():
        raise ValueError("Verification requires evidence.")
    with store.transaction(immediate=True) as conn:
        cur = conn.execute("UPDATE knowledge SET status='verified',evidence=?,updated_at=? WHERE id=? AND status IN ('recorded','verified')", (args.evidence, utc_now(), args.knowledge_id))
        if cur.rowcount == 0:
            raise ValueError("Knowledge item not found or cannot be verified from its current state.")
        store.record_event(conn, "knowledge.verified", args.agent or "", {"knowledge_id": args.knowledge_id, "evidence": args.evidence})
    emit({"knowledge_id": args.knowledge_id, "status": "verified"})
    return 0


def cmd_knowledge_promote(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.transaction(immediate=True) as conn:
        row = conn.execute("SELECT status,scope FROM knowledge WHERE id=?", (args.knowledge_id,)).fetchone()
        if not row:
            raise ValueError(f"Unknown knowledge item: {args.knowledge_id}")
        if row["status"] != "verified":
            raise ValueError("Only verified knowledge can be promoted.")
        if row["scope"] == "project":
            config = read_config(store.project_root)
            if not config.get("settings", {}).get("allow_global_knowledge_promotion", False):
                raise ValueError("Global promotion is disabled. Obtain project authorization and update its MN settings first.")
            conn.execute("UPDATE knowledge SET scope='global',status='promoted',updated_at=? WHERE id=?", (utc_now(), args.knowledge_id))
        else:
            conn.execute("UPDATE knowledge SET status='promoted',updated_at=? WHERE id=?", (utc_now(), args.knowledge_id))
        store.record_event(conn, "knowledge.promoted", args.agent or "", {"knowledge_id": args.knowledge_id})
    emit({"knowledge_id": args.knowledge_id, "status": "promoted"})
    return 0


def cmd_forum_create(args: argparse.Namespace) -> int:
    store = get_store(args)
    topic_id, now = new_id("top"), utc_now()
    with store.transaction(immediate=True) as conn:
        conn.execute("INSERT INTO forum_topics(id,title,description,status,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (topic_id, args.title, args.description, "OPEN", args.agent or "", now, now))
        store.record_event(conn, "forum.topic_created", args.agent or "", {"topic_id": topic_id})
    emit({"topic_id": topic_id, "status": "OPEN"})
    return 0


def cmd_forum_reply(args: argparse.Namespace) -> int:
    store = get_store(args)
    reply_id, now = new_id("rpl"), utc_now()
    with store.transaction(immediate=True) as conn:
        exists = conn.execute("SELECT 1 FROM forum_topics WHERE id=?", (args.topic_id,)).fetchone()
        if not exists:
            raise ValueError(f"Unknown forum topic: {args.topic_id}")
        conn.execute("INSERT INTO forum_replies(id,topic_id,agent_id,content,created_at) VALUES(?,?,?,?,?)", (reply_id, args.topic_id, args.agent or "", args.content, now))
        conn.execute("UPDATE forum_topics SET updated_at=? WHERE id=?", (now, args.topic_id))
        store.record_event(conn, "forum.reply_added", args.agent or "", {"topic_id": args.topic_id, "reply_id": reply_id})
    emit({"reply_id": reply_id, "topic_id": args.topic_id})
    return 0


def cmd_forum_list(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.connect() as conn:
        rows = conn.execute("SELECT id,title,description,status,created_by,created_at,updated_at FROM forum_topics ORDER BY updated_at DESC").fetchall()
    emit([dict(row) for row in rows])
    return 0


def cmd_forum_state(args: argparse.Namespace) -> int:
    store = get_store(args)
    allowed = {"OPEN", "INVESTIGATING", "PROPOSED", "TESTING", "VERIFIED", "REJECTED", "CLOSED"}
    if args.status not in allowed:
        raise ValueError(f"Invalid forum status. Choose from: {', '.join(sorted(allowed))}")
    if args.status == "VERIFIED" and not (args.evidence or "").strip():
        raise ValueError("A forum topic can only be marked VERIFIED with --evidence.")
    with store.transaction(immediate=True) as conn:
        cur = conn.execute("UPDATE forum_topics SET status=?,updated_at=? WHERE id=?", (args.status, utc_now(), args.topic_id))
        if not cur.rowcount:
            raise ValueError(f"Unknown forum topic: {args.topic_id}")
        store.record_event(conn, "forum.status_changed", args.agent or "", {"topic_id": args.topic_id, "status": args.status, "evidence": args.evidence or ""})
    emit({"topic_id": args.topic_id, "status": args.status})
    return 0


def cmd_skill_create(args: argparse.Namespace) -> int:
    store = get_store(args)
    skill_id, now = new_id("skl"), utc_now()
    if args.scope == "global":
        config = read_config(store.project_root)
        if not config.get("settings", {}).get("allow_global_knowledge_promotion", False):
            raise ValueError("Global skills are disabled for this project.")
    with store.transaction(immediate=True) as conn:
        conn.execute("INSERT INTO skills(id,name,description,scope,status,version,content,evidence,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (skill_id, args.name, args.description or "", args.scope, "draft", args.version, args.content, "", now, now))
        store.record_event(conn, "skill.created", args.agent or "", {"skill_id": skill_id, "scope": args.scope})
    emit({"skill_id": skill_id, "status": "draft", "scope": args.scope})
    return 0


def cmd_skill_list(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.connect() as conn:
        rows = conn.execute("SELECT id,name,description,scope,status,version,created_at FROM skills ORDER BY created_at DESC").fetchall()
    emit([dict(row) for row in rows])
    return 0


def cmd_skill_verify(args: argparse.Namespace) -> int:
    store = get_store(args)
    if not args.evidence.strip():
        raise ValueError("Skill verification requires test evidence.")
    with store.transaction(immediate=True) as conn:
        cur = conn.execute("UPDATE skills SET status='verified',evidence=?,updated_at=? WHERE id=? AND status='draft'", (args.evidence, utc_now(), args.skill_id))
        if not cur.rowcount:
            raise ValueError("Skill not found or is not in draft state.")
        store.record_event(conn, "skill.verified", args.agent or "", {"skill_id": args.skill_id, "evidence": args.evidence})
    emit({"skill_id": args.skill_id, "status": "verified"})
    return 0


def cmd_onboard(args: argparse.Namespace) -> int:
    store = get_store(args)
    protocol = store.state_dir / "AGENT_PROTOCOL.md"
    print(protocol.read_text(encoding="utf-8"))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    store = get_store(args)
    with store.connect() as conn:
        row = conn.execute("SELECT status,owner_agent,evidence FROM tasks WHERE id=?", (args.task_id,)).fetchone()
    if not row:
        raise ValueError(f"Unknown task: {args.task_id}")
    checks = [
        {"check": "task_has_owner", "passed": bool(row["owner_agent"])},
        {"check": "task_has_completion_evidence", "passed": bool(row["evidence"])},
        {"check": "task_completed", "passed": row["status"] == "completed"},
    ]
    passed = all(item["passed"] for item in checks)
    emit({"task_id": args.task_id, "verified": passed, "checks": checks})
    return 0 if passed else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mn", description="MN — Universal Collective Intelligence & Project Operating System")
    parser.add_argument("--project-root", default=".", help="Project root containing the .mn state directory")
    parser.add_argument("--version", action="version", version=f"MN {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="Initialize MN in a project")
    p.add_argument("--name")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("status", help="Show project and MN status")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("doctor", help="Validate the local MN installation")
    p.set_defaults(func=cmd_doctor)
    p = sub.add_parser("onboard", help="Print the agent operating protocol")
    p.set_defaults(func=cmd_onboard)
    p = sub.add_parser("verify", help="Verify task completion record")
    p.add_argument("task_id")
    p.set_defaults(func=cmd_verify)

    agent = sub.add_parser("agent", help="Manage agents")
    agent_sub = agent.add_subparsers(dest="agent_command", required=True)
    p = agent_sub.add_parser("start"); p.add_argument("--name", required=True); p.add_argument("--role", default=""); p.set_defaults(func=cmd_agent_start)
    p = agent_sub.add_parser("list"); p.set_defaults(func=cmd_agent_list)
    p = agent_sub.add_parser("stop"); p.add_argument("agent_id"); p.set_defaults(func=cmd_agent_stop)

    task = sub.add_parser("task", help="Manage project tasks")
    task_sub = task.add_subparsers(dest="task_command", required=True)
    p = task_sub.add_parser("create"); p.add_argument("title"); p.add_argument("--description", default=""); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_task_create)
    p = task_sub.add_parser("list"); p.add_argument("--status", choices=["open","in_progress","blocked","handed_off","completed"]); p.set_defaults(func=cmd_task_list)
    p = task_sub.add_parser("claim"); p.add_argument("task_id"); p.add_argument("--agent", required=True); p.set_defaults(func=cmd_task_claim)
    p = task_sub.add_parser("complete"); p.add_argument("task_id"); p.add_argument("--agent", required=True); p.add_argument("--evidence", required=True); p.set_defaults(func=cmd_task_complete)

    p = sub.add_parser("handoff", help="Transfer a task to another active agent")
    p.add_argument("task_id"); p.add_argument("--from-agent", required=True); p.add_argument("--to-agent", required=True); p.add_argument("--summary", required=True); p.add_argument("--blockers", default=""); p.add_argument("--next-step", required=True); p.set_defaults(func=cmd_handoff)

    knowledge = sub.add_parser("knowledge", help="Manage project knowledge")
    knowledge_sub = knowledge.add_subparsers(dest="knowledge_command", required=True)
    p = knowledge_sub.add_parser("add"); p.add_argument("title"); p.add_argument("--content", required=True); p.add_argument("--scope", choices=["project","global"], default="project"); p.add_argument("--source", default=""); p.add_argument("--confidence", type=float, default=0.5); p.add_argument("--tags", default=""); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_knowledge_add)
    p = knowledge_sub.add_parser("search"); p.add_argument("query"); p.set_defaults(func=cmd_knowledge_search)
    p = knowledge_sub.add_parser("list"); p.set_defaults(func=cmd_knowledge_list)
    p = knowledge_sub.add_parser("verify"); p.add_argument("knowledge_id"); p.add_argument("--evidence", required=True); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_knowledge_verify)
    p = knowledge_sub.add_parser("promote"); p.add_argument("knowledge_id"); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_knowledge_promote)

    forum = sub.add_parser("forum", help="Manage shared engineering topics")
    forum_sub = forum.add_subparsers(dest="forum_command", required=True)
    p = forum_sub.add_parser("create"); p.add_argument("title"); p.add_argument("--description", required=True); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_forum_create)
    p = forum_sub.add_parser("reply"); p.add_argument("topic_id"); p.add_argument("--content", required=True); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_forum_reply)
    p = forum_sub.add_parser("list"); p.set_defaults(func=cmd_forum_list)
    p = forum_sub.add_parser("state"); p.add_argument("topic_id"); p.add_argument("status", choices=["OPEN","INVESTIGATING","PROPOSED","TESTING","VERIFIED","REJECTED","CLOSED"]); p.add_argument("--evidence", default=""); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_forum_state)

    skill = sub.add_parser("skill", help="Manage reusable skills")
    skill_sub = skill.add_subparsers(dest="skill_command", required=True)
    p = skill_sub.add_parser("create"); p.add_argument("name"); p.add_argument("--description", default=""); p.add_argument("--content", required=True); p.add_argument("--scope", choices=["project","global"], default="project"); p.add_argument("--version", default="1.0.0"); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_skill_create)
    p = skill_sub.add_parser("list"); p.set_defaults(func=cmd_skill_list)
    p = skill_sub.add_parser("verify"); p.add_argument("skill_id"); p.add_argument("--evidence", required=True); p.add_argument("--agent", default=""); p.set_defaults(func=cmd_skill_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError, RuntimeError, sqlite3.Error) as exc:
        print(f"mn: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
