# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The step-up tap: two deliberate presses in a browser, never a keystroke in the terminal."""

from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

import pytest

from egzos.authz.presence import Presence
from egzos.container import Container

_spec = importlib.util.spec_from_file_location(
    "human_tap", Path(__file__).resolve().parent / "human_tap.py"
)
human_tap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(human_tap)

# A parked proposal (gate.confirm): the tap's full act set, Deny included.
ACT = {"kind": "proposal", "title": "Move 1 items outward", "from": "user:self",
       "to": "user:self", "dest": "user:self", "subject": "X", "filed": "20:00:00",
       "pair": ("user", "user"),
       "items": [{"kind": "memory", "title": "<b>t</b>", "trust": "unverified → verified"}]}


def _person(*flags):
    def opener(url):
        threading.Thread(target=human_tap.main, args=([*flags, url],), daemon=True).start()
        return True
    return opener


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "300")
    c = Container(tmp_path)
    c.init()
    return c


def _step_ups(box):
    return [e["details"] for e in box.ledger.tail(200) if e["event"] == "step_up"]


def test_sign_then_confirm_approves_logs_and_opens_a_window(box):
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person()) == "approved"
    entry = box.ledger.tail(1)[0]
    assert entry["event"] == "step_up" and entry["details"]["outcome"] == "approved"
    assert entry["details"]["window_closes"] and entry["details"]["pair"] == ["user", "user"]
    never = lambda u: pytest.fail("the window should cover this")  # noqa: E731
    assert p.require(ACT, timeout=10, opener=never) == "window"
    assert _step_ups(box)[-1]["outcome"] == "window"


def test_the_window_is_keyed_on_the_ring_pair_and_read_from_the_chain(box):
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person()) == "approved"
    assert not (box.home / "presence.json").exists()  # no side file to edit
    outward = {**ACT, "pair": ("project", "org")}
    assert p.require(outward, timeout=10, opener=_person("--deny")) == "denied"


def test_close_window_now_ends_every_open_window(box):
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person()) == "approved"
    p.close_windows()
    assert not p.window_open(("user", "user"))
    assert _step_ups(box)[-1]["outcome"] == "closed"


def test_approve_without_a_window_opens_none(box):
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person("--once")) == "approved"
    assert _step_ups(box)[-1]["window_closes"] is None
    assert not p.window_open(("user", "user"))


def test_window_zero_means_every_act_taps(box, monkeypatch):
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "0")
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person()) == "approved"
    assert p.require(ACT, timeout=10, opener=_person("--deny")) == "denied"


def test_window_zero_set_through_config_makes_every_act_tap(box, monkeypatch):
    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    # #117: the container's key, not the process's variable
    box.set_config("step_up.window_seconds", 0, token=box.auth.interactive_token())
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person()) == "approved"
    assert _step_ups(box)[-1]["window_closes"] is None
    assert p.require(ACT, timeout=10, opener=_person("--deny")) == "denied"


def test_the_tap_page_states_the_containers_window(box, monkeypatch):
    """#117: `Presence.require` hands the tap page the stored key, so its text follows it."""
    import urllib.request

    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    pages: list[str] = []

    def opener(url):
        def look_then_press():
            pages.append(urllib.request.urlopen(url, timeout=10).read().decode())
            human_tap.main([url])
        threading.Thread(target=look_then_press, daemon=True).start()
        return True

    for stored, copy in ((0, "No window opens."), (120, "2-minute window")):  # 0 first: none opens
        box.set_config("step_up.window_seconds", stored, token=box.auth.interactive_token())
        assert Presence(box).require(ACT, timeout=10, opener=opener) == "approved"
        assert copy in pages[-1]


