"""Meeting notes (MOM) built only from the transcript, with citations, checked twice.

Two levels:

DETAILED notes, topic by topic, written from the transcript:
1. Draft: the model writes notes in English. Every point must cite transcript
   line ids and copy a short quote from those lines.
2. Mechanical check (no AI): cited lines must exist and the quote must really
   appear in them; per-person points must cite that person's own lines.
   Points that fail are removed.
3. AI check: a second, separate pass reads each point next to the lines it
   cites and judges whether they really support it. Unsupported points are
   removed; partly supported points are kept but marked "needs review".
Removed points are kept in a list so the reviewer can see and restore them.

QUICK SUMMARY, written only from the checked detailed notes (never from the
transcript, so it cannot add anything new):
- ALL decisions, action items and open questions are shown in the summary by
  the app itself (not chosen by the AI), so nothing important is left out.
- The AI writes a short overview and a one-line gist per topic. Each line must
  name the detailed points it is based on, and is fact-checked against them.
  Every topic appears; if the AI misses one, its title is shown on its own.
"""
import re
from difflib import SequenceMatcher
from typing import Callable, Literal

from pydantic import BaseModel

from .llm import generate_json

KINDS = ("discussion", "decisions", "action_items", "open_questions", "per_person")


def fmt_time(sec: float) -> str:
    sec = int(sec)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def display_speaker(u: dict) -> str:
    return u.get("speaker") or "Unknown"


def pause_line(p: dict) -> str:
    length = f" for {round(p['seconds'] / 60)} min" if p.get("seconds") else ""
    return f"[PAUSE at {fmt_time(p['at'])}: recording was paused{length}; this part was off the record]"


def transcript_text(utterances: list[dict], pauses: list[dict] | None = None) -> str:
    lines = []
    todo = sorted(pauses or [], key=lambda p: p["at"])
    for u in utterances:
        while todo and todo[0]["at"] <= u["start"]:
            lines.append(pause_line(todo.pop(0)))
        flag = " | UNCLEAR" if u.get("unclear") else ""
        lines.append(f"[{u['id']} | {fmt_time(u['start'])} | {display_speaker(u)}{flag}] {u['text']}")
    lines += [pause_line(p) for p in todo]
    return "\n".join(lines)


# ================================================================ detailed: draft

class Evidence(BaseModel):
    id: str
    quote: str


class Point(BaseModel):
    text: str
    evidence: list[Evidence]


class Action(BaseModel):
    task: str
    owner: str
    deadline: str
    evidence: list[Evidence]


class Topic(BaseModel):
    title: str
    discussion: list[Point]
    decisions: list[Point]
    action_items: list[Action]
    open_questions: list[Point]


class PersonNotes(BaseModel):
    person: str
    contributions: list[Point]


class Draft(BaseModel):
    topics: list[Topic]
    per_person: list[PersonNotes]


DRAFT_SYSTEM = """You write DETAILED minutes of meeting (MOM) from a transcript. People spoke English and Urdu (written in Roman Urdu), often mixed in one sentence.

Each transcript line looks like: [line_id | time | speaker] text
A speaker ending in "?" means the speaker's identity is uncertain. "Speaker N" means unidentified.
Lines marked UNCLEAR were hard to hear: never base a point only on UNCLEAR lines.
[PAUSE ...] lines mark parts that were deliberately OFF THE RECORD. Nothing is known about them: never guess what was said, and do not treat what was said before and after a pause as one continuous exchange (e.g. a question before a pause and an answer after it).

STRUCTURE:
- Split the meeting into topics, in the order they were discussed. Give each topic a short title.
- For each topic:
  - discussion: what was said, in detail. Say WHO said what ("Ali proposed…", "Sara was concerned that…"). Include reasons, concerns, alternatives, numbers, dates and names that were mentioned.
  - decisions: only things people actually agreed on.
  - action_items: tasks someone agreed to do or was assigned.
  - open_questions: questions or issues left unresolved.
- per_person: for each speaker, their main points/proposals/concerns, citing only THEIR OWN lines.

ACCURACY RULES (most important):
- Use ONLY what is said in the transcript. No outside knowledge, no assumptions, no filling gaps.
- Every point MUST cite the line id(s) it comes from, and for each cited line a quote copied EXACTLY (word for word, in the original Roman Urdu/English) from that line. Quotes are short: 3 to 15 words.
- If something is ambiguous, say so ("unclear whether…") rather than choosing an interpretation.
- A suggestion nobody confirmed is not a decision.
- Action items: owner is the person who agreed to do it or was clearly assigned it; "Unassigned" if not clear. Deadline only if explicitly said, otherwise "Not stated".
- Write in clear, plain English. Translate the meaning faithfully; do not add detail.
- Empty lists are fine. Do not invent topics."""


