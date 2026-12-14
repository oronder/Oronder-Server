"""Changing a character in Foundry from Discord: hit points, rests,
conditions, using an item and ending a turn.

These only work while Foundry is open. The change is made by a logged-in
Foundry client whose user may edit the character -- a GM, or the character's
owner -- and is refused when nobody like that is connected (see
SocketNamespace.act). On the Discord side a player can act on their own
characters and a GM on anyone's.
"""

from discord import ApplicationContext, AutocompleteContext, Embed, EmbedFooter

from characters import (
    Character,
    character_for_autocomplete,
    character_names,
    commands_for,
    find_character,
)
from database.guild_settings_table import GuildSettingsTable
from groups.autocomplete import character_not_found, search
from models.actor import Actor
from routers.socket_namespace import SocketNamespace
from utils import getLogger

logger = getLogger(__name__)

HP_MODES = {"damage": "Damage", "heal": "Healing", "temp": "Temporary Hit Points"}
REST_KINDS = {"short": "Short Rest", "long": "Long Rest"}

# Item types that are part of what a character is rather than something to use.
_NOT_USABLE = {"class", "subclass", "background", "race", "container", "backpack"}

no_conditions = ["Open Foundry to list its conditions"]
dnd5e_only = "This command is only available for dnd5e characters."


def is_gm(interaction) -> bool:
    """Whether the member behind this interaction has the server's GM role."""
    guild_settings = GuildSettingsTable.lookup(interaction.guild_id)
    if not guild_settings or not interaction.guild:
        return False
    gm_role = interaction.guild.get_role(guild_settings.gm_role_id)
    return gm_role is not None and gm_role in getattr(interaction.user, "roles", [])


def sheet_actor_autocomplete(ctx: AutocompleteContext):
    """The caller's characters, or every character for a GM."""
    return (
        character_names(
            ctx.interaction.user.id,
            ctx.interaction.guild_id,
            ctx.value,
            gm=is_gm(ctx.interaction),
        )
        or character_not_found
    )


def usable_items(character: Character | None) -> list:
    if not isinstance(character, Actor):
        return []
    return [i for i in character.details.items if i.type not in _NOT_USABLE]


def use_autocomplete(ctx: AutocompleteContext):
    character = character_for_autocomplete(
        ctx.options.get("character"),
        ctx.interaction.user.id,
        ctx.interaction.guild_id,
        gm=is_gm(ctx.interaction),
    )
    if character is None:
        return character_not_found
    return search(ctx.value, sorted({i.name for i in usable_items(character)}), sorted)


def condition_autocomplete(ctx: AutocompleteContext):
    statuses = ctx.bot.socket_namespace.guild_statuses.get(ctx.interaction.guild_id)
    if not statuses:
        return no_conditions
    return search(ctx.value, sorted({s["name"] for s in statuses}), sorted)


def hp_text(hp: dict) -> str:
    temp = f" (+{hp['temp']} temp)" if hp.get("temp") else ""
    return f"{hp.get('value', 0)}/{hp.get('max', 0)}{temp}"


def hp_change_text(result: dict) -> str:
    return f"HP {hp_text(result['before'])} → {hp_text(result['hp'])}"


def use_lines(result: dict) -> list[str]:
    lines = []
    if slot := result.get("slot"):
        lines.append(f"{slot['label']} spell slots left: {slot['value']}/{slot['max']}")
    if result.get("destroyed"):
        lines.append("That was the last one.")
    elif uses := result.get("uses"):
        lines.append(f"Uses left: {uses['value']}/{uses['max']}")
    if result.get("concentrating"):
        lines.append("Now concentrating.")
    return lines


async def _change(
    ctx: ApplicationContext,
    socket_namespace: SocketNamespace,
    character_name: str,
    payload: dict,
    dnd5e: bool = False,
) -> tuple[Character | None, dict | None]:
    """Find the character, have Foundry carry out `payload` on it, and return
    the character with Foundry's answer. Anything that goes wrong has already
    been reported to the caller, and the answer is None."""
    gm = is_gm(ctx.interaction)
    character, error = find_character(character_name, ctx.user.id, ctx.guild_id, gm)
    if error:
        await ctx.respond(**error)
        return None, None

    if dnd5e and commands_for(character):
        await ctx.respond(dnd5e_only, ephemeral=True)
        return None, None

    # Checked before deferring so the reason can be shown privately.
    if reason := socket_namespace.cannot_act(ctx.guild_id, character.discord_ids):
        await ctx.respond(reason, ephemeral=True)
        return None, None

    await ctx.defer()
    result = await socket_namespace.act(
        ctx.guild_id,
        character.discord_ids,
        {
            **payload,
            "actor_id": character.id,
            "discord_id": str(ctx.user.id),
            "gm": gm,
        },
    )
    if error := result.get("error"):
        logger.warning(f"{ctx.guild_id}: {payload.get('type')}: {error}")
        await ctx.respond(f"⚠️ {str(error)[:1900]}")
        return None, None
    return character, result