def test_a_window_lasts_no_longer_than_the_pressed_page_said(box, monkeypatch):
    """#117: the armed page stated 60 s; the policy is 300 by the second press: 60 s it is."""
    import os
    import urllib.request
    from datetime import UTC, datetime

    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "60")  # shortens the stored 300 to 60

    def opener(url):
        def person():
            assert "1-minute window" in human_tap.press(url, "arm")
            os.environ["EGZOS_STEP_UP_WINDOW_SECONDS"] = "300"  # the policy lengthens meanwhile
            assert "5-minute window" in urllib.request.urlopen(url, timeout=10).read().decode()
            human_tap.press(url, "confirm")  # pressed on the armed page, not the later load
        threading.Thread(target=person, daemon=True).start()
        return True

    assert Presence(box).require(ACT, timeout=10, opener=opener) == "approved"
    closes = datetime.strptime(_step_ups(box)[-1]["window_closes"], "%Y-%m-%dT%H:%M:%SZ")
    assert 0 < (closes.replace(tzinfo=UTC) - datetime.now(UTC)).total_seconds() <= 61


def test_a_stored_window_above_the_default_reads_as_the_default(box, monkeypatch):
    """#117: only `config set` writes the key, and it refuses above 300; a value that got in any
    other way still gives no window longer than the default."""
    from egzos.authz.presence import window_seconds

    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    with box.backend.atomic():
        box.backend.put_config("step_up.window_seconds", 3600)
    assert window_seconds(box) == box.confirm.window_seconds() == 300


def test_the_containers_key_is_the_window_and_the_variable_only_shortens(box, monkeypatch):
    """container.md §8, #117: stored if set, else 300, rounded up to whole minutes; the process's
    `EGZOS_STEP_UP_WINDOW_SECONDS`, when set, can only shorten it; the confirm reads the same."""
    from egzos.authz.presence import window_seconds

    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    assert window_seconds(box) == box.confirm.window_seconds() == 300  # absent: the default
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "60")
    assert window_seconds(box) == 60  # absent, the variable shortens the default
    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    for stored, window in ((90, 120), (120, 120), (61, 120), (0, 0)):
        box.set_config("step_up.window_seconds", stored, token=box.auth.interactive_token())
        assert window_seconds(box) == box.confirm.window_seconds() == window
    box.set_config("step_up.window_seconds", 300, token=box.auth.interactive_token())
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "120")
    assert window_seconds(box) == box.confirm.window_seconds() == 120
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "")
    assert window_seconds(box) == 300
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "60")  # stored 300: the variable shortens
    assert window_seconds(box) == box.confirm.window_seconds() == 60
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "3600")  # never longer than stored
    assert window_seconds(box) == box.confirm.window_seconds() == 300
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "0")  # 0 whatever is stored
    assert window_seconds(box) == 0
    box.set_config("step_up.window_seconds", 0, token=box.auth.interactive_token())
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "300")  # stored 0 stays 0
    assert window_seconds(box) == box.confirm.window_seconds() == 0
    assert not Presence(box).window_open(("user", "user"))


def test_config_set_changes_the_window_with_no_new_container(tmp_path, monkeypatch):
    from egzos.authz.presence import window_seconds
    from egzos.cli import main

    monkeypatch.setenv("EGZOS_HOME", str(tmp_path))
    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS", raising=False)
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    assert main(["init"]) == 0
    c = Container(tmp_path)
    p = Presence(c)
    assert p.record(ACT, via="tap", outcome="approved", windowed=True)  # 300 s: a window
    assert main(["config", "set", "step_up.window_seconds", "0"]) == 0
    assert window_seconds(c) == c.confirm.window_seconds() == 0
    assert p.record(ACT, via="tap", outcome="approved", windowed=True) is None
    assert not p.window_open(("user", "user"))
    assert main(["config", "set", "step_up.window_seconds", "90"]) == 0
    assert window_seconds(c) == 120
    assert main(["config", "set", "step_up.window_seconds", "301"]) == 1  # never longer
    assert window_seconds(c) == 120