def draft_notes(utterances: list[dict], title: str, on_wait: Callable[[str], None] | None = None,
                pauses: list[dict] | None = None) -> dict:
    prompt = f"Meeting title: {title}\n\nTRANSCRIPT:\n{transcript_text(utterances, pauses)}"
    return generate_json(prompt, Draft, DRAFT_SYSTEM, on_wait=on_wait)


# ================================================================ detailed: mechanical check

def _norm(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def quote_found(quote: str, text: str, min_ratio: float = 0.85) -> bool:
    q, t = _norm(quote), _norm(text)
    if not q:
        return False
    if q in t:
        return True
    blocks = SequenceMatcher(None, q, t, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks) / len(q) >= min_ratio


def _check_evidence(evidence: list[dict], by_id: dict, only_speaker: str | None = None):
    good, problems = [], []
    for ev in evidence or []:
        u = by_id.get(ev.get("id", "").strip())
        if not u:
            problems.append(f"cited line {ev.get('id')} does not exist")
            continue
        if not quote_found(ev.get("quote", ""), u["text"]):
            problems.append(f"quote not found in {u['id']}")
            continue
        if only_speaker and display_speaker(u) != only_speaker:
            problems.append(f"{u['id']} was said by {display_speaker(u)}, not {only_speaker}")
            continue
        good.append({"id": u["id"], "quote": ev["quote"].strip(), "start": u["start"],
                     "speaker": display_speaker(u), "unclear": bool(u.get("unclear"))})
    return good, problems


def empty_notes() -> dict:
    return {"topics": [], "sections": {k: [] for k in KINDS}, "removed": [],
            "quick": {"overview": [], "gists": {}, "removed": []}}


def check_draft(draft: dict, utterances: list[dict], names: list[str]) -> dict:
    by_id = {u["id"]: u for u in utterances}
    speakers = {display_speaker(u) for u in utterances}
    known = speakers | set(names) | {n.rstrip("?") for n in speakers}
    notes = empty_notes()
    sections, removed = notes["sections"], notes["removed"]
    counter = {"n": 0}
    prefix = {"discussion": "p", "decisions": "d", "action_items": "a", "open_questions": "q", "per_person": "m"}

    def make(kind, text, evidence, only_speaker=None, **extra):
        good, problems = _check_evidence(evidence, by_id, only_speaker)
        counter["n"] += 1
        item = {"id": f"{prefix[kind]}{counter['n']}", "kind": kind, "text": (text or "").strip(),
                "evidence": good, "status": "verified", "review_note": "", **extra}
        if not good:
            item["removed_reason"] = "; ".join(problems) or "no evidence cited"
            removed.append(item)
            return None
        if all(e["unclear"] for e in good):
            item["status"] = "needs_review"
            item["review_note"] = "Based only on hard-to-hear audio."
        elif problems:
            item["status"] = "needs_review"
            item["review_note"] = "Some citations were invalid: " + "; ".join(problems)
        return item

    for ti, topic in enumerate(draft.get("topics", []), 1):
        tid = f"t{ti}"
        notes["topics"].append({"id": tid, "title": (topic.get("title") or f"Topic {ti}").strip()})
        for kind in ("discussion", "decisions", "open_questions"):
            for p in topic.get(kind, []):
                it = make(kind, p.get("text"), p.get("evidence"), topic=tid)
                if it:
                    sections[kind].append(it)
        for a in topic.get("action_items", []):
            owner = (a.get("owner") or "Unassigned").strip()
            it = make("action_items", a.get("task"), a.get("evidence"), topic=tid,
                      owner=owner, deadline=(a.get("deadline") or "Not stated").strip())
            if it:
                if owner != "Unassigned" and owner not in known:
                    it["status"] = "needs_review"
                    it["review_note"] = (it["review_note"] + " " if it["review_note"] else "") + \
                        f"Owner '{owner}' is not a known speaker."
                sections["action_items"].append(it)

    for person in draft.get("per_person", []):
        name = (person.get("person") or "").strip()
        if name not in speakers:
            continue
        for p in person.get("contributions", []):
            it = make("per_person", p.get("text"), p.get("evidence"), only_speaker=name, person=name)
            if it:
                sections["per_person"].append(it)
    return notes


# ================================================================ detailed: AI check

class Verdict(BaseModel):
    item_id: str
    verdict: Literal["supported", "partial", "unsupported"]
    reason: str


VERIFY_SYSTEM = """You are a strict fact-checker for meeting minutes. People spoke English and Urdu (Roman Urdu).
For each point you get the transcript lines it cites, with neighbouring lines for context.
Judge ONLY whether those lines support the point:
- "supported": every part of the point (including who said it, owner and deadline for tasks) is clearly stated or agreed in the lines.
- "partial": the gist is there but some detail is added, overstated, attributed to the wrong person, or not quite what was said.
- "unsupported": the lines do not say this, or it misrepresents them (e.g. a suggestion presented as a decision).
Give a one-sentence reason. Return one verdict per item id."""


def _claim(it: dict) -> str:
    if it["kind"] == "action_items":
        return f"TASK: {it['text']} | OWNER: {it['owner']} | DEADLINE: {it['deadline']}"
    if it["kind"] == "per_person":
        return f"{it['person']}: {it['text']}"
    if it["kind"] == "decisions":
        return f"DECISION: {it['text']}"
    return it["text"]


def _apply_verdicts(items: list[dict], verdicts: dict, removed: list) -> list[dict]:
    kept = []
    for it in items:
        v = verdicts.get(it["id"])
        if v is None:
            it["status"] = "needs_review"
            it["review_note"] = (it["review_note"] + " " if it["review_note"] else "") + "Not fact-checked."
            kept.append(it)
        elif v["verdict"] == "unsupported":
            it["removed_reason"] = "Fact-check: " + v.get("reason", "")
            removed.append(it)
        else:
            if v["verdict"] == "partial":
                it["status"] = "needs_review"
                it["review_note"] = (it["review_note"] + " " if it["review_note"] else "") + \
                    "Fact-check: " + v.get("reason", "")
            kept.append(it)
    return kept


def verify(notes: dict, utterances: list[dict], on_wait: Callable[[str], None] | None = None) -> dict:
    index = {u["id"]: i for i, u in enumerate(utterances)}
    items = [it for sec in notes["sections"].values() for it in sec]
    if not items:
        return notes
    blocks = []
    for it in items:
        ctx_idx = set()
        for ev in it["evidence"]:
            i = index[ev["id"]]
            ctx_idx.update(range(max(0, i - 2), min(len(utterances), i + 3)))
        ctx = transcript_text([utterances[i] for i in sorted(ctx_idx)])
        cited = ", ".join(e["id"] for e in it["evidence"])
        blocks.append(f"### item_id: {it['id']}\nPOINT: {_claim(it)}\nCITED LINES: {cited}\nLINES:\n{ctx}")

    verdicts = {}
    for i in range(0, len(blocks), 25):
        out = generate_json("\n\n".join(blocks[i:i + 25]), list[Verdict], VERIFY_SYSTEM, on_wait=on_wait)
        for v in out:
            if isinstance(v, dict):
                verdicts[v.get("item_id")] = v
    for kind in KINDS:
        notes["sections"][kind] = _apply_verdicts(notes["sections"][kind], verdicts, notes["removed"])
    return notes


# ================================================================ quick summary

class OverviewPoint(BaseModel):
    text: str
    sources: list[str]


class Gist(BaseModel):
    topic_id: str
    gist: str
    sources: list[str]


class Quick(BaseModel):
    overview: list[OverviewPoint]
    gists: list[Gist]


QUICK_SYSTEM = """You write the QUICK SUMMARY of a meeting, using ONLY the already fact-checked detailed notes given to you (never add anything that is not in them).

Write:
- overview: 3 to 6 short bullets covering the most important outcomes and themes of the whole meeting. Busy readers should understand what happened from these alone.
- gists: for EVERY topic id listed, exactly one short sentence (max ~25 words) capturing what was discussed/concluded in that topic.

Rules:
- Every bullet and gist must list in "sources" the ids of the detailed points (like p3, d5, a7, q2) it is based on.
- Only state what those source points say. Keep names, numbers and dates exactly as in the sources.
- Do not list decisions/action items one by one in the overview (they are shown separately in full); summarise instead.
- Plain, clear English."""


QUICK_VERIFY_SYSTEM = """You are a strict fact-checker. Each summary line below comes with the detailed meeting-note points it claims to be based on.
- "supported": everything in the summary line is stated in its source points.
- "partial": mostly right, but something is added, overstated or changed (names, numbers, dates, certainty).
- "unsupported": the source points do not say this.
Give a one-sentence reason. Return one verdict per item id."""


def _detail_items(notes: dict) -> dict[str, dict]:
    return {it["id"]: it for k in ("discussion", "decisions", "action_items", "open_questions")
            for it in notes["sections"][k]}


def _detail_line(it: dict) -> str:
    return f"[{it['id']}] {_claim(it)}"


def build_quick(notes: dict, on_wait: Callable[[str], None] | None = None) -> dict:
    """(Re)build the quick summary from the detailed notes as they are now."""
    items = _detail_items(notes)
    quick = {"overview": [], "gists": {}, "removed": []}
    if not items:
        notes["quick"] = quick
        return notes
    parts = []
    for t in notes["topics"]:
        lines = [_detail_line(it) for it in items.values() if it.get("topic") == t["id"]]
        if lines:
            parts.append(f"## {t['id']}: {t['title']}\n" + "\n".join(lines))
    other = [_detail_line(it) for it in items.values() if not it.get("topic")]
    if other:
        parts.append("## (no topic)\n" + "\n".join(other))
    draft = generate_json("DETAILED NOTES:\n\n" + "\n\n".join(parts), Quick, QUICK_SYSTEM, on_wait=on_wait)

    # mechanical check: sources must be real detailed points
    candidates = []
    for n, o in enumerate(draft.get("overview", []), 1):
        src = [s for s in o.get("sources", []) if s in items]
        entry = {"id": f"o{n}", "text": (o.get("text") or "").strip(), "sources": src,
                 "status": "verified", "review_note": ""}
        if not src:
            entry["removed_reason"] = "did not name any real detailed point as its source"
            quick["removed"].append(entry)
        else:
            candidates.append(("overview", entry))
    topic_ids = {t["id"] for t in notes["topics"]}
    for g in draft.get("gists", []):
        tid = g.get("topic_id")
        src = [s for s in g.get("sources", []) if s in items and items[s].get("topic") == tid]
        if tid not in topic_ids or tid in quick["gists"]:
            continue
        entry = {"id": f"g_{tid}", "topic": tid, "text": (g.get("gist") or "").strip(), "sources": src,
                 "status": "verified", "review_note": ""}
        if not src:
            entry["removed_reason"] = "did not name any detailed point of this topic as its source"
            quick["removed"].append(entry)
        else:
            candidates.append(("gist", entry))

    # AI check against the source points
    if candidates:
        blocks = [f"### item_id: {e['id']}\nSUMMARY LINE: {e['text']}\nSOURCE POINTS:\n" +
                  "\n".join(_detail_line(items[s]) for s in e["sources"]) for _, e in candidates]
        verdicts = {}
        for i in range(0, len(blocks), 30):
            out = generate_json("\n\n".join(blocks[i:i + 30]), list[Verdict], QUICK_VERIFY_SYSTEM, on_wait=on_wait)
            for v in out:
                if isinstance(v, dict):
                    verdicts[v.get("item_id")] = v
        for where, e in candidates:
            v = verdicts.get(e["id"])
            if v is None:
                e["status"], e["review_note"] = "needs_review", "Not fact-checked."
            elif v["verdict"] == "unsupported":
                e["removed_reason"] = "Fact-check: " + v.get("reason", "")
                quick["removed"].append(e)
                continue
            elif v["verdict"] == "partial":
                e["status"], e["review_note"] = "needs_review", "Fact-check: " + v.get("reason", "")
            if where == "overview":
                quick["overview"].append(e)
            else:
                quick["gists"][e["topic"]] = e
    notes["quick"] = quick
    return notes


# ================================================================ entry point

def build_notes(utterances: list[dict], title: str, names: list[str],
                on_stage: Callable[[str], None] | None = None, pauses: list[dict] | None = None) -> dict:
    usable = [u for u in utterances if u.get("text", "").strip()]
    if not usable:
        notes = empty_notes()
        notes["empty"] = True
        return notes
    if on_stage:
        on_stage("Writing detailed notes")
    draft = draft_notes(usable, title, on_wait=on_stage, pauses=pauses)
    notes = check_draft(draft, usable, names)
    if on_stage:
        on_stage("Fact-checking detailed notes against the transcript")
    notes = verify(notes, usable, on_wait=on_stage)
    if on_stage:
        on_stage("Writing the quick summary")
    return build_quick(notes, on_wait=on_stage)
