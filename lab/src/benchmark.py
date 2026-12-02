from __future__ import annotations

import argparse
from dataclasses import astuple, dataclass, replace
import json
from statistics import mean
import sys
import tempfile
import time
import unicodedata

from tabulate import tabulate
from memory_store import estimate_tokens, parse_profile_markdown
from pathlib import Path
from typing import Any

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """TODO CP4: read JSON conversations from disk."""

    return json.loads(path.read_text(encoding="utf-8"))


def _norm(text):
    return unicodedata.normalize("NFC", text or "").casefold()


def recall_points(answer: str, expected: list[str]) -> float:
    """TODO CP4: return 0 / 0.5 / 1 depending on how many expected facts appear."""

    if not expected:
        return 0.0
    normalized = _norm(answer)
    hits = sum(bool(item) and _norm(item) in normalized for item in expected)
    return 1.0 if hits == len(expected) else 0.5 if hits else 0.0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """TODO CP4: add a lightweight quality score for offline mode."""

    tokens = estimate_tokens(answer)
    if not tokens:
        return 0.0
    concise = 0.6 if tokens < 3 else max(0.2, 1 - max(0, tokens - 80) / 160)
    direct = 0 if any(word in _norm(answer) for word in ("chưa có thông tin", "không biết", "chưa biết")) else 0.5
    return round(min(5.0, 3.5 * recall_points(answer, expected) + concise + direct), 2)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """TODO CP4: evaluate one agent over many conversations.

    Pseudocode:
    1. For each conversation: feed its turns, then immediately ask its recall questions.
    2. Track `agent tokens only`.
    3. Track `prompt tokens processed`.
    4. Give EVERY recall question its own fresh thread. Include those turns in token totals.
    5. Compute average recall and quality.
    6. Record memory file growth and compaction count.
    """

    before = {u: agent.memory_file_size(u) for u in dict.fromkeys(c["user_id"] for c in conversations)}
    threads, recalls, qualities = [], [], []
    for index, conv in enumerate(conversations):
        user = conv["user_id"]
        suffix = f"{conv.get('id', f'conv-{index}')}-{index}"
        thread = f"train-{suffix}"
        threads.append(thread)
        for turn in conv.get("turns", []):
            agent.reply(user, thread, str(turn))
        for q_index, item in enumerate(conv.get("recall_questions", [])):
            thread = f"recall-{suffix}-{q_index}"
            threads.append(thread)
            answer = agent.reply(user, thread, str(item["question"])).get("response", "")
            expected = item.get("expected_contains", [])
            recalls.append(recall_points(answer, expected))
            qualities.append(heuristic_quality(answer, expected))
    return BenchmarkRow(
        agent_name, sum(map(agent.token_usage, threads)), sum(map(agent.prompt_token_usage, threads)),
        round(mean(recalls), 4) if recalls else 0.0, round(mean(qualities), 4) if qualities else 0.0,
        sum(agent.memory_file_size(u) - size for u, size in before.items()), sum(map(agent.compaction_count, threads)),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """TODO CP4: print a markdown table or tabulated output."""

    headers = ["Agent", "Agent tokens only", "Prompt tokens processed", "Cross-session recall",
               "Response quality", "Memory growth (bytes)", "Compactions"]
    return tabulate([astuple(row) for row in rows], headers=headers, tablefmt="github", floatfmt=".2f")


def run_bonus_experiments(config) -> str:
    """Reproducible in-repo ablation for B1 (confidence threshold) and B2 (controlled decay)."""

    out_lines: list[str] = []
    b1_rows = []
    for threshold in (0.30, 0.70, 0.98):
        with tempfile.TemporaryDirectory() as state:
            cfg = replace(config, state_dir=Path(state), live_mode=False, confidence_threshold=threshold)
            agent = AdvancedAgent(cfg, force_offline=True)
            for message in (
                "Mình tên là Hải Đăng.",
                "Có thể mình chuyển sang sống ở Đà Lạt.",
                "Mình ở Vinh phải không?",
                "Mình làm ca sĩ chỉ là câu đùa.",
            ):
                agent.reply("hd", "teach", message)
            facts, _ = parse_profile_markdown(agent.profile_store.read_text("hd"))
            values = [f["value"] for f in facts.values()]
            b1_rows.append((
                threshold,
                "Hải Đăng" in values,
                "Đà Lạt" in values,
                any(v in values for v in ("Vinh", "ca sĩ")),
                len(facts),
            ))
    out_lines.append("B1 | synthetic statements, hedges, questions and jokes")
    out_lines.append(tabulate(
        b1_rows,
        headers=["Threshold", "Name saved", "Hedged city saved", "Noise saved", "Fields"],
        tablefmt="github",
        floatfmt=".2f",
    ))
    out_lines.append("")

    out_lines.append("B2 | conversations.json")
    b2_rows = []
    conversations = load_conversations(config.data_dir / "conversations.json")
    for ttl in (None, 40, 15):
        with tempfile.TemporaryDirectory() as state:
            cfg = replace(config, state_dir=Path(state), live_mode=False)
            agent = AdvancedAgent(cfg, force_offline=True, decay_ttl_turns=ttl)
            row = run_agent_benchmark("Advanced", agent, conversations, cfg)
            facts, _ = parse_profile_markdown(agent.profile_store.read_text(conversations[-1]["user_id"]))
            b2_rows.append((str(ttl), row.recall_score, row.memory_growth_bytes, ", ".join(facts)))
    out_lines.append(tabulate(
        b2_rows,
        headers=["TTL", "Recall", "Bytes", "Final fields"],
        tablefmt="github",
        floatfmt=".4f",
    ))
    return "\n".join(out_lines)


def _redact_secrets(text: str, config) -> str:
    for secret in (config.model.api_key, config.judge_model.api_key):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


def run_live_comparison(config, standard_slice: int = 3) -> str:
    """Compare deterministic offline mode vs real LLM provider live mode (secret-redacted)."""

    if not config.model.has_credentials:
        raise RuntimeError(
            f"Live provider '{config.model.provider}' has no credentials configured in .env / environment."
        )
    standard = load_conversations(config.data_dir / "conversations.json")[:standard_slice]
    stress = load_conversations(config.data_dir / "advanced_long_context.json")
    lines = [
        "B3 Live Mode Verification (secrets redacted)",
        f"Provider: {config.model.provider} | Model: {config.model.model_name} | Temperature: {config.model.temperature}",
        "",
    ]
    for title, dataset in (
        (f"Standard Slice (first {len(standard)} conversations: facts + style + Huế correction)", standard),
        ("Long-Context Stress (advanced_long_context.json: 1 conversation, 16 turns, 3 recall questions)", stress),
    ):
        turns = sum(len(c["turns"]) for c in dataset)
        questions = sum(len(c["recall_questions"]) for c in dataset)
        rows = []
        elapsed_map = {}
        for mode_label, force_offline in (("Offline", True), ("Live", False)):
            for base_name, cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
                label = f"{base_name} ({mode_label})"
                with tempfile.TemporaryDirectory() as state:
                    cfg = replace(config, state_dir=Path(state), live_mode=not force_offline)
                    t0 = time.perf_counter()
                    row = run_agent_benchmark(label, cls(cfg, force_offline=force_offline), dataset, cfg)
                    elapsed_map[label] = time.perf_counter() - t0
                    rows.append(row)
        lines.append(f"{title}: {len(dataset)} conversations, {turns} turns, {questions} recall questions")
        lines.append(format_rows(rows))
        timing_str = ", ".join(f"{k}={v:.2f}s" for k, v in elapsed_map.items())
        lines.append(f"Elapsed: {timing_str}")
        lines.append("")
    return _redact_secrets("\n".join(lines).rstrip(), config)


def main(argv: list[str] | None = None) -> None:
    """TODO CP4: run both benchmark suites.

    Required benchmark sections:
    - Standard benchmark from `lab/raw-data/conversations.json`
    - Long-context stress benchmark from `lab/raw-data/advanced_long_context.json`

    Compare:
    - Baseline
    - Advanced

    Keep the same output columns as listed in README.md:
    - Agent tokens only
    - Prompt tokens processed
    - Cross-session recall
    - Response quality
    - Memory growth (bytes)
    - Compactions
    """

    parser = argparse.ArgumentParser(description="Run Day 18 Track 3 memory benchmarks.")
    parser.add_argument("--bonus", action="store_true", help="Run reproducible B1/B2 bonus ablations.")
    parser.add_argument("--live", action="store_true", help="Run secret-redacted B3 offline-vs-live comparison.")
    parser.add_argument("--live-convs", type=int, default=3, help="Number of Standard conversations for --live.")
    args = parser.parse_args(argv if argv is not None else [])

    config = load_config(Path(__file__).resolve().parents[2])

    if args.bonus:
        print(run_bonus_experiments(config))
        return
    if args.live:
        print(run_live_comparison(config, standard_slice=args.live_convs))
        return

    # Core CP4 offline benchmark:
    for title, filename in (("Standard Benchmark", "conversations.json"),
                            ("Long-Context Stress Benchmark", "advanced_long_context.json")):
        conversations = load_conversations(config.data_dir / filename)
        rows = []
        for name, cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
            with tempfile.TemporaryDirectory() as state:
                cfg = replace(config, state_dir=Path(state), live_mode=False)
                rows.append(run_agent_benchmark(name, cls(cfg, force_offline=True), conversations, cfg))
        turns = sum(len(c["turns"]) for c in conversations)
        questions = sum(len(c["recall_questions"]) for c in conversations)
        print(f"{title} ({filename}): {len(conversations)} conversations, {turns} turns, {questions} recall questions")
        print(format_rows(rows))
        print()


if __name__ == "__main__":
    main(sys.argv[1:])