def test_deny_and_expiry_leave_a_trace_and_open_no_window(box):
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person("--deny")) == "denied"
    assert p.require(ACT, timeout=1, opener=lambda u: True) == "expired"
    assert [d["outcome"] for d in _step_ups(box)] == ["denied", "expired"]
    assert not p.window_open(("user", "user"))


def test_no_browser_and_no_terminal_prints_no_url(box, monkeypatch, capsys):
    monkeypatch.setattr("egzos.authz.presence.is_terminal", lambda: False)
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=lambda u: False) == "unavailable"
    out = capsys.readouterr().out
    assert "/tap/" not in out and "not a terminal" in out
    assert _step_ups(box)[-1]["outcome"] == "unavailable"


def test_no_browser_at_a_terminal_prints_the_one_shot_url(box, monkeypatch, capsys):
    monkeypatch.setattr("egzos.authz.presence.is_terminal", lambda: True)
    p = Presence(box)
    assert p.require(ACT, timeout=1, opener=lambda u: False) == "expired"
    assert "/tap/" in capsys.readouterr().out


def test_confirm_without_arming_does_not_sign(box):
    p = Presence(box)

    def confirm_only(url):
        def run():
            import urllib.request

            urllib.request.urlopen(url, timeout=5).read()
            human_tap.press(url, "confirm")
        threading.Thread(target=run, daemon=True).start()
        return True

    assert p.require(ACT, timeout=2, opener=confirm_only) == "expired"


def test_page_escapes_and_wrong_token_is_404(box):
    from egzos.authz.presence import Tap

    tap = Tap(ACT)
    page = tap.page(armed=False)
    assert "<b>t</b>" not in page and "&lt;b&gt;t&lt;/b&gt;" in page
    assert "<title>egzos · presence</title>" in page


def test_page_consumes_the_design_tokens_not_literal_colours():
    import re

    from egzos.authz.presence import TAP_STYLE, Tap

    page = Tap(ACT).page(armed=False)
    assert "--egz-act:" in page and "var(--egz-act)" in page  # the token file, then its use
    assert not re.search(r"#[0-9A-Fa-f]{3,8}\b", TAP_STYLE)


def test_the_default_window_is_the_contracts(box, monkeypatch):
    from egzos._types import CONTAINER_CONFIG_DEFAULTS
    from egzos.authz.presence import window_seconds

    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS", raising=False)
    # container.md §8 / _types: one default, read from the typed contract (300 s), never a copy
    assert window_seconds() == CONTAINER_CONFIG_DEFAULTS["step_up_window_seconds"] == 300
    p = Presence(box)
    assert p.require(ACT, timeout=10, opener=_person()) == "approved"
    assert _step_ups(box)[-1]["window_closes"] and p.window_open(("user", "user"))


def test_the_standalone_tap_refuses_a_post_without_origin(box):
    import urllib.error
    import urllib.request

    from egzos.authz.presence import Presence

    def no_origin(url):
        def run():
            urllib.request.urlopen(url, timeout=5).read()
            for step in ("arm", "confirm"):
                try:
                    urllib.request.urlopen(
                        urllib.request.Request(url, data=f"step={step}".encode()), timeout=5
                    )
                except urllib.error.HTTPError as e:
                    assert e.code == 403
        threading.Thread(target=run, daemon=True).start()
        return True

    assert Presence(box).require(ACT, timeout=2, opener=no_origin) == "expired"


def test_the_page_caps_long_reasons_and_long_manifests_with_reveals():
    from egzos.authz.presence import Tap

    act = {**ACT, "requester": "agent:claude-code", "reason": "r" * 600,
           "items": [{"kind": "memory", "title": f"t{i}", "trust": "x"} for i in range(15)]}
    page = Tap(act).page(armed=False)
    assert "r" * 480 + "…" in page and "<summary>Show full reason</summary>" in page
    assert page.count("<tr>") == 15 + 1 and "<summary>+ 3 more</summary>" in page  # + header
    assert "<span class=attr>agent:claude-code states:</span>" in page  # verbatim, no caps class


