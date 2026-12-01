"""A refused action under the emergency stop must reach the owner's HUD."""
from core import killswitch, policy


def test_denied_action_notifies_hud_once_per_burst():
    killswitch.clear_listeners()
    seen = []
    killswitch.on_blocked(seen.append)
    killswitch.trigger("test")
    try:
        for _ in range(3):
            ok, text = policy.authorize("file_controller", {"action": "write", "path": "/tmp/x"},
                                        kind=policy.ACTION, source="live")
            assert ok is False and "RESUME" in text
        assert seen == ["file_controller.write"]          # rate-limited to one prompt
    finally:
        killswitch.reset()
        killswitch.clear_listeners()


def test_read_only_still_allowed_and_silent():
    killswitch.clear_listeners()
    seen = []
    killswitch.on_blocked(seen.append)
    killswitch.trigger("test")
    try:
        ok, _ = policy.authorize("web_search", {"query": "x"}, kind=policy.ACTION, source="live")
        assert ok is True and seen == []
    finally:
        killswitch.reset()
        killswitch.clear_listeners()
