import discord
from discord import app_commands
from discord.ext import commands
import logging
import datetime
from database import AsyncSessionLocal, ModerationLog
from sqlalchemy import select, func

logger = logging.getLogger('sentinel.health')

class Health(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="health", description="Display weekly server health analytics")
    @app_commands.checks.has_permissions(administrator=True)
    async def health(self, interaction: discord.Interaction):
        """Weekly analysis of toxicity trends, mod frequency, and engagement."""
        await interaction.response.defer()
        
        async with AsyncSessionLocal() as session:
            # Calculate stats for the last 7 days
            seven_days_ago = datetime.datetime.utcnow() - datetime.timedelta(days=7)
            
            # 1. Moderation action count
            stmt_mod = select(func.count(ModerationLog.id)).where(
                ModerationLog.guild_id == interaction.guild_id,
                ModerationLog.timestamp >= seven_days_ago
            )
            mod_count = (await session.execute(stmt_mod)).scalar() or 0
            
            # 2. Unique users moderated
            stmt_users = select(func.count(func.distinct(ModerationLog.user_id))).where(
                ModerationLog.guild_id == interaction.guild_id,
                ModerationLog.timestamp >= seven_days_ago
            )
            user_count = (await session.execute(stmt_users)).scalar() or 0

            # Placeholder for AI analysis of the atmosphere
            # In a real system, we'd pass recent message metrics to AI
            system_prompt = f"Summarize the health of a Discord server with {mod_count} mod actions and {user_count} unique users warned in the last 7 days."
            health_summary = await self.bot.ai._call_ai(system_prompt, "Provide a 2-sentence summary of server health.")

            embed = discord.Embed(
                title="📊 Server Health Report (Last 7 Days)",
                description=health_summary or "Overview of your server's atmosphere.",
                color=discord.Color.purple()
            )
            embed.add_field(name="Mod Actions", value=str(mod_count), inline=True)
            embed.add_field(name="Users Warned", value=str(user_count), inline=True)
            embed.add_field(name="Server Status", value="Healthy" if mod_count < 50 else "High Activity", inline=True)
            embed.set_footer(text="Powered by Sentinel AI")
            
            await interaction.followup.send(embed=embed)

async def setup(bot):
    await bot.add_cog(Health(bot))