def test_an_armed_page_reverts_itself_after_ten_seconds():
    from egzos.authz.presence import Tap

    tap = Tap(ACT)
    assert 'http-equiv=refresh content="10"' in tap.page(armed=True)
    assert "http-equiv=refresh" not in tap.page(armed=False)


def test_the_filed_time_reads_in_local_time_like_the_other_clocks():
    from egzos.authz.presence import _clock, _local

    assert _local("2026-10-03T19:00:00Z") == _clock(1791054000.0)
    assert _local(None) == ""


def test_a_quarantined_manifest_row_carries_its_stamp():
    from egzos.authz.presence import Tap

    act = {**ACT, "blocked": "Contains a quarantined item. It cannot move.",
           "items": [{"kind": "memory", "title": "bad", "quarantined": True}]}
    page = Tap(act).page(armed=False)
    assert "<tr class=qrow>" in page and "stamp--quarantined'>quarantined</span>" in page


def test_the_page_shows_the_containers_answer_in_canonical_copy(box):
    from egzos.authz.presence import Tap

    act = {**ACT, "kind": "proposal", "dest": "org:acme", "items": [
        {"kind": "memory", "title": "t", "now": "verified", "after": "unverified", "reset": True}]}
    calls = []
    tap = Tap(act, decide=lambda o, w: calls.append((o, w)) or "the container's answer")
    tap.post("arm")
    _, page = tap.post("confirm")
    assert calls == [("approved", True)] and "the container&#x27;s answer" in page
    plain = Tap(act)
    plain.post("deny")
    assert plain.outcome == "denied"
    page = Tap(act).page(armed=False)
    assert "<th scope=col>trust now</th>" in page and "<ul class=chips aria-label=Audience>" in page
    assert "<section role=region aria-labelledby=presence-h" in page
    assert "agent-run move resets" in page


def test_canonical_outcome_strings():
    from egzos.authz.presence import outcome_text

    act = {"kind": "proposal", "dest": "org:acme",
           "items": [{"after": "unverified"}, {"after": "unverified"}]}
    assert outcome_text(act, "approved", closes=None).endswith(
        "2 items at org:acme, unverified. No window opened.")
    assert "Window open until" in outcome_text(act, "approved", closes="2026-10-03T20:00:00Z")
    assert outcome_text(act, "denied", closes=None).endswith(
        "The items never existed at org:acme. Logged. Staged bytes kept 30 days cold.")
    assert outcome_text({"kind": "item"}, "approved", closes=None).endswith(
        "Served as verified from now on.")


def test_the_window_policy_is_whole_minutes(monkeypatch):
    from egzos.authz.presence import presence_text, window_seconds

    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "90")
    assert window_seconds() == 120
    assert "opens a 2-minute window" in presence_text({**ACT}, window_seconds())


def test_an_open_window_never_turns_a_deny_into_an_approval(tmp_path, monkeypatch):
    from egzos.authz.presence import build_act
    from egzos.cli import main
    from egzos.container import OWNER

    monkeypatch.setenv("EGZOS_HOME", str(tmp_path))
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "300")
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    assert main(["init"]) == 0
    c = Container(tmp_path)
    t = c.auth.interactive_token()
    root = c.nodes.user_root()
    org = c.nodes.create("org", "acme", root, token=t, actor=OWNER, principal=t.principal)
    proj = c.nodes.create("project", "p", org, token=t, actor=OWNER, principal=t.principal)
    other = c.nodes.create("project", "q", org, token=t, actor=OWNER, principal=t.principal)
    c.auth.mint(principal="client", owner=OWNER, client="watcher", role="reader",
                scopes=[other.id], actor=OWNER, by_principal="interactive")
    item = c.store.add(body="draft", scope=proj, token=t, actor=OWNER, principal=t.principal)
    pid = c.trust.move(item, other, token=t, actor=OWNER)["proposal"]["id"]
    act = build_act(c, pid, token=t)
    p = Presence(c)
    p.record(act, via="tap", outcome="approved", windowed=True)  # a window this proposal fits
    assert p.covers(act)
    assert main(["trust", "deny", pid]) == 0
    assert c.backend.get_proposal(pid)["status"] == "denied"
    assert c.backend.get(item.id).scope == proj.id
    events = [e["event"] for e in c.ledger.tail(10)]
    assert events[-1] == "approval.deny" and "approval.execute" not in events