def _embed(character: Character, heading: str, body: str) -> Embed:
    embed = Embed(footer=EmbedFooter(character.name, character.portrait_url or None))
    embed.add_field(name=heading[:256], value=(body or "​")[:1024])
    return embed


async def hp(
    ctx: ApplicationContext,
    character: str,
    change: str,
    amount: int,
    socket_namespace: SocketNamespace,
):
    actor, result = await _change(
        ctx,
        socket_namespace,
        character,
        {"type": "hp", "mode": change, "amount": amount},
    )
    if result is None:
        return
    await ctx.respond(
        embed=_embed(actor, f"{amount} {HP_MODES[change]}", hp_change_text(result))
    )


async def rest(
    ctx: ApplicationContext,
    character: str,
    kind: str,
    hit_dice: int,
    socket_namespace: SocketNamespace,
):
    actor, result = await _change(
        ctx,
        socket_namespace,
        character,
        {"type": "rest", "kind": kind, "hit_dice": hit_dice if kind == "short" else 0},
        dnd5e=True,
    )
    if result is None:
        return
    lines = [hp_change_text(result)]
    if result.get("hit_dice"):
        lines.append(f"Hit dice spent: {result['hit_dice']}")
    await ctx.respond(embed=_embed(actor, REST_KINDS[kind], "\n".join(lines)))


async def condition(
    ctx: ApplicationContext,
    character: str,
    condition_name: str,
    remove: bool,
    socket_namespace: SocketNamespace,
):
    statuses = socket_namespace.guild_statuses.get(ctx.guild_id) or []
    status = next((s for s in statuses if s["name"] == condition_name), None)
    if status is None and statuses:
        await ctx.respond(
            **logger.err_msg(f"Unknown condition **{condition_name}**.", ctx.guild_id)
        )
        return

    actor, result = await _change(
        ctx,
        socket_namespace,
        character,
        # With no list to check against (nobody logged in) _change reports why.
        {
            "type": "condition",
            "status_id": status and status["id"],
            "active": not remove,
        },
    )
    if result is None:
        return
    name = result.get("condition") or condition_name
    current = ", ".join(result.get("statuses") or []) or "None"
    await ctx.respond(
        embed=_embed(
            actor,
            f"No longer {name}" if remove else name,
            f"Conditions: {current}",
        )
    )


async def use(
    ctx: ApplicationContext,
    character: str,
    item_name: str,
    spell_level: int | None,
    socket_namespace: SocketNamespace,
):
    gm = is_gm(ctx.interaction)
    actor, error = find_character(character, ctx.user.id, ctx.guild_id, gm)
    if error:
        await ctx.respond(**error)
        return
    if commands_for(actor):
        await ctx.respond(dnd5e_only, ephemeral=True)
        return
    item = next((i for i in usable_items(actor) if i.name == item_name), None)
    if item is None:
        await ctx.respond(
            **logger.err_msg(f"{actor.name} has no **{item_name}**.", ctx.guild_id)
        )
        return

    payload = {"type": "use", "item_id": item.id}
    if spell_level and item.type == "spell":
        payload["spell_level"] = spell_level

    actor, result = await _change(ctx, socket_namespace, character, payload, dnd5e=True)
    if result is None:
        return
    await ctx.respond(
        embed=_embed(
            actor,
            f"{actor.name} uses {result.get('name') or item_name}",
            "\n".join(use_lines(result)),
        )
    )


async def end_turn(
    ctx: ApplicationContext, character: str, socket_namespace: SocketNamespace
):
    actor, result = await _change(
        ctx, socket_namespace, character, {"type": "end_turn"}
    )
    if result is None:
        return
    following = f"**{result['next']}** is up." if result.get("next") else ""
    await ctx.respond(embed=_embed(actor, f"{actor.name} ends their turn", following))
