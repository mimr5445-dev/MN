#!/usr/bin/env python3
"""منظومة المشروع: ذاكرة متراكمة، ومهام مترابطة، واستلام تلقائي، ونتائج تُبنى عليها.

صالحة لأي مشروع: انسخ مجلد tools/ و docs/knowledge/ ثم شغّل `init`.

الأوامر الرئيسية:
  init                                           تهيئة المجلدات وملف المشروع
  onboard                                        الأمر الأول لكل وكيل: الحالة، والمتاح، والسياق
  task new --id X --title T --goal G --acceptance A [--priority 1-5] [--depends a,b] [--relates c] [--tags ..] --author N
  task list                                      كل المهام غير المكتملة وحالتها
  task next --agent N [--claim]                  يختار أفضل مهمة متاحة ويعرض سياقها (ويستلمها مع --claim)
  task claim ID --agent N                        يستلم مهمة متاحة
  task start ID --agent N                        ينقلها إلى التنفيذ
  task renew ID --agent N                        يمدد عقد الاستلام لمن يعمل بها طويلاً
  task release ID --agent N --note S             يتركها متاحة، ويحفظ ما أُنجز في نتيجتها
  task block ID --agent N --reason S             يوقفها بسبب مكتوب
  task unblock ID --reason S --author N          يرفع الإيقاف
  task complete ID --agent N                     يُغلقها بعد التحقق من النتيجة، ويفتح ما بعدها
  task graph | task board                        الرسم البياني، ولوحة Markdown للتقدم
  new failure|note|idea|skill ...                تسجيل المعرفة كما كان
  log --author N --summary S [--task ID]         سطر في السجل
  search TAG                                     بحث بالوسوم في كل شيء
  check                                          فحص شامل يفشل إن كان أي شيء غير مكتمل
"""
import argparse
import os
import re
import signal
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
K = ROOT / "docs" / "knowledge"
TASKS = K / "tasks"
RESULTS = K / "results"
LEDGER = K / "LEDGER.md"
PROJECT = K / "project.json"

KINDS = {"failure": ("failures", "F"), "note": ("notes", "N"),
         "idea": ("ideas", "I"), "skill": ("skills", "S")}
CATEGORIES = ["process", "android", "rendering", "architecture", "debugging",
              "performance", "docs", "git", "testing"]
STATUSES = ["todo", "claimed", "in_progress", "blocked", "done", "dropped"]
ACTIVE = ("claimed", "in_progress")
RESULT_SECTIONS = ["## الناتج", "## الملفات المتأثرة", "## الأدلة", "## المشكلات",
                   "## ماذا يبني عليه التالي", "## الدروس"]
REQUIRED_META = {
    "failure": ["id", "title", "author", "date", "tags"],
    "note": ["id", "title", "author", "date", "tags"],
    "idea": ["id", "title", "author", "date", "tags", "status"],
    "skill": ["id", "title", "author", "date", "tags", "category", "evidence"],
}
REQUIRED_HEADINGS = {
    "failure": ["## ما حدث", "## السبب", "## الإصلاح", "## الوقاية"],
    "note": ["## الملاحظة"],
    "idea": ["## الفكرة", "## الدليل"],
    "skill": ["## متى تُستخدم", "## الخطوات", "## الدليل"],
}
TASK_ID = re.compile(r"^[A-Z]+-\d{2,4}$")
ENTRY_ID = re.compile(r"^[FNIS]-\d{4}$")
TIME_FMT = "%Y-%m-%dT%H:%M:%SZ"


# ---------- الزمن ----------
def now():
    env = os.environ.get("KB_NOW")
    if env:
        return datetime.fromisoformat(env).replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def today():
    return os.environ.get("KB_DATE") or now().date().isoformat()


def stamp():
    return now().strftime(TIME_FMT)


def parse_time(s):
    try:
        return datetime.strptime(str(s), TIME_FMT).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


# ---------- قراءة الملفات وكتابتها ----------
def slugify(text):
    s = re.sub(r"[^\w\u064B-\u065F\u0670\-]+", "-", text.strip(), flags=re.UNICODE).strip("-")
    return s[:50] or "entry"


