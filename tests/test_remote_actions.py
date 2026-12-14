"""Changes asked for from Discord only reach a Foundry client whose user may
edit the character: a GM, or one of its owners."""

import asyncio

import socketio

# The app's own import order: these modules import each other, and starting
# anywhere else leaves one of them half initialised.
import discord_client  # noqa: F401
from groups import sheet
from routers import socket_namespace
from routers.socket_namespace import (
    MODULE_TOO_OLD,
    NOBODY_CONNECTED,
    NOBODY_PERMITTED,
    SocketNamespace,
)

GUILD = 1
OWNER, OTHER_PLAYER = 111, 222
PLAYER_ROLE, GM_ROLE = 1, 4


def namespace(*clients) -> SocketNamespace:
    """A namespace with one connection per client: None for a module too old
    to say hello, else (foundry role, discord id)."""
    ns = SocketNamespace.__new__(SocketNamespace)
    ns.guilds_to_sids = {GUILD: []}
    ns.sid_to_guild = {}
    ns.sid_info = {}
    ns.guild_statuses = {}
    for n, client in enumerate(clients):
        sid = f"sid{n}"
        ns.guilds_to_sids[GUILD].append(sid)
        ns.sid_to_guild[sid] = GUILD
        if client is not None:
            role, discord_id = client
            asyncio.run(ns.on_hello(sid, {"role": role, "discord_id": discord_id}))
    return ns


def test_nobody_logged_in():
    assert namespace().cannot_act(GUILD, [OWNER]) == NOBODY_CONNECTED


def test_old_module_is_told_to_update():
    assert namespace(None).cannot_act(GUILD, [OWNER]) == MODULE_TOO_OLD


def test_another_player_may_not_act():
    ns = namespace((PLAYER_ROLE, str(OTHER_PLAYER)))
    assert ns.permitted_sid(GUILD, [OWNER]) is None
    assert ns.cannot_act(GUILD, [OWNER]) == NOBODY_PERMITTED


def test_unmapped_player_may_not_act():
    ns = namespace((PLAYER_ROLE, None))
    assert ns.cannot_act(GUILD, [OWNER]) == NOBODY_PERMITTED
    assert ns.cannot_act(GUILD, []) == NOBODY_PERMITTED


def test_owner_may_act():
    ns = namespace((PLAYER_ROLE, str(OTHER_PLAYER)), (PLAYER_ROLE, str(OWNER)))
    assert ns.permitted_sid(GUILD, [OWNER]) == "sid1"
    assert ns.cannot_act(GUILD, [OWNER]) is None


def test_gm_is_preferred_over_the_owner():
    ns = namespace((PLAYER_ROLE, str(OWNER)), (GM_ROLE, None))
    assert ns.permitted_sid(GUILD, [OWNER]) == "sid1"


def test_disconnecting_withdraws_permission():
    ns = namespace((GM_ROLE, None))
    ns.on_disconnect("sid0")
    assert ns.cannot_act(GUILD, [OWNER]) == NOBODY_CONNECTED


def test_hello_from_an_unknown_connection_is_ignored():
    ns = namespace()
    asyncio.run(ns.on_hello("stranger", {"role": GM_ROLE}))
    assert ns.sid_info == {}


def test_hello_keeps_the_worlds_conditions():
    ns = namespace((GM_ROLE, None))
    asyncio.run(
        ns.on_hello(
            "sid0",
            {"role": GM_ROLE, "statuses": [{"id": "prone", "name": "Prone"}, "junk"]},
        )
    )
    assert ns.guild_statuses[GUILD] == [{"id": "prone", "name": "Prone"}]


class FakeSio:
    def __init__(self, answer=None, timeout=False):
        self.answer, self.timeout, self.calls = answer, timeout, []

    async def call(self, event, payload, to, timeout):
        self.calls.append((event, payload, to))
        if self.timeout:
            raise socketio.exceptions.TimeoutError()
        return self.answer


def act(ns, sio, monkeypatch, owners=(OWNER,)):
    monkeypatch.setattr(socket_namespace, "sio", sio)
    return asyncio.run(ns.act(GUILD, list(owners), {"type": "hp"}))


def test_act_goes_to_the_permitted_client(monkeypatch):
    sio = FakeSio({"hp": {"value": 1, "max": 2, "temp": 0}})
    ns = namespace((PLAYER_ROLE, str(OTHER_PLAYER)), (PLAYER_ROLE, str(OWNER)))
    assert act(ns, sio, monkeypatch) == sio.answer
    assert sio.calls == [("act", {"type": "hp"}, "sid1")]


def test_act_is_not_sent_without_permission(monkeypatch):
    sio = FakeSio({})
    ns = namespace((PLAYER_ROLE, str(OTHER_PLAYER)))
    assert act(ns, sio, monkeypatch) == {"error": NOBODY_PERMITTED}
    assert sio.calls == []


def test_act_reports_a_timeout(monkeypatch):
    ns = namespace((GM_ROLE, None))
    result = act(ns, FakeSio(timeout=True), monkeypatch)
    assert result == {"error": "Foundry did not answer in time."}


def test_roll_prefers_the_player_who_asked(monkeypatch):
    sent = []

    class Sio:
        async def emit(self, event, payload, to, callback):
            sent.append(to)

    monkeypatch.setattr(socket_namespace, "sio", Sio())
    ns = namespace((PLAYER_ROLE, str(OTHER_PLAYER)), (PLAYER_ROLE, str(OWNER)), None)
    assert asyncio.run(ns.send_roll(GUILD, {"discord_id": str(OWNER)}))
    # Module versions without hello still get rolls, on the first connection.
    assert asyncio.run(namespace(None).send_roll(GUILD, {"discord_id": str(OWNER)}))
    assert sent == ["sid1", "sid0"]


def test_hp_text():
    result = {
        "before": {"value": 20, "max": 30, "temp": 5},
        "hp": {"value": 18, "max": 30, "temp": 0},
    }
    assert sheet.hp_change_text(result) == "HP 20/30 (+5 temp) → 18/30"


def test_use_lines():
    assert sheet.use_lines(
        {
            "slot": {"label": "Level 3", "value": 1, "max": 3},
            "uses": {"value": 2, "max": 4},
            "concentrating": True,
        }
    ) == ["Level 3 spell slots left: 1/3", "Uses left: 2/4", "Now concentrating."]
    assert sheet.use_lines({"destroyed": True, "uses": {"value": 0, "max": 1}}) == [
        "That was the last one."
    ]
    assert sheet.use_lines({"name": "Rope"}) == []
