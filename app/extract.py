import argparse
import asyncio
import csv
import json
import os
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta, tzinfo
from typing import Iterable, List, Optional, Sequence

import dateutil.parser
import pytz
import discord
from discord import Intents


@dataclass
class MessageRow:
    timestamp: str
    guild_id: int
    channel_id: int
    channel_name: str
    message_id: int
    author_id: int
    content: str
    attachments: List[str]
    jump_url: str


def _parse_tzinfo(tz: Optional[str]) -> Optional[tzinfo]:
    if not tz:
        return None
    # Offset like +09:00 or -0530
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})?", tz)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hh = int(m.group(2))
        mm = int(m.group(3) or 0)
        return timezone(sign * timedelta(hours=hh, minutes=mm))
    # Named zone like Asia/Tokyo
    try:
        return pytz.timezone(tz)  # type: ignore[return-value]
    except Exception:
        raise ValueError(f"Unknown timezone: {tz}")


def parse_date(d: Optional[str], tz: Optional[str] = None) -> Optional[datetime]:
    if not d:
        return None
    dt = dateutil.parser.isoparse(d)
    # If no tzinfo provided by input, assume specified tz (or UTC if none)
    if dt.tzinfo is None:
        tzinfo = _parse_tzinfo(tz) or timezone.utc
        if isinstance(tzinfo, pytz.BaseTzInfo):  # type: ignore[attr-defined]
            dt = tzinfo.localize(dt).astimezone(timezone.utc)
        else:
            dt = dt.replace(tzinfo=tzinfo).astimezone(timezone.utc)
    else:
        # Normalize to UTC
        dt = dt.astimezone(timezone.utc)
    return dt


def to_csv(rows: Sequence[MessageRow], path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "timestamp",
                "guild_id",
                "channel_id",
                "channel_name",
                "message_id",
                "author_id",
                "content",
                "attachments",
                "jump_url",
            ],
        )
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    "timestamp": r.timestamp,
                    "guild_id": r.guild_id,
                    "channel_id": r.channel_id,
                    "channel_name": r.channel_name,
                    "message_id": r.message_id,
                    "author_id": r.author_id,
                    "content": r.content,
                    "attachments": json.dumps(r.attachments, ensure_ascii=False),
                    "jump_url": r.jump_url,
                }
            )


