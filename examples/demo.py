"""Generate a self-contained preview from fictional data without accessing any account."""
import argparse
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import garden
import state


@patch.object(state, "now", return_value=datetime(2026, 12, 15, 0, tzinfo=timezone.utc))
def make(dest, clock):
    with tempfile.TemporaryDirectory() as folder:
        db = state.connect(folder)
        try:
            cfg = garden.load(garden.ROOT / "config.example.json")
            previous = garden.load(HERE / "replies.json")
            previous.update(as_of="2026-12-06T10:00:00Z", items=[dict(
                previous["items"][0], id="2901", root_id="2900", parent_id="2900", author="paper_owl",
                user_id="201", text="导出笔记时，有哪些情况值得测？", created_at="2026-12-06T09:30:00Z")])
            previous["sources"] = [
                dict(source="profile", roots=["2900"], pinned_id=None, complete=True, items=[]),
                dict(source="mentions", complete=True, items=previous.pop("items")),
                *(dict(source=source, root_id="2900", complete=True, items=[])
                  for source in ("recent", "nested", "collapsed")),
                dict(source="recheck", complete=True, items=[]),
            ]
            with patch.object(state, "now", return_value=datetime(2026, 12, 6, 10, tzinfo=timezone.utc)):
                old = state.begin(db, previous, cfg, allow="comment")
                sid = old["session"]
                old = state.edit(db, sid, [{"id":"2901", "draft":"我来想个容易漏的场景。"}])
                state.reserve(db, sid, "2901", state.preview(old)["items"][0]["check"])
                state.settle(db, sid, "2901", "https://x.com/garden_demo/status/2902")
                state.close(db, sid)
            state.note(db, "garden_demo", "201", "paper_owl",
                       "想一个容易漏掉的导出场景。", True, demo=True)
            state.note(db, "garden_demo", "201", "paper_owl",
                       "这次想先测纯文本笔记。", False, demo=True)
            cfg["limits"].update(comments=3, follows=0)
            r = state.begin(db, garden.load(HERE / "visits.json"), cfg)
            r = state.begin(db, garden.load(HERE / "inbox.json"), cfg, join=r["session"])
            r = state.edit(db, r["session"], [
                {"id":"1001","draft":"上周答应帮你挑个难题，想到一个了 🦉 两本书都有一章叫「序」，导出时会互相覆盖吗？"},
                {"id":"1002","draft":"薄荷还没学会看天，猫已经学会改时区了 🐈"},
                {"id":"1003","draft":"有个简单的记法，把计时终点从「第一稿生成」挪到「第一次验收通过」。中间花在改需求上的时间就算进去了。"},
                {"id":"1004","draft":"一句话的门槛刚好够低。你这 30 天里，有没有哪句写着写着就长成了一篇？"},
                {"id":"1005","skip":True,"snooze_days":7}
            ])
            r["session"] = "demo"
            return garden.export_page(state.with_status(db, r), dest)
        finally:
            db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Offline X Garden walkthrough")
    parser.add_argument("output", type=Path, nargs="?", default=Path("garden-demo.html"))
    try:
        print(make(parser.parse_args().output)["page"])
    except FileExistsError:
        parser.error("File already exists. Choose a new .html filename.")
