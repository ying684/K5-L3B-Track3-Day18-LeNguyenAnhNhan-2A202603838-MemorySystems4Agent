from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from agent_baseline import LIVE_SYSTEM_PROMPT, answer_from_facts
from memory_store import (
    PROFILE_FIELDS, CompactMemoryManager, UserProfileStore, estimate_tokens, extract_profile_updates,
    extract_profile_updates_scored, merge_value, parse_profile_markdown, prune_decayed_facts,
    render_profile_markdown,
)
from model_provider import build_chat_model, input_tokens_from_usage, message_text


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """TODO CP3: implement Agent B / Advanced Agent.

    Required memory layers:
    1. within-session memory
    2. persistent `User.md`
    3. compact memory for long threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False, *,
                 decay_ttl_turns: int | None = None) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = self._maybe_build_langchain_agent() if self.config.live_mode and not force_offline else None
        self.decay_ttl_turns = decay_ttl_turns
        self._user_turns: dict[str, int] = {}
        self._thread_scopes: dict[str, set[str]] = {}

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP3: route between offline mode and live mode.

        Return contract (dùng chung cho benchmark và chấm tự động):
        - trả về `dict` có ít nhất key `"response"` (str): câu trả lời của agent
        - có thể thêm key khác, ví dụ `"prompt_tokens"`, `"mode"`
        """

        if self.langchain_agent is not None and not self.force_offline:
            return self._reply_live(user_id, thread_id, message)
        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return sum(self.compact_memory.compaction_count(s) for s in self._thread_scopes.get(thread_id, ()))

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """TODO CP3: implement the deterministic advanced path.

        Pseudocode:
        1. Extract stable profile facts from the incoming message.
        2. Persist those facts into `User.md`.
        3. Append the message into compact memory.
        4. Estimate prompt-context load from `User.md` + summary + recent messages.
        5. Generate a response that can answer long-term recall questions.
        6. Append the assistant reply and update token counters.
        """

        scoped = self._prepare(user_id, thread_id, message)
        tokens = self._estimate_prompt_context_tokens(user_id, thread_id)
        if not self.compact_memory.context(scoped)["messages"]:
            tokens += estimate_tokens(message)
        answer = self._offline_response(user_id, thread_id, message)
        return self._finish(scoped, thread_id, message, answer, tokens, "offline")

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """TODO CP3: estimate the context carried into one turn.

        Hint:
        - Include `User.md`
        - Include compact summary text
        - Include recent kept messages
        """

        ctx = self.compact_memory.context(self._scoped_thread_id(user_id, thread_id))
        return (estimate_tokens(self.profile_store.read_text(user_id)) + estimate_tokens(ctx["summary"])
                + sum(estimate_tokens(m["content"]) for m in ctx["messages"]))

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        """TODO CP3: return a deterministic answer using persisted memory.

        Make sure the advanced agent can answer questions like:
        - "Mình tên gì?"
        - "Hiện tại mình làm nghề gì?"
        - "Nhắc lại style trả lời mình thích"
        - questions in the long stress dataset
        """

        records, extra = parse_profile_markdown(self.profile_store.read_text(user_id))
        facts = {k: record["value"] for k, record in records.items()}
        if extra:
            for k, v in extract_profile_updates("\n".join(extra), min_confidence=self.config.confidence_threshold).items():
                facts.setdefault(k, v)
        ctx = self.compact_memory.context(self._scoped_thread_id(user_id, thread_id))
        if self.decay_ttl_turns is None:
            summary = ctx["summary"].splitlines()
            if summary and summary[0].startswith("Facts: "):
                labels = {v: k for k, v in PROFILE_FIELDS.items()}
                for pair in summary[0].removeprefix("Facts: ").split(" | "):
                    label, _, value = pair.partition(": ")
                    if label in labels:
                        facts.setdefault(labels[label], value)
            for m in reversed(ctx["messages"]):
                if m["role"] == "user":
                    for k, v in extract_profile_updates(
                        m["content"], min_confidence=self.config.confidence_threshold
                    ).items():
                        facts.setdefault(k, v)
        return answer_from_facts(message, facts, "Hiện mình chưa có thông tin này trong hồ sơ của bạn.",
                                 "Đã ghi nhận ngữ cảnh.")

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Wire a live agent with tools and compact middleware.

        High-level design:
        - `build_chat_model(self.config.model)` for the selected provider
        - `InMemorySaver` for short-term thread state
        - tool to read `User.md`
        - tool to write/edit `User.md`
        - dynamic prompt that injects profile memory
        - summarization middleware for long threads
        """

        return build_chat_model(self.config.model)

    def _scoped_thread_id(self, user_id, thread_id):
        scoped = f"{user_id}::{thread_id}"
        self._thread_scopes.setdefault(thread_id, set()).add(scoped)
        return scoped

    def _prepare(self, user_id, thread_id, message):
        records, extra = parse_profile_markdown(self.profile_store.read_text(user_id))
        last_turn = max((r["turn"] for r in records.values()), default=0)
        turn = max(self._user_turns.get(user_id, 0), last_turn) + 1
        self._user_turns[user_id] = turn
        changed = False
        for key, (value, confidence) in extract_profile_updates_scored(message).items():
            if confidence < self.config.confidence_threshold:
                continue
            old = records.get(key, {})
            merged = merge_value(key, old.get("value", ""), value)
            count = old.get("count", 0) if merged.casefold() == old.get("value", "").casefold() else 0
            records[key] = dict(value=merged, count=count + 1, turn=turn, conf=confidence)
            changed = True
        if changed:
            self.profile_store.write_text(user_id, render_profile_markdown(records, extra))
        prune_decayed_facts(self.profile_store, user_id, records, turn, self.decay_ttl_turns)
        scoped = self._scoped_thread_id(user_id, thread_id)
        self.compact_memory.append(scoped, "user", message)
        return scoped

    def _finish(self, scoped, thread_id, message, answer, tokens, mode):
        self.compact_memory.append(scoped, "assistant", answer)
        self.thread_tokens[thread_id] = self.token_usage(thread_id) + estimate_tokens(message) + estimate_tokens(answer)
        self.thread_prompt_tokens[thread_id] = self.prompt_token_usage(thread_id) + tokens
        return {"response": answer, "prompt_tokens": tokens, "mode": mode}

    def _reply_live(self, user_id, thread_id, message):
        scoped = self._prepare(user_id, thread_id, message)
        ctx = self.compact_memory.context(scoped)
        history = [{"role": "system", "content": LIVE_SYSTEM_PROMPT}]
        history.extend(
            {"role": "system", "content": text}
            for text in (self.profile_store.read_text(user_id), ctx["summary"])
            if text
        )
        history.extend(ctx["messages"] or [{"role": "user", "content": message}])
        result = self.langchain_agent.invoke(history)
        tokens = input_tokens_from_usage([result])
        if tokens is None:
            tokens = sum(estimate_tokens(m["content"]) for m in history)
        return self._finish(scoped, thread_id, message, message_text(result), tokens, "live")