def test_the_tap_page_carries_the_structure_law_and_the_id_format():
    from egzos.authz.presence import TAP_STYLE, Tap, short_id

    sid = "01J7Q4N8ABCDEFGHJKMNPQM3KD"
    act = {**ACT, "subject": sid}
    page = Tap(act).page(armed=False)
    assert short_id(sid) == "01J7Q4N8 … M3KD"
    assert (f'<p class=ref>PROPOSAL <code title="{sid}">01J7Q4N8 … M3KD</code> · filed '
            "20:00:00</p>") in page  # §2.2 item 2, §5: full id on hover
    assert "<h1 tabindex=-1 autofocus>" in page  # §2.2 item 8: focus on the heading
    assert "button:active{transform:translate(var(--egz-off),var(--egz-off));box-shadow:none}" \
        in TAP_STYLE  # §7: pressed = translate by the offset, offset removed
    # §7: structural containers and acts carry the hard offset; §8: h2 keeps the heading token.
    assert ".box,.note,.alarm,button{box-shadow:var(--egz-off) var(--egz-off) 0" in TAP_STYLE
    rules = [r for r in TAP_STYLE.replace("\n", "").split("}") if "h2" in r.split("{")[0]]
    assert rules == ["h2{font-size:var(--egz-fs-4);font-weight:var(--egz-w-semibold)"]
    ref = next(r for r in TAP_STYLE.split("}") if r.lstrip().startswith(".ref,"))
    assert "--egz-tabular" in ref


def test_an_item_promotion_tap_renders_only_what_the_spec_defines():
    from egzos.authz.presence import Tap

    item = {**ACT, "kind": "item", "title": "Mark verified: x at user:self"}
    tap = Tap(item)
    page = tap.page(armed=False)
    # approve.pending has no deny act (capabilities.md §4) and no requester to state a reason;
    # its reference line and the rest are #122.
    assert "value=deny" not in page and "class=ref" not in page and " states:" not in page
    assert "Sign and approve" in page
    status, again = tap.post("deny")
    assert tap.outcome is None and "Sign and approve" in again  # a forged deny decides nothing


def test_a_dead_tap_token_gets_the_one_empty_page_and_reveals_have_44px_targets():
    from egzos.authz.presence import TAP_STYLE, empty_page

    page = empty_page()
    assert "<h1 tabindex=-1 autofocus>Nothing is waiting for you.</h1></main>" in page  # R11
    summary = next(r for r in TAP_STYLE.split("}") if r.lstrip().startswith("summary{"))
    assert "min-height:44px" in summary  # §12.1: pad the target, never the type


def test_radius_zero_is_asserted_not_left_to_the_browser():
    from egzos.authz.presence import TAP_STYLE

    assert "button,summary,.box,.note,.alarm,.chip,.stamp,table{border-radius:var(--egz-radius)}" \
        in TAP_STYLE  # §7: radius 0, from the token
    assert "button{-webkit-appearance:none;appearance:none}" in TAP_STYLE  # no native chrome


def test_no_window_opens_when_the_pressed_page_showed_none():
    """#117: the key read at render was 0; raised to 300 before the confirm, no window opens."""
    from egzos.authz.presence import Tap

    policy = [0]
    calls = []
    tap = Tap(ACT, decide=lambda o, w: calls.append((o, w)) or "done", window=lambda: policy[0])
    tap.post("arm")
    policy[0] = 300
    tap.post("confirm")
    assert calls == [("approved", False)]