def read_entry(path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    if not m:
        return None, text
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            v = v.strip()
            if v.startswith("["):
                v = [x.strip() for x in v.strip("[]").split(",") if x.strip()]
            meta[k.strip()] = v
    return meta, m.group(2)


def write_entry(path, meta, body):
    lines = ["---"]
    for k, v in meta.items():
        if isinstance(v, list):
            v = "[" + ", ".join(v) + "]"
        lines.append(f"{k}: {v}")
    lines.append("---")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n\n" + body.strip() + "\n", encoding="utf-8")


def section(text, heading):
    out, inside = [], False
    for line in text.splitlines():
        if line.strip() == heading:
            inside = True
            continue
        if inside and line.startswith("## "):
            break
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def meaningful(text):
    return any(l.strip() and l.strip() not in ("…", "- …") for l in text.splitlines())


def all_entries():
    for kind, (folder, _) in KINDS.items():
        base = K / folder
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.md")):
            if p.name.lower() == "readme.md":
                continue
            meta, body = read_entry(p)
            if meta is not None:
                yield kind, p, meta, body


def next_entry_id(kind):
    _, prefix = KINDS[kind]
    nums = [int(str(m["id"]).split("-")[-1]) for k, _, m, _ in all_entries()
            if k == kind and ENTRY_ID.match(str(m.get("id", "")))]
    return f"{prefix}-{(max(nums) if nums else 0) + 1:04d}"


# ---------- السجل ----------
def ledger_lines():
    if not LEDGER.exists():
        return []
    return [l for l in LEDGER.read_text(encoding="utf-8").splitlines() if re.match(r"^- L-\d{4} \|", l)]


def ledger_add(kind, ref, task, author, summary):
    nums = [int(re.match(r"^- L-(\d{4})", l).group(1)) for l in ledger_lines()]
    lid = f"L-{(max(nums) if nums else 0) + 1:04d}"
    line = f"- {lid} | {stamp()} | {task or '-'} | {author or '-'} | {kind} | {ref or '-'} | {summary}"
    if not LEDGER.exists():
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        LEDGER.write_text("# السجل الزمني\n\nلا يُحذف منه سطر ولا يُعدَّل. كل حدث جديد يُضاف في الأسفل.\n\n",
                          encoding="utf-8")
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    return lid


def need(value, name):
    if value is None or not str(value).strip():
        sys.exit(f"خطأ: الحقل --{name} إلزامي")
    return str(value).strip()


def split_list(text):
    return [t.strip() for t in (text or "").split(",") if t.strip()]


# ---------- المهام ----------
def get_tasks():
    tasks = {}
    if TASKS.exists():
        for p in sorted(TASKS.glob("*.md")):
            meta, body = read_entry(p)
            if meta and meta.get("id"):
                tasks[meta["id"]] = (p, meta, body)
    return tasks


def status(m):
    return m.get("status", "todo")


def deps_of(m):
    return list(m.get("depends_on") or [])


def links_of(m):
    return deps_of(m) + list(m.get("relates_to") or [])


def lease_expired(m):
    ct = parse_time(m.get("claimed_at"))
    if not m.get("claimed_by") or ct is None:
        return True
    hours = float(m.get("lease_hours") or 24)
    return now() > ct + timedelta(hours=hours)


def available(m):
    st = status(m)
    if st == "todo":
        return True
    if st in ACTIVE:
        return lease_expired(m)
    return False


def deps_unmet(m, tasks):
    return [d for d in deps_of(m) if d not in tasks or status(tasks[d][1]) != "done"]


def save_task(path, meta, body):
    write_entry(path, meta, body)


def result_path(tid):
    return RESULTS / f"{tid}.md"


def read_result(tid):
    p = result_path(tid)
    return p.read_text(encoding="utf-8") if p.exists() else None


RESULT_TEMPLATE = """# نتيجة {tid}: {title}

## الناتج
…

## الملفات المتأثرة
…

## الأدلة
…

## المشكلات
…

## ماذا يبني عليه التالي
…

## الدروس
- …
"""


def ensure_result_template(tid, title):
    p = result_path(tid)
    if not p.exists():
        RESULTS.mkdir(parents=True, exist_ok=True)
        p.write_text(RESULT_TEMPLATE.format(tid=tid, title=title), encoding="utf-8")


def validate_result(tid):
    text = read_result(tid)
    if text is None:
        return [f"لا يوجد ملف نتيجة: docs/knowledge/results/{tid}.md"]
    errors = []
    for h in RESULT_SECTIONS:
        sec = section(text, h)
        if h == "## الدروس":
            ok = any(l.strip().startswith("- ") and l.strip() != "- …" for l in sec.splitlines())
        else:
            ok = meaningful(sec)
        if not ok:
            errors.append(f"قسم '{h}' فارغ أو لم يُكتب")
    return errors


def append_to_result(tid, heading, text):
    p = result_path(tid)
    with p.open("a", encoding="utf-8") as f:
        f.write(f"\n{heading}\n{text.strip()}\n")


def update_task(tid, tasks, **changes):
    path, meta, body = tasks[tid]
    meta.update(changes)
    save_task(path, meta, body)


def cycle_in(tasks):
    state = {}

    def visit(t, stack):
        state[t] = 1
        for d in deps_of(tasks[t][1]):
            if d not in tasks:
                continue
            if state.get(d) == 1:
                return d
            if state.get(d) is None:
                found = visit(d, stack)
                if found:
                    return found
        state[t] = 2
        return None

    for t in tasks:
        if state.get(t) is None:
            found = visit(t, [])
            if found:
                return found
    return None


def last_done(tasks):
    done = [(m.get("done_at") or "", tid) for tid, (_, m, _) in tasks.items() if status(m) == "done"]
    done = [d for d in done if d[0]]
    return max(done)[1] if done else None


def unlock_count(tid, tasks):
    return sum(1 for t2, (_, m2, _) in tasks.items()
               if tid in deps_of(m2) and status(m2) not in ("done", "dropped"))


def ranked(tasks):
    recent = last_done(tasks)
    out = []
    for tid, (_, m, _) in tasks.items():
        if not available(m) or deps_unmet(m, tasks):
            continue
        unlocks = unlock_count(tid, tasks)
        linked = bool(recent) and (recent in links_of(m) or tid in links_of(tasks[recent][1]))
        prio = int(m.get("priority") or 3)
        out.append(((prio, -unlocks, 0 if linked else 1, tid), tid, prio, unlocks, linked))
    out.sort(key=lambda x: x[0])
    return out


def why(prio, unlocks, linked):
    parts = [f"أولوية {prio}"]
    if unlocks:
        parts.append(f"تفتح {unlocks} مهمة بعدها")
    if linked:
        parts.append("مرتبطة بآخر مهمة أُنجزت")
    return "، ".join(parts)


def print_context(tid, tasks):
    _, m, _ = tasks[tid]
    print(f"\n=== سياق {tid}: {m.get('title')} ===")
    refs = [r for r in links_of(m) if r in tasks]
    if not refs:
        print("لا توجد نتائج سابقة مرتبطة بها.")
    for r in refs:
        text = read_result(r)
        if not text:
            print(f"- {r}: لا توجد نتيجة بعد")
            continue
        print(f"\n--- نتيجة {r} ({status(tasks[r][1])}) ---")
        for h in ("## الناتج", "## المشكلات", "## ماذا يبني عليه التالي"):
            sec = section(text, h)
            if meaningful(sec):
                print(f"{h}\n" + "\n".join(sec.splitlines()[:8]))
    tags = set(m.get("tags") or [])
    related = [(k, meta) for k, _, meta, _ in all_entries() if tags & set(meta.get("tags") or [])]
    if related:
        print("\n--- تجارب ومعارف بوسوم مشتركة (اقرأها قبل أن تبدأ) ---")
        for k, meta in related[:12]:
            print(f"{meta['id']} {meta['title']}")


# ---------- أوامر المعرفة ----------
def cmd_init(_):
    for d in [TASKS, RESULTS, K / "failures", K / "notes", K / "ideas", K / "templates", K / "skills"]:
        d.mkdir(parents=True, exist_ok=True)
    if not PROJECT.exists():
        PROJECT.write_text('{\n  "name": "%s",\n  "default_branch": "main"\n}\n' % ROOT.name, encoding="utf-8")
    if not LEDGER.exists():
        ledger_add("init", None, None, "system", "تهيئة منظومة المشروع")
    print(f"جاهز: {K.relative_to(ROOT)}")


def cmd_new(a):
    kind = a.kind
    author = need(a.author, "author")
    title = need(a.title, "title")
    tags = split_list(a.tags)
    folder, _ = KINDS[kind]
    eid = next_entry_id(kind)
    meta = {"id": eid, "title": title, "author": author, "date": today(), "tags": tags}
    if a.task:
        meta["task"] = a.task
    if kind == "failure":
        body = (f"## ما حدث\n{need(a.what, 'what')}\n\n## السبب\n{need(a.why, 'why')}\n\n"
                f"## الإصلاح\n{need(a.fix, 'fix')}\n\n## الوقاية\n{need(a.prevent, 'prevent')}")
        path = K / folder / f"{eid}-{slugify(title)}.md"
    elif kind == "note":
        body = f"## الملاحظة\n{need(a.body, 'body')}"
        path = K / folder / f"{eid}-{slugify(title)}.md"
    elif kind == "idea":
        meta["status"] = "open"
        body = f"## الفكرة\n{need(a.body, 'body')}\n\n## الدليل\n{a.evidence or '—'}\n\n## الحالة\nopen"
        path = K / folder / f"{eid}-{slugify(title)}.md"
    else:
        category = need(a.category, "category")
        if category not in CATEGORIES:
            sys.exit(f"خطأ: الفئة يجب أن تكون واحدة من: {', '.join(CATEGORIES)}")
        meta = {"id": eid, "title": title, "author": author, "date": today(), "tags": tags,
                "category": category, "evidence": need(a.evidence, "evidence")}
        body = (f"## متى تُستخدم\n{need(a.when, 'when')}\n\n## الخطوات\n{need(a.steps, 'steps')}\n\n"
                f"## الدليل\n{a.evidence}")
        path = K / folder / category / f"{eid}-{slugify(title)}.md"
    if path.exists():
        sys.exit(f"خطأ: الملف موجود: {path}")
    write_entry(path, meta, body)
    lid = ledger_add(f"new-{kind}", eid, a.task, author, title)
    print(f"{eid} -> {path.relative_to(ROOT)} | {lid}")


def cmd_log(a):
    print(ledger_add("event", a.ref, a.task, need(a.author, "author"), need(a.summary, "summary")))


def cmd_search(a):
    hits = 0
    for kind, p, meta, _ in all_entries():
        if a.tag in (meta.get("tags") or []):
            print(f"{meta['id']}  {meta['title']}  [{kind}]")
            hits += 1
    for tid, (p, m, _) in sorted(get_tasks().items()):
        if a.tag in (m.get("tags") or []):
            print(f"{tid}  {m.get('title')}  [task/{status(m)}]")
            hits += 1
    if not hits:
        print("لا نتائج")


# ---------- أوامر المهام ----------
def cmd_task_new(a):
    author = need(a.author, "author")
    tid = need(a.id, "id")
    if not TASK_ID.match(tid):
        sys.exit(f"خطأ: المعرّف يجب أن يكون بصيغة PREFIX-NN، مثل T-011 أو M-03")
    tasks = get_tasks()
    if tid in tasks:
        sys.exit(f"خطأ: المهمة {tid} موجودة")
    deps = split_list(a.depends)
    for d in deps:
        if d not in tasks:
            sys.exit(f"خطأ: الاعتماد {d} غير موجود")
    title = need(a.title, "title")
    meta = {"id": tid, "title": title, "status": "todo", "phase": a.phase or "",
            "priority": a.priority, "depends_on": deps, "relates_to": split_list(a.relates),
            "claimed_by": "", "claimed_at": "", "lease_hours": a.lease_hours,
            "blocked_reason": "", "result": f"docs/knowledge/results/{tid}.md",
            "tags": split_list(a.tags), "created": today(), "author": author}
    body = (f"## الهدف\n{need(a.goal, 'goal')}\n\n## معيار القبول\n{need(a.acceptance, 'acceptance')}\n\n"
            f"## خارج النطاق\n{a.out_of_scope or '—'}")
    path = TASKS / f"{tid}-{slugify(title)}.md"
    save_task(path, meta, body)
    ledger_add("task-new", tid, tid, author, title)
    print(f"{tid} -> {path.relative_to(ROOT)}")


def cmd_task_list(_):
    tasks = get_tasks()
    print(f"{'المهمة':<8} {'الحالة':<12} {'أولوية':<7} {'المستلم':<16} {'ينتظر':<18} الاسم")
    for tid, (_, m, _) in sorted(tasks.items()):
        if status(m) == "done":
            continue
        waiting = ",".join(deps_unmet(m, tasks)) or "-"
        who = m.get("claimed_by") or "-"
        st = status(m) + (" (انتهى العقد)" if status(m) in ACTIVE and lease_expired(m) else "")
        print(f"{tid:<8} {st:<12} {str(m.get('priority', 3)):<7} {who:<16} {waiting:<18} {m.get('title')}")


def cmd_task_next(a):
    tasks = get_tasks()
    cands = ranked(tasks)
    if not cands:
        print("لا توجد مهمة متاحة الآن.")
        for tid, (_, m, _) in sorted(tasks.items()):
            if status(m) in ("claimed", "in_progress", "blocked"):
                print(f"- {tid} [{status(m)}] {m.get('claimed_by') or m.get('blocked_reason') or ''}")
        return
    if a.claim:
        _claim(cands[0][1], a.agent, tasks)
        print_context(cands[0][1], get_tasks())
        return
    print("المهام المتاحة مرتبة حسب الأفضلية:")
    for _, tid, prio, unlocks, linked in cands[:5]:
        print(f"- {tid} {tasks[tid][1].get('title')}  ({why(prio, unlocks, linked)})")
    print(f"\nلاستلام الأولى: python3 tools/kb.py task next --agent {a.agent or 'NAME'} --claim")
    print_context(cands[0][1], tasks)


def _claim(tid, agent, tasks):
    path, m, body = tasks[tid]
    if m.get("claimed_by") and m["claimed_by"] != agent and not lease_expired(m):
        sys.exit(f"المهمة {tid} مستلمة من {m['claimed_by']} حتى {m.get('claimed_at')} (+{m.get('lease_hours')} ساعة)")
    if status(m) == "done":
        sys.exit(f"المهمة {tid} مكتملة")
    if status(m) == "blocked":
        sys.exit(f"المهمة {tid} موقوفة: {m.get('blocked_reason')}")
    unmet = deps_unmet(m, tasks)
    if unmet:
        sys.exit(f"المهمة {tid} تنتظر: {', '.join(unmet)}")
    took_over = bool(m.get("claimed_by")) and m["claimed_by"] != agent
    update_task(tid, tasks, status="claimed", claimed_by=agent, claimed_at=stamp())
    ensure_result_template(tid, m.get("title", ""))
    ledger_add("claim", tid, tid, agent, ("استيلاء على عقد منتهٍ" if took_over else "استلام"))
    print(f"استُلمت {tid} بواسطة {agent}.")
    print("ادفعه قبل أي تعديل ليراه الآخرون. أول دفع للاستلام يفوز:")
    print(f"  git add docs/knowledge && git commit -m 'claim({tid}): {agent}' && git push")


def cmd_task_claim(a):
    tasks = get_tasks()
    tid = need(a.id, "id")
    if tid not in tasks:
        sys.exit(f"خطأ: المهمة {tid} غير موجودة")
    if not available(tasks[tid][1]):
        sys.exit(f"المهمة {tid} ليست متاحة (الحالة: {status(tasks[tid][1])})")
    _claim(tid, need(a.agent, "agent"), tasks)


def _owned(tid, agent, tasks):
    if tid not in tasks:
        sys.exit(f"خطأ: المهمة {tid} غير موجودة")
    m = tasks[tid][1]
    if m.get("claimed_by") != agent:
        sys.exit(f"المهمة {tid} ليست مستلمة منك (المستلم: {m.get('claimed_by') or 'لا أحد'})")
    return m


def cmd_task_start(a):
    tasks = get_tasks()
    m = _owned(a.id, need(a.agent, "agent"), tasks)
    if status(m) != "claimed":
        sys.exit(f"الحالة الحالية {status(m)}، والبدء يكون من claimed فقط")
    update_task(a.id, tasks, status="in_progress")
    ledger_add("start", a.id, a.id, a.agent, "بدء التنفيذ")
    print(f"{a.id} قيد التنفيذ")


def cmd_task_renew(a):
    tasks = get_tasks()
    _owned(a.id, need(a.agent, "agent"), tasks)
    update_task(a.id, tasks, claimed_at=stamp())
    print(f"جُدِّد عقد {a.id}")


def cmd_task_release(a):
    tasks = get_tasks()
    m = tasks.get(a.id, (None, {}, None))[1]
    if m.get("claimed_by") != a.agent and not lease_expired(m):
        _owned(a.id, a.agent, tasks)
    note = need(a.note, "note")
    update_task(a.id, tasks, status="todo", claimed_by="", claimed_at="")
    ensure_result_template(a.id, m.get("title", ""))
    append_to_result(a.id, f"## تسليم جزئي {stamp()} ({a.agent})", note)
    ledger_add("release", a.id, a.id, a.agent, "ترك المهمة متاحة مع تسليم جزئي")
    print(f"{a.id} متاحة للآخرين، والتسليم الجزئي محفوظ في نتيجتها")


def cmd_task_block(a):
    tasks = get_tasks()
    agent = need(a.agent, "agent")
    if a.id not in tasks:
        sys.exit(f"خطأ: المهمة {a.id} غير موجودة")
    m = tasks[a.id][1]
    if status(m) == "todo" or (status(m) in ACTIVE and lease_expired(m)):
        pass
    else:
        _owned(a.id, agent, tasks)
    update_task(a.id, tasks, status="blocked", blocked_reason=need(a.reason, "reason"),
                claimed_by="", claimed_at="")
    ledger_add("block", a.id, a.id, a.agent, a.reason)
    print(f"{a.id} موقوفة")


def cmd_task_unblock(a):
    tasks = get_tasks()
    if a.id not in tasks:
        sys.exit(f"خطأ: المهمة {a.id} غير موجودة")
    if status(tasks[a.id][1]) != "blocked":
        sys.exit(f"{a.id} ليست موقوفة")
    update_task(a.id, tasks, status="todo", blocked_reason="")
    ledger_add("unblock", a.id, a.id, need(a.author, "author"), need(a.reason, "reason"))
    print(f"{a.id} رُفع إيقافها")


def cmd_task_complete(a):
    tasks = get_tasks()
    m = _owned(a.id, need(a.agent, "agent"), tasks)
    errors = validate_result(a.id)
    if errors:
        print("لا يمكن إكمال المهمة قبل إصلاح نتيجتها:")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    update_task(a.id, tasks, status="done", done_at=stamp(), claimed_by=m.get("claimed_by", ""))
    tasks = get_tasks()
    unlocked = [t for t, (_, m2, _) in tasks.items()
                if a.id in deps_of(m2) and status(m2) == "todo" and not deps_unmet(m2, tasks)]
    if unlocked:
        append_to_result(a.id, "## المهام المفتوحة بعد هذا",
                         "\n".join(f"- {t} {tasks[t][1].get('title')}" for t in unlocked))
    ledger_add("complete", a.id, a.id, a.agent, "اكتملت" + (f"، وفُتحت: {', '.join(unlocked)}" if unlocked else ""))
    print(f"{a.id} اكتملت.")
    for t in unlocked:
        print(f"  أصبحت متاحة: {t} {tasks[t][1].get('title')}")


def cmd_task_graph(_):
    tasks = get_tasks()
    for tid, (_, m, _) in sorted(tasks.items()):
        deps = deps_of(m)
        dep_txt = f"  <- يعتمد على: {', '.join(deps)}" if deps else ""
        print(f"{tid} [{status(m)}] p{m.get('priority', 3)} {m.get('title')}{dep_txt}")


def cmd_task_board(_):
    tasks = get_tasks()
    print("# لوحة التقدم (مُولَّدة من docs/knowledge/tasks)\n")
    print("| المهمة | الاسم | الحالة | الأولوية | يعتمد على | المستلم | النتيجة |")
    print("|---|---|---|---|---|---|---|")
    for tid, (_, m, _) in sorted(tasks.items()):
        print(f"| {tid} | {m.get('title')} | {status(m)} | {m.get('priority', 3)} | "
              f"{', '.join(deps_of(m)) or '-'} | {m.get('claimed_by') or '-'} | "
              f"docs/knowledge/results/{tid}.md |")


def cmd_onboard(_):
    print("=== اقرأ بهذا الترتيب قبل أي عمل ===")
    order = ["docs/knowledge/PHILOSOPHY.md", "docs/knowledge/HORIZONS.md", "docs/ARCHITECTURE.md",
             "docs/knowledge/ONBOARDING.md", "docs/knowledge/LEDGER.md (آخر 15 سطراً)"]
    for i, step in enumerate(order, 1):
        print(f"{i}. {step}")
    tasks = get_tasks()
    counts = {}
    for _, (_, m, _) in tasks.items():
        counts[status(m)] = counts.get(status(m), 0) + 1
    kc = {k: 0 for k in KINDS}
    for k, _, _, _ in all_entries():
        kc[k] += 1
    print(f"\n=== حالة المشروع ===\nالمهام: {counts or 'لا توجد'}\n"
          f"فشل: {kc['failure']} | ملاحظات: {kc['note']} | أفكار: {kc['idea']} | مهارات: {kc['skill']} | سجل: {len(ledger_lines())}")
    cands = ranked(tasks)
    print("\n=== المتاح الآن ===")
    if not cands:
        print("لا توجد مهمة متاحة. شغّل: python3 tools/kb.py task list")
    for _, tid, prio, unlocks, linked in cands[:5]:
        print(f"- {tid} {tasks[tid][1].get('title')} ({why(prio, unlocks, linked)})")
    if cands:
        print(f"\nلاستلام الأولى: python3 tools/kb.py task next --agent NAME --claim")
        print_context(cands[0][1], tasks)
    print("\n=== آخر 10 أحداث ===")
    for l in ledger_lines()[-10:]:
        print(l)
    print("\n=== أحدث الفشل ===")
    fails = sorted([(m["id"], m["title"]) for k, _, m, _ in all_entries() if k == "failure"])[-5:]
    for fid, t in fails:
        print(f"{fid} {t}")
    print("\n=== المهارات ===")
    for k, _, m, _ in all_entries():
        if k == "skill":
            print(f"{m['id']} [{m.get('category')}] {m['title']}")
    print("\nبعد عملك: أكمل نتيجة المهمة (الدروس شرط)، ثم `task complete`، ثم `check`.")


def cmd_check(_):
    errors, warnings = [], []
    seen = {}
    for kind, p, meta, body in all_entries():
        eid = str(meta.get("id", ""))
        rel = p.relative_to(ROOT)
        for key in REQUIRED_META[kind]:
            if key not in meta or meta[key] in ("", []):
                errors.append(f"{rel}: الحقل '{key}' مفقود أو فارغ")
        if eid and not p.name.startswith(eid + "-"):
            errors.append(f"{rel}: اسم الملف يجب أن يبدأ بـ {eid}-")
        if eid in seen:
            errors.append(f"{rel}: المعرّف {eid} مكرر مع {seen[eid]}")
        seen[eid] = rel
        for h in REQUIRED_HEADINGS[kind]:
            if h not in body:
                errors.append(f"{rel}: القسم '{h}' مفقود")
        if kind == "skill" and meta.get("category") and p.parent.name != meta["category"]:
            errors.append(f"{rel}: الفئة في الملف ({meta['category']}) لا تطابق المجلد ({p.parent.name})")
    tasks = get_tasks()
    for tid, (p, m, _) in tasks.items():
        rel = p.relative_to(ROOT)
        if not TASK_ID.match(tid):
            errors.append(f"{rel}: معرّف المهمة غير صالح")
        if status(m) not in STATUSES:
            errors.append(f"{rel}: الحالة '{status(m)}' غير معروفة")
        if not m.get("title"):
            errors.append(f"{rel}: العنوان مفقود")
        try:
            if not 1 <= int(m.get("priority", 3)) <= 5:
                errors.append(f"{rel}: الأولوية يجب أن تكون بين 1 و5")
        except ValueError:
            errors.append(f"{rel}: الأولوية ليست رقماً")
        for d in deps_of(m):
            if d not in tasks:
                errors.append(f"{rel}: يعتمد على {d} غير الموجودة")
            if d == tid:
                errors.append(f"{rel}: المهمة تعتمد على نفسها")
        if status(m) in ACTIVE:
            if not m.get("claimed_by") or not parse_time(m.get("claimed_at")):
                errors.append(f"{rel}: مهمة مستلمة بلا claimed_by/claimed_at")
            elif lease_expired(m):
                warnings.append(f"{tid}: عقد الاستلام منتهٍ، يمكن لوكيل آخر أن يستلمها")
        if status(m) == "blocked" and not m.get("blocked_reason"):
            errors.append(f"{rel}: مهمة موقوفة بلا سبب")
        if status(m) == "done":
            for e in validate_result(tid):
                errors.append(f"{tid}: {e}")
        for ref in set(re.findall(r"\bF-\d{4}\b", read_result(tid) or "")):
            if not any(meta.get("id") == ref for _, _, meta, _ in all_entries()):
                errors.append(f"{tid}: نتيجتها تشير إلى {ref} غير موجود")
    cyc = cycle_in(tasks) if tasks else None
    if cyc:
        errors.append(f"دورة في الاعتماديات عند {cyc}")
    nums = [int(re.match(r"^- L-(\d{4})", l).group(1)) for l in ledger_lines()]
    if nums != list(range(1, len(nums) + 1)):
        errors.append("LEDGER.md: معرّفات السجل غير متسلسلة أو مكررة")
    if errors:
        print("فشل الفحص:")
        for e in errors:
            print(" -", e)
    for w in warnings:
        print("تنبيه:", w)
    if errors:
        sys.exit(1)
    kc = {k: 0 for k in KINDS}
    for k, _, _, _ in all_entries():
        kc[k] += 1
    print(f"OK | مهام {len(tasks)} | فشل {kc['failure']} | ملاحظات {kc['note']} | أفكار {kc['idea']} | "
          f"مهارات {kc['skill']} | سجل {len(nums)}")


def build_parser():
    ap = argparse.ArgumentParser(description="منظومة المشروع")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    sub.add_parser("onboard").set_defaults(fn=cmd_onboard)
    sub.add_parser("check").set_defaults(fn=cmd_check)

    n = sub.add_parser("new")
    n.add_argument("kind", choices=list(KINDS))
    for f in ("author", "title", "task", "tags", "what", "why", "fix", "prevent", "body",
              "category", "when", "steps", "evidence"):
        n.add_argument(f"--{f}")
    n.set_defaults(fn=cmd_new)

    lg = sub.add_parser("log")
    lg.add_argument("--author"); lg.add_argument("--task"); lg.add_argument("--summary"); lg.add_argument("--ref")
    lg.set_defaults(fn=cmd_log)

    s = sub.add_parser("search"); s.add_argument("tag"); s.set_defaults(fn=cmd_search)

    t = sub.add_parser("task")
    ts = t.add_subparsers(dest="tcmd", required=True)
    tn = ts.add_parser("new")
    tn.add_argument("--id", required=True); tn.add_argument("--title", required=True)
    tn.add_argument("--goal", required=True); tn.add_argument("--acceptance", required=True)
    tn.add_argument("--out-of-scope", dest="out_of_scope"); tn.add_argument("--phase")
    tn.add_argument("--priority", type=int, default=3); tn.add_argument("--depends", default="")
    tn.add_argument("--relates", default=""); tn.add_argument("--tags", default="")
    tn.add_argument("--lease-hours", dest="lease_hours", type=int, default=24)
    tn.add_argument("--author", required=True)
    tn.set_defaults(fn=cmd_task_new)
    ts.add_parser("list").set_defaults(fn=cmd_task_list)
    nx = ts.add_parser("next"); nx.add_argument("--agent"); nx.add_argument("--claim", action="store_true")
    nx.set_defaults(fn=cmd_task_next)
    for name, fn in (("claim", cmd_task_claim), ("start", cmd_task_start), ("renew", cmd_task_renew),
                     ("complete", cmd_task_complete)):
        p = ts.add_parser(name); p.add_argument("id"); p.add_argument("--agent", required=True)
        p.set_defaults(fn=fn)
    rl = ts.add_parser("release"); rl.add_argument("id"); rl.add_argument("--agent", required=True)
    rl.add_argument("--note", required=True); rl.set_defaults(fn=cmd_task_release)
    bl = ts.add_parser("block"); bl.add_argument("id"); bl.add_argument("--agent", required=True)
    bl.add_argument("--reason", required=True); bl.set_defaults(fn=cmd_task_block)
    ub = ts.add_parser("unblock"); ub.add_argument("id"); ub.add_argument("--author", required=True)
    ub.add_argument("--reason", required=True); ub.set_defaults(fn=cmd_task_unblock)
    ts.add_parser("graph").set_defaults(fn=cmd_task_graph)
    ts.add_parser("board").set_defaults(fn=cmd_task_board)
    return ap


def main():
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    a = build_parser().parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
