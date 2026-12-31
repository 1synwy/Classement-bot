from datetime import datetime, timezone

import discord


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def seconds_between(start: str, end: datetime | None = None) -> int:
    started = datetime.fromisoformat(start)
    ended = end or datetime.now(timezone.utc)
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return max(0, int((ended - started).total_seconds()))


class VoiceTracker:
    def __init__(self, bot) -> None:
        self.bot = bot

    async def ensure_config(self, guild_id: int) -> dict:
        await self.bot.db.execute(
            "INSERT OR IGNORE INTO guild_config(guild_id) VALUES (?)", (guild_id,)
        )
        row = await self.bot.db.fetchone(
            "SELECT * FROM guild_config WHERE guild_id=?", (guild_id,)
        )
        return dict(row)

    async def is_excluded(self, member: discord.Member, channel: discord.VocalGuildChannel | None) -> bool:
        if not channel:
            return True
        config = await self.ensure_config(member.guild.id)
        if getattr(member.guild, "afk_channel", None) and channel.id == member.guild.afk_channel.id:
            return True
        if await self.bot.db.fetchone(
            "SELECT 1 FROM exclusions WHERE guild_id=? AND kind='channel' AND target_id=?",
            (member.guild.id, channel.id),
        ):
            return True
        if channel.category_id and await self.bot.db.fetchone(
            "SELECT 1 FROM exclusions WHERE guild_id=? AND kind='category' AND target_id=?",
            (member.guild.id, channel.category_id),
        ):
            return True
        if await self.bot.db.fetchone(
            "SELECT 1 FROM exclusions WHERE guild_id=? AND kind='role' AND target_id IN ({})".format(
                ",".join("?" for _ in member.roles)
            ),
            tuple([member.guild.id] + [role.id for role in member.roles]),
        ):
            return True
        if not config["count_solo"]:
            others = sum(1 for m in channel.members if not m.bot)
            if others <= 1:
                return True
        if member.voice and member.voice.mute and not config["count_muted"]:
            return True
        if member.voice and member.voice.self_deaf and not config["count_deafened"]:
            return True
        return False

    async def start(
        self,
        member: discord.Member,
        channel: discord.VocalGuildChannel,
        *,
        announce: bool = True,
    ) -> None:
        if member.bot:
            return
        if not await self.is_excluded(member, channel):
            now = iso_now()
            await self.bot.db.execute(
                """INSERT OR IGNORE INTO active_sessions
                   (guild_id,user_id,channel_id,joined_at)
                   VALUES (?,?,?,?)""",
                (member.guild.id, member.id, channel.id, now),
            )
            await self.bot.db.execute(
                "INSERT OR IGNORE INTO member_stats(guild_id,user_id,display_name) VALUES (?,?,?)",
                (member.guild.id, member.id, member.display_name),
            )
            await self.update_state_fields(member)
            record_service = getattr(self.bot, "record_service", None)
            if record_service:
                await record_service.refresh_community(
                    member.guild.id,
                    announce=announce,
                    changed_at=datetime.now(timezone.utc) if announce else None,
                )

    async def stop(self, guild_id: int, user_id: int) -> None:
        left = iso_now()
        async with self.bot.db.transaction() as connection:
            async with connection.execute(
                "SELECT * FROM active_sessions WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                return
            duration = seconds_between(row["joined_at"])
            extra = await self.feature_seconds(row, left)
            end = datetime.fromisoformat(left)
            camera_segment = max(
                row["camera_segment_max"] or 0,
                seconds_between(row["camera_record_since"], end)
                if row["camera_record_since"] else 0,
            )
            stream_segment = max(
                row["stream_segment_max"] or 0,
                seconds_between(row["stream_record_since"], end)
                if row["stream_record_since"] else 0,
            )
            await connection.execute(
                """INSERT INTO voice_sessions
                   (guild_id,user_id,channel_id,joined_at,left_at,muted_seconds,
                    deafen_seconds,camera_seconds,stream_seconds)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (guild_id, user_id, row["channel_id"], row["joined_at"], left,
                 extra["muted"], extra["deafen"], extra["camera"], extra["stream"]),
            )
            await connection.execute(
                """UPDATE member_stats SET
                   total_seconds=total_seconds+?,
                   session_count=session_count+1,
                   longest_session=MAX(longest_session,?),
                   muted_seconds=muted_seconds+?,
                   stream_seconds=stream_seconds+?,
                   camera_seconds=camera_seconds+?
                   WHERE guild_id=? AND user_id=?""",
                (duration, duration, extra["muted"], extra["stream"], extra["camera"], guild_id, user_id),
            )
            await connection.execute(
                "DELETE FROM active_sessions WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            )
        record_service = getattr(self.bot, "record_service", None)
        if record_service:
            await record_service.session_finished(
                guild_id,
                user_id,
                row["joined_at"],
                left,
                camera_segment=camera_segment,
                stream_segment=stream_segment,
            )

    async def feature_seconds(self, row, left: str) -> dict[str, int]:
        result = {"muted": 0, "deafen": 0, "camera": 0, "stream": 0}
        end = datetime.fromisoformat(left)
        for column in result:
            since = row[f"{column}_since"]
            if since:
                result[column] = seconds_between(since, end)
        return result

    async def update_state_fields(self, member: discord.Member) -> None:
        row = await self.bot.db.fetchone(
            "SELECT * FROM active_sessions WHERE guild_id=? AND user_id=?",
            (member.guild.id, member.id),
        )
        if not row:
            return
        voice = member.voice
        if not voice:
            return
        now = iso_now()
        updates = {}
        feature_ended = {"camera": 0, "stream": 0}
        for attr, column in (
            ("mute", "muted_since"),
            ("self_deaf", "deafen_since"),
            ("self_video", "camera_since"),
        ):
            active = bool(getattr(voice, attr, False))
            if active and not row[column]:
                updates[column] = now
                if column == "camera_since":
                    updates["camera_record_since"] = now
            elif active and column == "camera_since" and not row["camera_record_since"]:
                updates["camera_record_since"] = now
            elif not active and row[column]:
                if column == "camera_since":
                    feature_ended["camera"] = seconds_between(
                        row["camera_record_since"], datetime.fromisoformat(now)
                    ) if row["camera_record_since"] else 0
                    updates["camera_segment_max"] = max(
                        row["camera_segment_max"] or 0, feature_ended["camera"]
                    )
                    updates["camera_record_since"] = None
                await self.accumulate_feature(member.guild.id, member.id, column, row[column])
                updates[column] = None
        if getattr(voice, "self_stream", False) and not row["stream_since"]:
            updates["stream_since"] = now
            updates["stream_record_since"] = now
        elif getattr(voice, "self_stream", False) and not row["stream_record_since"]:
            updates["stream_record_since"] = now
        elif not getattr(voice, "self_stream", False) and row["stream_since"]:
            feature_ended["stream"] = seconds_between(
                row["stream_record_since"], datetime.fromisoformat(now)
            ) if row["stream_record_since"] else 0
            updates["stream_segment_max"] = max(
                row["stream_segment_max"] or 0, feature_ended["stream"]
            )
            updates["stream_record_since"] = None
            await self.accumulate_feature(member.guild.id, member.id, "stream_since", row["stream_since"])
            updates["stream_since"] = None
        if updates:
            set_clause = ",".join(f"{column}=?" for column in updates)
            await self.bot.db.execute(
                f"UPDATE active_sessions SET {set_clause} WHERE guild_id=? AND user_id=?",
                tuple(updates.values()) + (member.guild.id, member.id),
            )
        if feature_ended["camera"] or feature_ended["stream"]:
            record_service = getattr(self.bot, "record_service", None)
            if record_service:
                await record_service.feature_finished(
                    member.guild.id,
                    member.id,
                    camera_segment=feature_ended["camera"],
                    stream_segment=feature_ended["stream"],
                    ended_at=datetime.fromisoformat(now),
                )

    async def accumulate_feature(self, guild_id: int, user_id: int, column: str, since: str) -> None:
        duration = seconds_between(since)
        stat_column = {
            "muted_since": "muted_seconds",
            "deafen_since": "deafen_seconds",
            "camera_since": "camera_seconds",
            "stream_since": "stream_seconds",
        }[column]
        if stat_column == "deafen_seconds":
            return
        await self.bot.db.execute(
            f"UPDATE member_stats SET {stat_column}={stat_column}+? WHERE guild_id=? AND user_id=?",
            (duration, guild_id, user_id),
        )
