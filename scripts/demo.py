"""Run two synthetic recommendations, rotation, and a feedback update offline."""

import sys
import tempfile
from dataclasses import replace
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_daily_dj import FakeApple, FakeLLM, catalog_song, llm_payload, make_config

import daily_dj as dj


def main() -> int:
    dj.configure_logging()
    apple = FakeApple()
    batches = []
    for day in (1, 2):
        batch = []
        categories = ("preference", "preference", "preference", "adjacent", "adjacent")
        for idx, category in enumerate(categories, 1):
            title = f"Demo Day {day} Track {idx}"
            artist = f"Demo Artist {day}-{idx}"
            cid = str(10 * day + idx)
            apple.search_results[(title, artist)] = [catalog_song(cid, title, artist)]
            batch.append((title, artist, category))
        batches.append(
            llm_payload(
                batch, theme=f"离线演示第{day}天", intro="模拟数据，未访问外部服务"
            )
        )
    with tempfile.TemporaryDirectory(prefix="daily-dj-offline-") as temp:
        config = make_config(Path(temp), daily_track_count=5, archive_history=False)
        first_llm = FakeLLM(batches[0])
        assert (
            dj.run_pipeline(
                config, apple, first_llm, today=date(2030, 1, 1), sleep=lambda _: None
            )
            == 0
        )
        first_ids = [t.catalog_id for t in apple.playlists["today"]]
        assert len(first_ids) == 5
        assert not apple.playlists["history"]
        assert dj.has_verified_update(dj.load_state(config.state_path))
        apple.rating_values = dict.fromkeys(first_ids, 1)
        second_llm = FakeLLM(
            payloads=[{"summary": "偏好离线演示中的合成曲目"}, batches[1]]
        )
        assert (
            dj.run_pipeline(
                replace(config, archive_history=True),
                apple,
                second_llm,
                today=date(2030, 1, 2),
                sleep=lambda _: None,
            )
            == 0
        )
        assert [t.catalog_id for t in apple.playlists["history"]] == first_ids
        assert len(apple.playlists["today"]) == 5
        state = dj.load_state(config.state_path)
        assert state["pending_update"] is None
        assert state["taste_profile"]["summary"]
        assert state["taste_profile"]["summary"] in second_llm.calls[1][1]
    print(
        "PASS: day 2 archived day 1, replaced the daily playlist, and used learned preferences."
    )
    print("No network calls or changes to the repository state.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
