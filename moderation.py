import discord
from discord import app_commands
from discord.ext import commands
import logging
from database import AsyncSessionLocal, ServerMemory, ModerationLog
from sqlalchemy import select, desc

logger = logging.getLogger('sentinel.moderation')

class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def get_server_memory(self, guild_id: int):
        async with AsyncSessionLocal() as session:
            result = await session.execute(select(ServerMemory).where(ServerMemory.guild_id == guild_id))
            return result.scalar_one_or_none()

    @app_commands.command(name="whywarn", description="Explain the most recent moderation action for a user")
    async def whywarn(self, interaction: discord.Interaction, user: discord.Member = None):
        """Returns the rule violated, message excerpt, and guidance."""
        target_user = user or interaction.user
        
        async with AsyncSessionLocal() as session:
            # Fetch the last moderation log for this user in this guild
            stmt = select(ModerationLog).where(
                ModerationLog.guild_id == interaction.guild_id,
                ModerationLog.user_id == target_user.id
            ).order_by(desc(ModerationLog.timestamp)).limit(1)
            
            result = await session.execute(stmt)
            log = result.scalar_one_or_none()
            
            if not log:
                await interaction.response.send_message(f"No recent moderation logs found for {target_user.name}.", ephemeral=True)
                return

            embed = discord.Embed(
                title=f"Moderation Explanation: {target_user.name}",
                color=discord.Color.orange()
            )
            embed.add_field(name="Rule Violated", value=log.reason or "N/A", inline=False)
            embed.add_field(name="Relevant Excerpt", value=f"\"{log.excerpt}\"" if log.excerpt else "N/A", inline=False)
            embed.add_field(name="Explanation", value=log.explanation or "No detailed explanation available.", inline=False)
            embed.add_field(name="Guidance", value="Please review the server rules to avoid future issues.", inline=False)
            embed.set_footer(text="Powered by Sentinel AI")
            
            await interaction.response.send_message(embed=embed)

    @app_commands.command(name="modsuggest", description="Suggest moderation actions based on recent context")
    @app_commands.checks.has_permissions(manage_messages=True)
    async def modsuggest(self, interaction: discord.Interaction):
        """AI suggests actions like slow mode or warnings based on drama detection."""
        await interaction.response.defer(ephemeral=True)
        
        messages = []
        async for msg in interaction.channel.history(limit=50):
            if not msg.author.bot:
                messages.append(f"{msg.author.name}: {msg.content}")
        
        drama_report = await self.bot.ai.detect_drama(messages)
        
        if drama_report:
            level = drama_report.get("drama_level", "low").upper()
            summary = drama_report.get("summary", "No significant tension detected.")
            suggestion = drama_report.get("suggested_action", "Continue monitoring.")
            
            response = f"**Drama Level:** {level}\n**Summary:** {summary}\n**Suggestion:** {suggestion}"
            await interaction.followup.send(response)
        else:
            await interaction.followup.send("Sentinel is currently unable to analyze the situation.")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Automated context-aware moderation evaluation."""
        if message.author.bot or not message.guild:
            return

        memory = await self.get_server_memory(message.guild.id)
        if not memory or not memory.rules_logic:
            return

        # AI Evaluation
        evaluation = await self.bot.ai.evaluate_moderation(message.content, memory.rules_logic)
        
        if evaluation and evaluation.get("violation") and evaluation.get("confidence", 0) > 0.8:
            # Log the violation
            async with AsyncSessionLocal() as session:
                log = ModerationLog(
                    guild_id=message.guild.id,
                    user_id=message.author.id,
                    action="WARN",
                    reason=evaluation.get("rule_violated"),
                    excerpt=message.content[:200],
                    explanation=evaluation.get("explanation")
                )
                session.add(log)
                await session.commit()
            
            # Notify (but don't necessarily take hard action automatically as per requirements)
            # Notify moderators in a system log channel if configured
            logger.info(f"Violation detected by {message.author} in {message.guild}: {evaluation.get('rule_violated')}")

async def setup(bot):
    await bot.add_cog(Moderation(bot))
