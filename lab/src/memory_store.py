from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import re

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}


def estimate_tokens(text: str) -> int:
    """TODO CP1: implement a simple token estimator.

    Example idea:
    - Strip whitespace
    - Return 0 for empty text
    - Approximate tokens from character count, e.g. len(text) / 4
    """

    return (len(normalize_text(text)) + 3) // 4


@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`.

    TODO CP1:
    - Map each user id to one markdown file
    - Support read / write / edit operations
    - Optionally expose helpers like `facts()` or `upsert_fact()`
    """

    root_dir: Path

    def __post_init__(self):
        self.root_dir = Path(self.root_dir)

    def path_for(self, user_id: str) -> Path:
        # TODO CP1: slugify or sanitize the user id before building the file path.
        if not isinstance(user_id, str):
            raise ValueError(f"Unsafe user_id: {user_id!r}")
        raw = user_id.strip()
        if not raw or ".." in raw or any(c in raw for c in "/\\:\x00") or Path(raw).drive:
            raise ValueError(f"Unsafe user_id: {user_id!r}")
        folder = raw
        if (not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", raw)
                or "__h_" in raw or Path(raw).is_reserved()):
            slug = re.sub(r"[^a-z0-9_-]+", "_", raw.lower()).strip("_")[:32] or "user"
            folder = slug + "__h_" + hashlib.sha256(raw.encode()).hexdigest()[:10]
        target = self.root_dir / folder / "User.md"
        if not target.resolve().is_relative_to(self.root_dir.resolve()):
            raise ValueError("Path escapes root_dir")
        return target

    def read_text(self, user_id: str) -> str:
        # TODO CP1: return file content or an empty default markdown profile.
        path = self.path_for(user_id)
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def write_text(self, user_id: str, content: str) -> Path:
        # TODO CP1: write markdown to disk and return the file path.
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="")
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        # TODO CP1: replace one occurrence inside User.md and return whether it changed.
        current = self.read_text(user_id)
        if not search_text or search_text not in current:
            return False
        self.write_text(user_id, current.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        # TODO CP1: return the current file size in bytes.
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0


def extract_profile_updates(message: str, min_confidence: float = 0.7) -> dict[str, str]:
    """TODO CP1: convert raw user text into stable profile facts.

    Field cần nhớ: xem `PROFILE_FIELDS` ở đầu file.

    Không cần viết regex cho mọi cách nói. Hai hướng đều hợp lệ:
    - đơn giản: giữ các câu khẳng định ổn định (bỏ câu hỏi) làm "ghi chú", recall bằng từ khoá
    - có cấu trúc (bonus): tách thành field theo `PROFILE_FIELDS`

    Có thể dùng helper cho sẵn trong `vi_text.py`: `normalize_text()`, `split_sentences()`,
    `find_known_locations()`.

    Pseudocode:
    1. Tách câu, bỏ câu hỏi.
    2. Lấy fact từ câu khẳng định; cẩn thận với đính chính ("không còn...", "giờ chuyển sang...")
       và nhiễu ("chỉ là câu đùa", "chỉ là nơi đi họp").
    3. Return only the facts that are confidently present in the message.
    """

    return {k: v for k, (v, score) in extract_profile_updates_scored(message).items()
            if score >= min_confidence}


_QUESTION = re.compile(
    r"\?|\b(?:nhắc lại (?:giúp|cho|xem|thông tin|hồ sơ)|hãy nhắc|cho mình biết|tóm tắt ngắn về mình|"
    r"nếu bạn nhắc|nhắc lại style)\b|(?:phải không|đúng không|không nhỉ|không ạ|chứ nhỉ|hả bạn)[.!]?$|"
    r"(?:tên gì|tên mình là gì|ở đâu|nghề gì|nuôi con gì|yêu thích(?: của mình)? là gì|"
    r"mình có sống ở|bạn có biết|nhắc lại tên|thử nhớ lại|mô tả ngắn gọn mình là ai)", re.I)
_CLAUSES = re.compile(
    r"\s+(?:chứ không|nhưng đó|nhưng thực ra|nhưng|chứ|dù trước đó|mặc dù|dù|tuy nhiên)\s+"
    r"|;\s*|,\s*(?=(?:mình|tôi|giờ|hiện|nghề|nơi ở|tên|còn|không|đừng|style|món|đồ uống|"
    r"thú cưng|hãy trả lời)\b)", re.I)
_NOISE = re.compile(
    r"câu đùa|nói đùa|đùa với|chỉ đùa|đùa thôi|giả sử|không còn|không phải|không sống|"
    r"không ở|chưa chuyển|đừng nói|đừng lấy|không đổi|lúc đầu mình nói|trước đây|trước đó|"
    r"hồi trước|thông tin cũ|ví dụ cũ|rất giống case|đi họp|bay ra họp|chỉ là nơi|công tác|"
    r"đi du lịch|ghé thăm", re.I)
_ROLES = re.compile(
    r"engineer|developer|scientist|manager|designer|architect|analyst|researcher|intern|lead|"
    r"consultant|devops|mlops|backend|frontend|fullstack|\bqa\b|tester|kỹ sư|lập trình viên|"
    r"giảng viên|giáo viên|bác sĩ|chuyên viên|nhà nghiên cứu|kiến trúc sư|quản lý", re.I)
_FRAMES = {
    "name": r"(?<!giúp )(?<!cho )(?<!hỏi )\b(?:mình|tôi|em|anh|chị) tên(?: là)? |(?:thứ nhất, )?tên mình là ",
    "favorite_food": r"món(?: ăn)? yêu thích(?: của mình)? là |thích ăn |món ruột là ",
    "favorite_drink": r"đồ uống yêu thích(?: của mình)? là |vẫn uống |thích uống |hay uống ",
    "pet": r"(?:mình|tôi|nhà mình) nuôi (?:một )?(?:(?:bé|con|chú|em) )?|thú cưng(?: của mình)? là ",
    "response_style": r"(?:muốn bạn trả lời|hãy trả lời|muốn style trả lời|style trả lời"
                      r"(?: cũng vẫn giữ nguyên)?\s*:|muốn câu trả lời(?: theo dạng)?) ",
    "profession": r"nghề(?: nghiệp)?(?: hiện tại)?(?: của mình)?(?: thì)?(?: vẫn)? là |làm nghề ",
}
_RESIDENCE = re.compile(
    r"(?:sống ở|đang ở|hiện ở|mình ở|tôi ở|vẫn ở|làm việc ở|chuyển sang ở|chuyển đến|"
    r"nơi ở hiện tại là|nơi ở đã cập nhật(?: là)?)\s+", re.I)


def _clause_facts(clause):
    for key, pattern in _FRAMES.items():
        match = re.search(pattern, clause, re.I)
        if match:
            value = clause[match.end():]
            if key != "response_style":
                value = re.split(r"[,;!]|\s+và (?:đang|mình|tôi)\b", value, flags=re.I)[0]
            value = re.split(r"\s+(?:khi (?:giải thích|nói về|có thể)|như cũ|mỗi ngày|buổi sáng|"
                             r"cho |tại |nhé\b|nha\b|ạ$)", value, flags=re.I)[0].strip(" .,;!")
            if value and value.casefold() not in {"gì", "ai", "nào"} and not (
                key == "name" and value.casefold().startswith(("và ", "hay ", "hoặc ", "của "))
            ):
                yield key, value
    place = _RESIDENCE.search(clause)
    if place:
        target = clause[place.end():]
        target = re.sub(r"^từ .+? sang ", "", target, flags=re.I)
        known = find_known_locations(target)
        proper = re.match(r"[A-ZÀ-ỸĐ][\w.-]*(?: [A-ZÀ-ỸĐ][\w.-]*){0,3}", target)
        if known and known[0][1] == 0:
            yield "location", known[0][0]
        elif proper:
            yield "location", proper[0].rstrip(".")
    job = re.search(r"(?:đang làm|mình làm|tôi làm|giờ chuyển sang(?: làm)?|chuyển sang làm) (.+)", clause, re.I)
    if job:
        role = re.split(r"[,;]|\s+(?:cho|tại|ở|nhé|nha)\b", job[1], flags=re.I)[0]
        if _ROLES.search(role):
            yield "profession", role
    interests = re.search(r"(?:mình|tôi) (?:(?:vẫn|đang|còn) )?(?:thích|quan tâm(?: nhiều)?"
                          r" (?:đến|tới)|đam mê) (.+)", clause, re.I)
    if interests and not interests[1].strip().casefold().startswith((
        "ăn ", "uống ", "câu trả lời", "các câu trả lời", "cách ", "style ",
        "tin này", "kiểu ", "markdown", "so sánh", "những ",
    )):
        items = []
        for item in re.split(r",\s*| và ", interests[1]):
            item = item.removeprefix("và ").strip()
            if item.casefold().startswith(("ăn ", "uống ", "câu trả lời", "các câu trả lời", "cách ", "style ",
                                           "tin này", "kiểu ", "markdown", "so sánh")):
                continue
            if item.casefold().startswith(("cà phê ", "trà ", "nước ép ")):
                yield "favorite_drink", item
            elif item:
                items.append(item)
        if items:
            yield "interests", ", ".join(items)


def extract_profile_updates_scored(message: str) -> dict[str, tuple[str, float]]:
    updates = {}
    for sentence in split_sentences(message):
        if _QUESTION.search(sentence):
            continue
        for clause in _CLAUSES.split(sentence.rstrip(".!")):
            if _NOISE.search(clause):
                continue
            score = 0.9
            if re.search(r"có thể|chắc là|hình như|biết đâu|đang phân vân|chưa chắc|dự định thử", clause, re.I):
                score = 0.45
            elif re.search(r"đính chính|giờ|hiện tại|chuyển sang|thực ra", clause, re.I):
                score = 0.95
            for key, value in _clause_facts(clause):
                updates[key] = value, score
    return updates


def merge_value(key, old, new):
    if key == "interests":
        items = {}
        for item in (old + ", " + new).split(", "):
            if item:
                items.setdefault(item.casefold(), item)
        return ", ".join(list(items.values())[:6])
    if key == "response_style" and old:
        old_traits = [t.strip() for t in old.split(", ") if t.strip()]
        new_traits = [t.strip() for t in new.split(", ") if t.strip()]
        if re.search(r"\b(?:dài|chi tiết|đầy đủ|lan man)\b", new, re.I):
            old_traits = [t for t in old_traits if not re.search(r"\b(?:ngắn|gọn)\b", t, re.I)]
        elif re.search(r"\b(?:ngắn|gọn)\b", new, re.I):
            old_traits = [t for t in old_traits if not re.search(r"\b(?:dài|chi tiết|đầy đủ|lan man)\b", t, re.I)]
        if re.search(r"\bđoạn văn\b", new, re.I):
            old_traits = [t for t in old_traits if "bullet" not in t.casefold()]
        merged = {}
        for trait in old_traits + new_traits:
            merged.setdefault(trait.casefold(), trait)
        return ", ".join(list(merged.values())[:4])
    return new


def parse_profile_markdown(text):
    facts, extra_lines = {}, []
    for line in text.splitlines():
        match = re.fullmatch(r"- \*\*.+?\*\* \((\w+)\): (.+?)(?: <!-- turn=(\d+);count=(\d+);conf=([\d.]+) -->)?", line)
        if match and match[1] in PROFILE_FIELDS:
            facts[match[1]] = dict(value=match[2], turn=int(match[3] or 0),
                                   count=int(match[4] or 1), conf=float(match[5] or 0.9))
        elif line != "# User Profile":
            extra_lines.append(line)
    return facts, extra_lines


def render_profile_markdown(facts, extra_lines):
    lines = ["# User Profile"]
    for key, label in PROFILE_FIELDS.items():
        if key in facts:
            fact = facts[key]
            lines.append(f"- **{label}** ({key}): {fact['value']} <!-- turn={fact['turn']};"
                         f"count={fact['count']};conf={fact['conf']} -->")
    return "\n".join(lines + extra_lines) + "\n"


def prune_decayed_facts(store, user_id, meta, current_turn, ttl_turns, min_reinforcements=2):
    if ttl_turns is None:
        return []
    facts, extra = parse_profile_markdown(store.read_text(user_id))
    expired = [key for key, fact in meta.items() if key in facts and key != "name"
               and current_turn - fact["turn"] > ttl_turns and fact["count"] < min_reinforcements]
    if expired:
        for key in expired:
            del facts[key]
        store.write_text(user_id, render_profile_markdown(facts, extra))
    return expired


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """TODO CP1: create a compact summary of older messages.

    This can be heuristic text concatenation first.
    Later, you can replace it with an LLM-based summary if desired.
    """

    facts = {}
    snippets = []
    labels = {label: key for key, label in PROFILE_FIELDS.items()}
    for message in messages:
        content = message["content"]
        if message["role"] == "system":
            for line in content.splitlines():
                if line.startswith("Facts: "):
                    for pair in line.removeprefix("Facts: ").split(" | "):
                        label, _, value = pair.partition(": ")
                        if label in labels:
                            facts[labels[label]] = value
                elif line.startswith("- "):
                    snippets.append(line[2:])
        elif message["role"] == "user":
            for key, value in extract_profile_updates(content).items():
                facts[key] = merge_value(key, facts.get(key, ""), value)
            sentences = split_sentences(content)
            if sentences:
                snippet = sentences[0][:100]
                if snippet in snippets:
                    snippets.remove(snippet)
                snippets.append(snippet)
    lines = []
    if facts:
        lines.append("Facts: " + " | ".join(f"{PROFILE_FIELDS[k]}: {v}" for k, v in facts.items()))
    if max_items > 0:
        lines.extend("- " + snippet for snippet in snippets[-max_items:])
    return "\n".join(lines)


@dataclass
class CompactMemoryManager:
    """TODO CP1: implement compact memory for long threads.

    Goal:
    - Keep recent messages in full
    - When the thread grows too large, move older content into a summary
    - Track how many compactions happened for benchmarking
    """

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def append(self, thread_id: str, role: str, content: str) -> None:
        # TODO CP1:
        # 1. create thread state if missing
        # 2. append the new message
        # 3. trigger compaction if needed
        entry = self.state.setdefault(thread_id, {"messages": [], "summary": "", "compactions": 0})
        messages = entry["messages"]
        messages.append({"role": str(role), "content": str(content)})
        total = estimate_tokens(entry["summary"]) + sum(estimate_tokens(m["content"]) for m in messages)
        keep = max(0, int(self.keep_messages))
        if total > self.threshold_tokens and len(messages) > keep:
            split = len(messages) - keep
            seed = [{"role": "system", "content": entry["summary"]}] if entry["summary"] else []
            entry["summary"] = summarize_messages(seed + messages[:split])
            entry["messages"] = messages[split:]
            entry["compactions"] += 1

    def context(self, thread_id: str) -> dict[str, object]:
        # TODO CP1: return per-thread state with keys like messages, summary, compactions.
        entry = self.state.get(thread_id, {"messages": [], "summary": "", "compactions": 0})
        return {**entry, "messages": [m.copy() for m in entry["messages"]]}

    def compaction_count(self, thread_id: str) -> int:
        # TODO CP1: return number of compactions for this thread.
        return self.state.get(thread_id, {}).get("compactions", 0)
