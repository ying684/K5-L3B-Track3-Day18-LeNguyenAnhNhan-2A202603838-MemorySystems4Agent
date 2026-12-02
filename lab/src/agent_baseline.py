from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import PROFILE_FIELDS, estimate_tokens, extract_profile_updates, merge_value
from vi_text import normalize_text
from model_provider import build_chat_model, input_tokens_from_usage, message_text


LIVE_SYSTEM_PROMPT = (
    "Bạn là trợ lý AI cá nhân hoá. Trả lời ngắn gọn bằng tiếng Việt dựa trên ngữ cảnh được cung cấp; "
    "giữ nguyên chính xác tên riêng, chức danh nghề nghiệp, địa danh và thuật ngữ kỹ thuật như người dùng đã nêu. "
    "Nếu ngữ cảnh hiện tại chưa có thông tin được hỏi, hãy nói ngắn gọn là chưa có thông tin trong phiên hiện tại."
)


def answer_from_facts(message, facts, unknown, acknowledgment):
    query = normalize_text(message).casefold()
    if "?" not in query and not any(word in query for word in ("nhắc lại", "hãy nhắc", "tóm tắt", "mô tả", "nhắc gọn")):
        return acknowledgment
    intents = {
        "name": ("tên", "là ai"),
        "location": ("ở đâu", "nơi ở", "đang sống", "sống ở", "còn ở"),
        "profession": ("nghề",),
        "response_style": ("style trả lời", "kiểu trả lời", "cách trả lời"),
        "favorite_drink": ("đồ uống",),
        "favorite_food": ("món ăn",),
        "pet": ("nuôi con gì", "thú cưng", "nuôi gì"),
        "interests": ("mối quan tâm", "quan tâm kỹ thuật", "quan tâm chính"),
    }
    keys = [k for k, words in intents.items() if any(word in query for word in words)]
    if not keys and any(word in query for word in ("thích gì", "sở thích")):
        keys = ["interests"]
    if any(word in query for word in ("tóm tắt", "mô tả", "nhớ gì về mình")) and not set(keys) - {"name"}:
        keys = list(PROFILE_FIELDS)
    parts = [f"{PROFILE_FIELDS[k]}: {facts[k]}" for k in keys if facts.get(k)]
    if not parts:
        return unknown
    if "bullet" in facts.get("response_style", ""):
        return "\n".join("- " + "; ".join(group) for group in (parts[:1], parts[1:2], parts[2:]) if group)
    return "; ".join(parts) + "."


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:
    """TODO CP2: implement Agent A.

    Requirements:
    - Within-session memory only
    - No persistent `User.md`
    - Should forget long-term facts across new threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = self._maybe_build_langchain_agent() if self.config.live_mode and not force_offline else None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: return the agent response and token accounting.

        Pseudocode:
        - If a live agent exists, call the live path.
        - Otherwise use a deterministic offline path.

        Return contract (dùng chung cho benchmark và chấm tự động):
        - trả về `dict` có ít nhất key `"response"` (str): câu trả lời của agent
        - có thể thêm key khác, ví dụ `"prompt_tokens"`, `"mode"`
        """

        if self.langchain_agent is not None and not self.force_offline:
            return self._reply_live(thread_id, message)
        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        # TODO CP2: return cumulative agent token count for one thread.
        return self.sessions[thread_id].token_usage if thread_id in self.sessions else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        # TODO CP2: estimate how much prompt context this baseline kept processing.
        return self.sessions[thread_id].prompt_tokens_processed if thread_id in self.sessions else 0

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP2: implement a simple offline behavior.

        Suggested behavior:
        - Store the new user message in the session
        - Generate a short deterministic reply
        - Update token counts
        - Never remember facts across different thread ids
        """

        session = self.sessions.setdefault(thread_id, SessionState())
        history = session.messages + [{"role": "user", "content": message}]
        facts = {}
        for entry in history:
            if entry["role"] == "user":
                for key, value in extract_profile_updates(entry["content"]).items():
                    facts[key] = merge_value(key, facts.get(key, ""), value)
        answer = answer_from_facts(message, facts, "Mình chưa có thông tin này trong phiên hội thoại hiện tại.",
                                   "Đã ghi nhận trong phiên hiện tại.")
        return self._record(session, message, answer, sum(estimate_tokens(m["content"]) for m in history), "offline")

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Optionally wire `create_agent` + `InMemorySaver` here.

        Use `build_chat_model(self.config.model)` so the baseline can run with any supported provider.
        """

        return build_chat_model(self.config.model)

    def _reply_live(self, thread_id, message):
        session = self.sessions.setdefault(thread_id, SessionState())
        history = [{"role": "system", "content": LIVE_SYSTEM_PROMPT}, *session.messages, {"role": "user", "content": message}]
        result = self.langchain_agent.invoke(history)
        tokens = input_tokens_from_usage([result])
        if tokens is None:
            tokens = sum(estimate_tokens(m["content"]) for m in history)
        return self._record(session, message, message_text(result), tokens, "live")

    @staticmethod
    def _record(session, message, answer, tokens, mode):
        session.messages.extend([{"role": "user", "content": message}, {"role": "assistant", "content": answer}])
        session.token_usage += estimate_tokens(message) + estimate_tokens(answer)
        session.prompt_tokens_processed += tokens
        return {"response": answer, "prompt_tokens": tokens, "mode": mode}
