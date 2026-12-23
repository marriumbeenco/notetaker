"""Readable exports of a meeting: Markdown notes and a plain-text transcript."""
from .notes import fmt_time


def render_markdown(meta: dict, notes: dict, tr: dict, kind: str = "detailed") -> str:
    """kind: "summary" (quick, one page) or "detailed" (full record with quotes)."""
    present = sorted({u["speaker"] for u in tr["utterances"]})
    label = "Quick summary" if kind == "summary" else "Detailed minutes"
    lines = [f"# {meta['title']}: {label}", "", f"**Date:** {meta.get('created', '')[:16]}  ",
             f"**Length:** {fmt_time(meta.get('duration') or 0)}  ",
             f"**Speakers:** {', '.join(present)}  ",
             f"**Status:** {'Approved' if meta.get('approved') else 'Draft (not yet reviewed)'}  ",
             pauses_note(tr), ""]

    def cite(it):
        return "; ".join(f"{e['speaker']} {fmt_time(e['start'])}: \"{e['quote']}\"" for e in it["evidence"])

    def flag(it):
        return " ⚠ *needs review*" if it.get("status") == "needs_review" else ""

    s = notes["sections"]
    topics = notes.get("topics", [])
    quick = notes.get("quick") or {"overview": [], "gists": {}}

    def actions_table(items):
        if not items:
            return ["None.", ""]
        out = ["| Who | What | Deadline |", "|---|---|---|"]
        out += [f"| {it['owner']} | {it['text']}{flag(it)} | {it['deadline']} |" for it in items]
        return out + [""]

    if kind == "summary":
        lines.append("## Overview")
        lines += [f"- {o['text']}{flag(o)}" for o in quick["overview"]] or ["- (no overview)"]
        lines += ["", "## Topics discussed"]
        for t in topics:
            g = quick["gists"].get(t["id"])
            lines.append(f"- **{t['title']}**" + (f": {g['text']}{flag(g)}" if g else ""))
        lines += ["", "## Decisions"]
        lines += [f"- {it['text']}{flag(it)}" for it in s["decisions"]] or ["- None"]
        lines += ["", "## Action items"] + actions_table(s["action_items"])
        lines += ["## Open questions"]
        lines += [f"- {it['text']}{flag(it)}" for it in s["open_questions"]] or ["- None"]
        return "\n".join(lines)

    for t in topics + [{"id": None, "title": "Other"}]:
        mine = {k: [it for it in s[k] if it.get("topic") == t["id"]]
                for k in ("discussion", "decisions", "action_items", "open_questions")}
        if not any(mine.values()):
            continue
        lines.append(f"## {t['title']}")
        if mine["discussion"]:
            lines.append("**Discussion**")
            lines += [f"- {it['text']}{flag(it)}  \n  *({cite(it)})*" for it in mine["discussion"]]
        if mine["decisions"]:
            lines.append("\n**Decisions**")
            lines += [f"- {it['text']}{flag(it)}  \n  *({cite(it)})*" for it in mine["decisions"]]
        if mine["action_items"]:
            lines.append("\n**Action items**")
            lines += [f"- **{it['owner']}**: {it['text']} (deadline: {it['deadline']}){flag(it)}  \n  *({cite(it)})*"
                      for it in mine["action_items"]]
        if mine["open_questions"]:
            lines.append("\n**Open questions**")
            lines += [f"- {it['text']}{flag(it)}  \n  *({cite(it)})*" for it in mine["open_questions"]]
        lines.append("")
    lines += ["## All action items"] + actions_table(s["action_items"])
    lines.append("## By person")
    people = sorted({it["person"] for it in s["per_person"]} | {it["owner"] for it in s["action_items"]})
    for p in people:
        lines.append(f"### {p}")
        lines += [f"- {it['text']}{flag(it)}  \n  *({cite(it)})*" for it in s["per_person"] if it["person"] == p]
        lines += [f"- **Action:** {it['text']} (deadline: {it['deadline']})"
                  for it in s["action_items"] if it["owner"] == p]
        lines.append("")
    return "\n".join(lines)


def _pause_text(p: dict) -> str:
    length = f" for {max(1, round(p['seconds'] / 60))} min" if p.get("seconds") else ""
    return f"[{fmt_time(p['at'])}] --- Recording paused (off the record){length} ---"


def pauses_note(tr: dict) -> str:
    pauses = tr.get("pauses") or []
    if not pauses:
        return ""
    total = sum(p.get("seconds") or 0 for p in pauses)
    return (f"**Off the record:** recording was paused {len(pauses)} time{'s' if len(pauses) > 1 else ''}"
            f" ({max(1, round(total / 60))} min in total); those parts are not in these notes.  ")


def render_transcript(meta: dict, tr: dict) -> str:
    lines = [f"{meta['title']}: transcript", f"Date: {meta.get('created', '')[:16]}", ""]
    todo = sorted(tr.get("pauses") or [], key=lambda p: p["at"])
    for u in tr.get("utterances", []):
        while todo and todo[0]["at"] <= u["start"]:
            lines.append(_pause_text(todo.pop(0)))
        flag = f"  [check: {u['check']}]" if u.get("check") else "  [unclear audio]" if u.get("unclear") else ""
        lines.append(f"[{fmt_time(u['start'])}] {u.get('speaker', '?')}: {u['text']}{flag}")
    lines += [_pause_text(p) for p in todo]
    return "\n".join(lines) + "\n"
