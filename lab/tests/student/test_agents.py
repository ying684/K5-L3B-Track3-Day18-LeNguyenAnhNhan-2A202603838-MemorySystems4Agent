from __future__ import annotations

from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace

import pytest
from memory_store import CompactMemoryManager, UserProfileStore

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


def make_config(tmp_path: Path):
    """TODO CP5: build an isolated config for tests."""

    # Hint:
    # - point `state_dir` into tmp_path
    # - reduce compact threshold so compaction happens quickly in tests
    return replace(load_config(tmp_path), state_dir=tmp_path / "state", compact_threshold_tokens=80,
                   compact_keep_messages=2, live_mode=False)


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """TODO CP5: verify `User.md` can be created, updated, and edited."""

    store = UserProfileStore(tmp_path)
    assert store.read_text("user_1") == ""
    profile = store.write_text("user_1", "đỏ và đỏ")
    assert profile.name == "User.md"
    store.write_text("user_2", "xanh")
    assert store.edit_text("user_1", "đỏ", "tím")
    assert not store.edit_text("user_1", "cam", "vàng")
    assert store.read_text("user_1") == "tím và đỏ"
    assert store.file_size("user_1") == len("tím và đỏ".encode())
    assert store.read_text("user_2") == "xanh"
    with pytest.raises(ValueError):
        store.write_text("../escape", "x")


def test_compact_trigger(tmp_path: Path) -> None:
    """TODO CP5: verify long threads trigger compaction."""

    manager = CompactMemoryManager(80, 2)
    manager.append("t", "user", "Mình tên là Lam Hạ.")
    for i in range(8):
        manager.append("t", "user", f"{i} " + "Ghi chép dài. " * 40)
    manager.append("t", "user", "gần cuối")
    manager.append("t", "assistant", "cuối")
    ctx = manager.context("t")
    assert manager.compaction_count("t") >= 2
    assert "Lam Hạ" in ctx["summary"]
    assert ctx["messages"] == [{"role": "user", "content": "gần cuối"}, {"role": "assistant", "content": "cuối"}]
    manager.append("other", "user", "riêng")
    assert manager.compaction_count("other") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    """TODO CP5: verify advanced remembers across sessions and baseline does not."""

    cfg = make_config(tmp_path)
    base = BaselineAgent(cfg, True)
    advanced = AdvancedAgent(cfg, True)
    for agent in (base, advanced):
        agent.reply("ha", "old_thread", "Mình tên là Lam Hạ.")
    assert "Lam Hạ" in base.reply("ha", "old_thread", "Mình tên gì?")["response"]
    assert "Lam Hạ" not in base.reply("ha", "new_thread", "Mình tên gì?")["response"]
    assert base.memory_file_size("ha") == 0
    restarted = AdvancedAgent(cfg, True)
    assert "Lam Hạ" in restarted.reply("ha", "new_thread", "Mình tên gì?")["response"]


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """TODO CP5: compare prompt load of baseline vs advanced on a long thread."""

    cfg = make_config(tmp_path)
    base, advanced = BaselineAgent(cfg, True), AdvancedAgent(cfg, True)
    for i in range(32):
        for agent in (base, advanced):
            agent.reply("ha", "long", f"Lượt {i}. " + "Ghi chép kỹ thuật dài. " * 25)
    assert advanced.compaction_count("long") >= 2
    assert 0 < advanced.prompt_token_usage("long") < base.prompt_token_usage("long")


