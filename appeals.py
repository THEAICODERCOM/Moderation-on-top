import discord
from discord import app_commands
from discord.ext import commands
import logging
from database import AsyncSessionLocal, ModerationLog, ServerMemory
from sqlalchemy import select, desc

logger = logging.getLogger('sentinel.appeals')

class Appeals(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="appeal", description="Submit an appeal for your most recent moderation action")
    async def appeal(self, interaction: discord.Interaction, reason: str):
        """User submits appeal; AI reviews context and provides a recommendation for staff."""
        await interaction.response.defer(ephemeral=True)
        
        async with AsyncSessionLocal() as session:
            # 1. Fetch the user's most recent mod action
            stmt = select(ModerationLog).where(
                ModerationLog.guild_id == interaction.guild_id,
                ModerationLog.user_id == interaction.user.id
            ).order_by(desc(ModerationLog.timestamp)).limit(1)
            
            result = await session.execute(stmt)
            log = result.scalar_one_or_none()
            
            if not log:
                await interaction.followup.send("No recent moderation actions found to appeal.")
                return

            # 2. Fetch server rules for AI context
            mem_stmt = select(ServerMemory).where(ServerMemory.guild_id == interaction.guild_id)
            mem_result = await session.execute(mem_stmt)
            memory = mem_result.scalar_one_or_none()
            rules = memory.rules_logic if memory else "No rules defined."

            # 3. AI evaluates the appeal
            system_prompt = f"""
            You are Sentinel's Appeal Reviewer. 
            User's Violation: {log.reason}
            User's Message: {log.excerpt}
            User's Appeal Reason: {reason}
            Server Rules: {rules}
            
            Evaluate if the appeal has merit. Be objective and fair. 
            Provide a recommendation for the human staff.
            """
            
            recommendation = await self.bot.ai._call_ai(system_prompt, "Please evaluate this appeal.")

            # 4. In a production bot, we would send this to a specific staff channel.
            # For now, we'll log it and inform the user.
            logger.info(f"Appeal from {interaction.user} in {interaction.guild_id}: {reason}")
            logger.info(f"AI Recommendation: {recommendation}")
            
            await interaction.followup.send("Your appeal has been submitted. Sentinel has reviewed the context and provided a recommendation to the staff team. They will make the final decision.")

async def setup(bot):
    await bot.add_cog(Appeals(bot))
