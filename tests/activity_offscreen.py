"""Local integration smoke check. Run with python -m tests.activity_offscreen."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SIERRA_TEST_ISOLATION"] = "1"

import main
from ui_activity import ActivityDialog


def check():
    ui = main.SierraUI("face.png")
    runtime = main.SierraLive(ui)
    store = runtime.activity
    runtime._background.enqueue("web_search", "Research", lambda: "Done", delay=300)
    dialog = ActivityDialog(ui._win, runtime)
    dialog.show()
    ui._app.processEvents()
    tree = dialog.tabs.currentWidget()
    tree.setCurrentItem(tree.topLevelItem(0))
    for action, state in (("pause", "paused"), ("resume", "queued"), ("cancel", "cancelled")):
        dialog.buttons[action].click()
        assert runtime._background.task_state(1) == state
    store.watch("level:2", "Nifty 1m close above 25000", "awaiting")
    dialog.tabs.setCurrentIndex(1)
    assert dialog.tabs.currentWidget().topLevelItemCount() == 2
    dialog.tabs.setCurrentIndex(2)
    tree = dialog.tabs.currentWidget()
    tree.setCurrentItem(tree.topLevelItem(0))
    row = next(r for r in store.due() if r["channel"] == "dashboard")
    assert ui.deliver_notice(row).result(timeout=1)
    assert "Task cancelled" in ui._win._log.toPlainText()
    dialog.buttons["acknowledge"].click()
    assert store.history()[0]["ack"]
    runtime.continuity.user("Explain iterators")
    config = runtime._build_config()
    assert "Explain iterators" in str(config.system_instruction)
    dialog.close()
    runtime.shutdown()
    print("Qt activity and reconnect checks passed")


if __name__ == "__main__":
    check()