def test_a_failed_act_reverts_to_ready_with_the_error_line_and_a_lapse_says_nothing():
    from egzos.authz.presence import Tap

    def broken(outcome, windowed):
        raise RuntimeError("the container did not answer")

    tap = Tap(ACT, decide=broken)
    tap.post("arm")
    status, page = tap.post("confirm")
    # R9 error: back to ready, §13 `act.error`, the page still live for another try.
    assert tap.outcome is None and "Sign and approve" in page
    error = "That didn&#x27;t go through. Nothing changed. Try again."
    assert f"<p class=alarm role=status>{error}</p>" in page
    assert tap.live(f"/tap/{tap.token}")
    status, page = tap.post("confirm")  # never armed: reverts, with no invented line
    assert "Sign and approve" in page and "class=note" not in page and "class=alarm" not in page


def test_a_busy_store_on_the_tap_answers_503_on_the_same_page_and_stays_live():
    import urllib.error
    import urllib.request
    from http.server import HTTPServer

    from egzos._types import StorageBusy
    from egzos.authz.presence import Tap

    answers = [StorageBusy("driver text: lock held"), RuntimeError("no"), "done"]

    def decide(outcome, windowed):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    tap = Tap(ACT, decide=decide)
    httpd = HTTPServer(("127.0.0.1", 0), tap.handler())
    host = f"127.0.0.1:{httpd.server_address[1]}"
    url = f"http://{host}/tap/{tap.token}"

    def press(step):  # one request through the loopback handler, as the browser sends it
        t = threading.Thread(target=httpd.handle_request, daemon=True)
        t.start()
        req = urllib.request.Request(url, data=f"step={step}".encode(),
                                     headers={"Origin": f"http://{host}"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                out = r.status, r.headers.get("Retry-After"), r.read().decode()
        except urllib.error.HTTPError as e:
            out = e.code, e.headers.get("Retry-After"), e.read().decode()
        t.join(5)
        return out

    error = ("<p class=alarm role=status>That didn&#x27;t go through. Nothing changed. "
             "Try again.</p>")
    try:
        press("arm")
        status, retry, page = press("confirm")  # rest.md §3 `busy`, R9's row and words
        assert (status, retry) == (503, "1") and error in page and "lock held" not in page
        assert tap.outcome is None and "Sign and approve" in page and tap.live(f"/tap/{tap.token}")
        press("arm")
        status, retry, page = press("confirm")  # any other failure: 200, as before
        assert (status, retry) == (200, None) and error in page
        press("arm")
        status, _, page = press("confirm")  # a later press goes through
        assert status == 200 and "done" in page and tap.outcome == "approved"
    finally:
        httpd.server_close()


def test_a_failed_act_is_on_the_chain_closes_its_window_and_prints_its_error_inert(box, capsys):
    p = Presence(box)

    def fails(outcome, windowed, closes):
        raise OSError("disk went away\x1b[2J\u3164\ufe01\U000e0041 ❤\ufe0f می\u200cخواهم")

    # The person signs (window mode); the act fails; nobody signs again before the timeout.
    assert p.require(ACT, timeout=3, opener=_person(), decide=fails) == "expired"
    outcomes = [d["outcome"] for d in _step_ups(box)]
    assert outcomes[-3:] == ["approved", "closed", "expired"]
    failed = _step_ups(box)[-2]
    assert failed["reason"] == "act failed" and failed["error"] == "OSError"
    assert not p.window_open(("user", "user"))  # a failed act never leaves a window open
    err = capsys.readouterr().err
    assert "That didn't go through. Nothing changed." in err
    # The error line shows control and invisible characters as escapes and keeps ordinary text.
    assert "(disk went away\\x1b[2J\\u3164\\ufe01\\U000e0041 ❤\ufe0f می\u200cخواهم)" in err