def to_json(rows: Sequence[MessageRow], path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump([r.__dict__ for r in rows], f, ensure_ascii=False, indent=2)


async def fetch_messages(
    client: discord.Client,
    guild_id: int,
    target_user_id: Optional[int],
    target_username: Optional[str],
    discriminator: Optional[int],
    channels: Optional[List[int]],
    after: Optional[datetime],
    before: Optional[datetime],
    *,
    logger: Optional[logging.Logger] = None,
    progress_every: int = 200,
    no_threads: bool = False,
) -> List[MessageRow]:
    log = logger or logging.getLogger("extract")
    guild = client.get_guild(guild_id)
    if guild is None:
        raise RuntimeError(f"Guild not found or bot not in guild: {guild_id}")

    # Resolve username to user id if needed
    resolved_user_id: Optional[int] = target_user_id
    if resolved_user_id is None and target_username:
        # Try cache first
        log.debug("Resolving username from cache: %s (#%s)", target_username, discriminator)
        member = discord.utils.get(guild.members, name=target_username)
        if member is None and discriminator is not None:
            member = discord.utils.get(
                guild.members, name=target_username, discriminator=str(discriminator)
            )
        if member is not None:
            resolved_user_id = member.id

    if resolved_user_id is None and target_username:
        # Fallback to API fetch of members (chunking)
        log.info("Fetching members to resolve username… this may take time on large guilds")
        try:
            async for m in guild.fetch_members(limit=None):
                if m.name == target_username and (
                    discriminator is None or m.discriminator == str(discriminator)
                ):
                    resolved_user_id = m.id
                    break
        except Exception as e:
            log.warning("Failed to fetch members for resolution: %s", e)

    # If no specific target set (e.g., --stats mode), keep None to collect all

    # Build target channels list. Include TextChannel and ForumChannel by default.
    target_channels: List[discord.abc.GuildChannel] = []
    if channels:
        for cid in channels:
            c = guild.get_channel(cid)
            if c is not None:
                target_channels.append(c)
            else:
                log.warning("Channel id not found or not visible: %s", cid)
    else:
        # Include text channels
        target_channels.extend(list(guild.text_channels))
        # Include forum channels if available
        forum_list = getattr(guild, "forum_channels", [])
        try:
            forum_list = list(forum_list)
        except Exception:
            forum_list = []
        target_channels.extend(forum_list)

    rows: List[MessageRow] = []
    tch_list = list(target_channels)
    log.info(
        "Starting scan: guild=%s channels=%d after=%s before=%s target_user=%s",
        guild_id,
        len(tch_list),
        after.isoformat() if after else None,
        before.isoformat() if before else None,
        resolved_user_id,
    )

    async def collect_from_history(channel: discord.abc.Messageable):
        nonlocal rows
        scanned = 0
        matched = 0
        kwargs = {}
        if after:
            kwargs["after"] = after
        if before:
            kwargs["before"] = before
        try:
            cname = getattr(channel, "name", None) or f"thread:{getattr(channel, 'id', 'unknown')}"
            log.debug("[history] start %s", cname)
            async for msg in channel.history(limit=None, oldest_first=True, **kwargs):  # type: ignore[arg-type]
                scanned += 1
                if msg.author and (resolved_user_id is None or msg.author.id == resolved_user_id):
                    matched += 1
                    rows.append(
                        MessageRow(
                            timestamp=msg.created_at.replace(tzinfo=timezone.utc).isoformat(),
                            guild_id=msg.guild.id if msg.guild else guild_id,
                            channel_id=msg.channel.id,
                            channel_name=getattr(msg.channel, "name", "(thread)") or "",
                            message_id=msg.id,
                            author_id=msg.author.id,
                            content=msg.content or "",
                            attachments=[a.url for a in msg.attachments],
                            jump_url=msg.jump_url,
                        )
                    )
                if scanned % max(1, progress_every) == 0:
                    log.info("[progress] %s scanned=%d matched=%d", cname, scanned, matched)
            log.info("[done] %s scanned=%d matched=%d", cname, scanned, matched)
        except discord.Forbidden:
            log.warning("[skip] Forbidden: %s", getattr(channel, "name", getattr(channel, "id", "unknown")))
        except discord.HTTPException as e:
            log.warning(
                "[warn] HTTPException on %s: %s",
                getattr(channel, "name", getattr(channel, "id", "unknown")),
                e,
            )

    async def handle_text_channel(ch: discord.TextChannel):
        log.info(
            "[channel] #%s (%s) — scanning base%s",
            getattr(ch, "name", ch.id),
            ch.id,
            " (threads disabled)" if no_threads else " and threads",
        )

        async def iter_threads():
            # Active threads
            try:
                active = list(ch.threads)
            except Exception:
                active = []
            for t in active:
                yield t
            # Archived threads
            if not no_threads:
                try:
                    async for t in ch.archived_threads(limit=None):
                        yield t
                except Exception as e:
                    log.debug(
                        "archived_threads not available or failed on #%s: %s",
                        getattr(ch, "name", ch.id),
                        e,
                    )

        # base channel
        await collect_from_history(ch)
        # threads
        async for t in iter_threads():
            await collect_from_history(t)

    async def handle_forum_channel(ch: "discord.ForumChannel"):
        log.info(
            "[forum] #%s (%s) — scanning posts%s",
            getattr(ch, "name", ch.id),
            ch.id,
            " (threads disabled)" if no_threads else "",
        )
        if no_threads:
            log.info("[forum] skipping threads due to --no-threads: %s", getattr(ch, "name", ch.id))
            return

        async def iter_threads():
            # Active threads (posts)
            try:
                active = list(ch.threads)
            except Exception:
                active = []
            for t in active:
                yield t
            # Archived posts
            try:
                async for t in ch.archived_threads(limit=None):
                    yield t
            except Exception as e:
                log.debug(
                    "forum archived_threads failed on #%s: %s",
                    getattr(ch, "name", ch.id),
                    e,
                )

        async for t in iter_threads():
            await collect_from_history(t)

    for ch in tch_list:
        # Direct thread ID support
        if isinstance(ch, discord.Thread):
            await collect_from_history(ch)
            continue
        if isinstance(ch, discord.TextChannel):
            await handle_text_channel(ch)
        else:
            # ForumChannel support (if present in this discord.py version)
            ForumChannel = getattr(discord, "ForumChannel", None)
            if ForumChannel and isinstance(ch, ForumChannel):
                await handle_forum_channel(ch)

    return rows


async def main_async(args):
    intents = Intents.none()
    intents.guilds = True
    intents.members = True
    intents.message_content = True
    intents.messages = True

    client = discord.Client(intents=intents)

    ready_fut = asyncio.get_event_loop().create_future()

    @client.event
    async def on_ready():
        if not ready_fut.done():
            ready_fut.set_result(True)

    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_BOT_TOKEN is not set")

    # Log in and connect in the background; proceed after on_ready fires.
    await client.login(token)
    connect_task = asyncio.create_task(client.connect(reconnect=True))
    try:
        await ready_fut
        log = logging.getLogger("extract")
        log.info("Bot ready. User: %s (%s)", client.user, getattr(client.user, 'id', None))
        # Optional: just list channels and exit
        if getattr(args, 'list_channels', False):
            guild = client.get_guild(args.guild)
            if guild is None:
                raise RuntimeError(f"Guild not found or bot not in guild: {args.guild}")
            for ch in guild.text_channels:
                log.info("channel: %s (%s)", ch.name, ch.id)
            log.info("Use --channels to restrict targets")
            await client.close()
            return

        try:
            rows = await fetch_messages(
                client=client,
                guild_id=args.guild,
                target_user_id=args.user_id,
                target_username=args.username,
                discriminator=args.discriminator,
                channels=args.channels,
                after=parse_date(args.after, args.tz),
                before=parse_date(args.before, args.tz),
                logger=log,
                progress_every=args.progress_every,
                no_threads=getattr(args, "no_threads", False),
            )
        except Exception:
            log.exception("Failed while fetching messages")
            raise

        # Stats mode: aggregate per author
        if getattr(args, "stats", False):
            from collections import Counter

            counts = Counter()
            names: dict[int, str] = {}
            for r in rows:
                counts[r.author_id] += 1
            guild = client.get_guild(args.guild)
            if guild:
                for mid in counts.keys():
                    member = guild.get_member(mid)
                    if member:
                        names[mid] = f"{member.name}#{member.discriminator}"
            os.makedirs(args.out_dir, exist_ok=True)
            stats_path = os.path.join(args.out_dir, "author_stats.csv")
            with open(stats_path, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["author_id", "name", "count"])
                for aid, cnt in counts.most_common():
                    w.writerow([aid, names.get(aid, ""), cnt])
            log.info("stats written: %s (unique authors=%d)", stats_path, len(counts))
        else:
            os.makedirs(args.out_dir, exist_ok=True)
            if "csv" in args.out:
                to_csv(rows, os.path.join(args.out_dir, "messages.csv"))
            if "json" in args.out:
                to_json(rows, os.path.join(args.out_dir, "messages.json"))
            log.info("done: %d messages", len(rows))
        await client.close()
    finally:
        # Ensure the background connect task stops.
        if not connect_task.done():
            connect_task.cancel()
            try:
                await connect_task
            except asyncio.CancelledError:
                pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Extract a user's messages in a guild")
    p.add_argument("--guild", type=int, required=True, help="Guild (server) ID")
    grp = p.add_mutually_exclusive_group(required=False)
    grp.add_argument("--user-id", type=int, help="Target user ID")
    grp.add_argument("--username", type=str, help="Target username")
    p.add_argument("--discriminator", type=int, default=None, help="Discriminator (0 for new-style)")
    p.add_argument("--channels", type=int, nargs="*", help="Restrict to channel IDs")
    p.add_argument("--after", type=str, help="ISO date/time or YYYY-MM-DD")
    p.add_argument("--before", type=str, help="ISO date/time or YYYY-MM-DD")
    p.add_argument("--out", type=str, nargs="+", default=["csv"], choices=["csv", "json"], help="Output formats")
    p.add_argument("--out-dir", type=str, default="outputs")
    p.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=[
            "DEBUG",
            "INFO",
            "WARNING",
            "ERROR",
            "CRITICAL",
            "debug",
            "info",
            "warning",
            "error",
            "critical",
        ],
        help="Console log level",
    )
    p.add_argument("--progress-every", type=int, default=200, help="Log progress every N scanned messages")
    p.add_argument("--no-threads", action="store_true", help="Skip scanning threads (active/archived)")
    p.add_argument("--list-channels", action="store_true", help="List accessible text channels and exit")
    p.add_argument("--tz", type=str, default=None, help="Interpret naive dates in this timezone (e.g., Asia/Tokyo or +09:00)")
    p.add_argument("--stats", action="store_true", help="Count messages per author in scope and export CSV")
    return p


def main():
    parser = build_parser()
    args = parser.parse_args()
    # Validate target selection unless using list/stats modes
    if not args.list_channels and not args.stats and not (args.user_id or args.username):
        parser.error("one of --user-id or --username is required unless --list-channels or --stats is used")
    # Configure logging early
    level = str(args.log_level).upper()
    # Root config (may be a no-op if already configured by env)
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    # Ensure our logger is visible even if basicConfig was previously set
    logger = logging.getLogger("extract")
    logger.setLevel(getattr(logging, level, logging.INFO))
    if not logger.handlers:
        _h = logging.StreamHandler()
        _h.setLevel(getattr(logging, level, logging.INFO))
        _h.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s"))
        logger.addHandler(_h)
    # Avoid duplicate logs via root handlers
    logger.propagate = False
    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