def test_out_of_dataset_correction_noise_and_same_thread_user_isolation(tmp_path: Path) -> None:
    agent = AdvancedAgent(make_config(tmp_path), True)
    for message in ("Mình tên là Minh Châu. Mình sống ở Cần Thơ.", "Giờ mình chuyển sang sống ở Quy Nhơn.",
                    "Hải Phòng chỉ là nơi đi công tác.", "Làm ca sĩ chỉ là câu đùa, nghề của mình vẫn là data scientist.",
                    "Mình có sống ở Cần Thơ không?", "Mình muốn bạn trả lời ngắn gọn.",
                    "Mình muốn câu trả lời tự nhiên hơn."):
        agent.reply("minh_chau", "shared", message)
    agent.reply("quoc_bao", "shared", "Mình tên là Quốc Bảo. Mình ở Vinh. Mình nuôi một con thỏ.")
    profile = agent.profile_store.read_text("minh_chau")
    answer = agent.reply("minh_chau", "shared", "Nhắc lại cho mình tên, nơi ở, nghề nghiệp, thú cưng và style trả lời.")["response"]
    assert agent.profile_store.read_text("minh_chau") == profile
    for value in ("Minh Châu", "Quy Nhơn", "data scientist", "ngắn gọn", "tự nhiên"):
        assert value in answer
    for stale in ("Cần Thơ", "Hải Phòng", "ca sĩ", "Quốc Bảo", "Vinh", "thỏ"):
        assert stale not in answer
    agent.reply("minh_chau", "shared", "Giờ mình muốn bạn trả lời chi tiết hơn.")
    updated_style = agent.reply("minh_chau", "fresh_style", "Nhắc lại style trả lời mình thích.")["response"]
    assert "chi tiết hơn" in updated_style and "tự nhiên" in updated_style and "ngắn gọn" not in updated_style
    agent.profile_store.write_text("freeform_u", "Mình tên là Gia Huy. Mình sống ở Đà Lạt.")
    restarted = AdvancedAgent(make_config(tmp_path), True)
    freeform_ans = restarted.reply("freeform_u", "fresh", "Mình tên gì và ở đâu?")["response"]
    assert "Gia Huy" in freeform_ans and "Đà Lạt" in freeform_ans


def test_bonus_confidence_threshold_filters_hedged_facts(tmp_path: Path) -> None:
    for threshold in (0.7, 0.3):
        cfg = replace(make_config(tmp_path / str(threshold)), confidence_threshold=threshold)
        agent = AdvancedAgent(cfg, True)
        agent.reply("hd", "old", "Mình tên là Hải Đăng. Có thể sang năm mình chuyển sang sống ở Đà Lạt.")
        profile = agent.profile_store.read_text("hd")
        assert "Hải Đăng" in profile
        assert ("Đà Lạt" in profile) == (threshold == 0.3)


def test_bonus_controlled_memory_decay_and_reinforcement(tmp_path: Path) -> None:
    agent = AdvancedAgent(make_config(tmp_path), True, decay_ttl_turns=4)
    for msg in ("Mình tên là Hải Đăng. Món ăn yêu thích là bún bò.", "Mình ở Nha Trang.", "Mình ở Nha Trang."):
        agent.reply("hd", "old", msg)
    assert "bún bò" in agent.profile_store.read_text("hd")
    for _ in range(6):
        agent.reply("hd", "old", "Xin chào.")
    answer = agent.reply("hd", "fresh", "Mình tên gì, ở đâu và món ăn yêu thích là gì?")["response"]
    assert "Hải Đăng" in answer and "Nha Trang" in answer
    assert "bún bò" not in agent.profile_store.read_text("hd") and "bún bò" not in answer


def test_bonus_live_mode_provider_wiring_with_mock(tmp_path: Path, monkeypatch) -> None:
    class FakeModel:
        def invoke(self, messages):
            assert messages[-1]["content"] == "Mình tên là Thanh."
            return SimpleNamespace(content="Đã nghe.", usage_metadata={"input_tokens": 42})

    cfg = replace(make_config(tmp_path), live_mode=True)
    for module, cls in (("agent_baseline", BaselineAgent), ("agent_advanced", AdvancedAgent)):
        monkeypatch.setattr(module + ".build_chat_model", lambda model: FakeModel())
        agent = cls(cfg, force_offline=False)
        result = agent.reply("thanh", "chat", "Mình tên là Thanh.")
        assert result == {"response": "Đã nghe.", "prompt_tokens": 42, "mode": "live"}
        assert agent.prompt_token_usage("chat") == 42
    assert "Thanh" in agent.profile_store.read_text("thanh")
