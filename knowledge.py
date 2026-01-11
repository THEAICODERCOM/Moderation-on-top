import discord
from discord import app_commands
from discord.ext import commands
import logging
import json
from database import AsyncSessionLocal, ServerMemory
from sqlalchemy import select

logger = logging.getLogger('sentinel.knowledge')

class Knowledge(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def get_server_memory(self, guild_id: int):
        async with AsyncSessionLocal() as session:
            result = await session.execute(select(ServerMemory).where(ServerMemory.guild_id == guild_id))
            return result.scalar_one_or_none()

    @app_commands.command(name="setup", description="Initialize Sentinel's understanding of this server")
    @app_commands.checks.has_permissions(administrator=True)
    async def setup_auto(self, interaction: discord.Interaction, mode: str = "auto"):
        """Automatically parse rules, FAQs, and pinned messages to build server logic."""
        if mode != "auto":
            await interaction.response.send_message("Currently only 'auto' mode is supported.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send("🔍 Sentinel is scanning #rules, #faq, and pinned messages...")

        rules_text = ""
        faq_text = ""
        pins_text = ""

        # Attempt to find rules and faq channels
        for channel in interaction.guild.text_channels:
            if 'rule' in channel.name.lower():
                async for msg in channel.history(limit=50):
                    rules_text += msg.content + "\n"
            if 'faq' in channel.name.lower():
                async for msg in channel.history(limit=50):
                    faq_text += msg.content + "\n"

        # Get pins from current channel
        pins = await interaction.channel.pins()
        for pin in pins[:10]:
            pins_text += f"{pin.author.name}: {pin.content}\n"

        # Process with AI
        structured_memory = await self.bot.ai.parse_server_context(rules_text, faq_text, pins_text)
        
        if structured_memory:
            async with AsyncSessionLocal() as session:
                memory = await self.get_server_memory(interaction.guild_id)
                if not memory:
                    memory = ServerMemory(guild_id=interaction.guild_id)
                    session.add(memory)
                
                memory.rules_logic = structured_memory.get("rules_logic")
                memory.faq_data = structured_memory.get("faq_data")
                memory.pinned_context = structured_memory.get("cultural_notes")
                
                await session.commit()
            
            await interaction.followup.send("✅ Setup complete! I've indexed your rules and pinned context.")
        else:
            await interaction.followup.send("❌ Setup failed. AI could not process the server data.")

    @app_commands.command(name="ask", description="Ask a question about the server rules or info")
    async def ask(self, interaction: discord.Interaction, question: str):
        """Ask the AI about server-specific information."""
        await interaction.response.defer()
        
        memory = await self.get_server_memory(interaction.guild_id)
        if not memory:
            await interaction.followup.send("I haven't been set up for this server yet. An admin should run `/setup auto`.")
            return

        memory_dict = {
            "rules": memory.rules_logic,
            "faq": memory.faq_data,
            "context": memory.pinned_context
        }
        
        response = await self.bot.ai.answer_question(question, memory_dict)
        await interaction.followup.send(response or "I'm having trouble accessing my memory right now.")

    @app_commands.command(name="summary", description="Summarize the last N messages in the current channel")
    async def summary(self, interaction: discord.Interaction, last: int = 100):
        """Summarize discussions neutrally and clearly."""
        if last > 100: last = 100
        await interaction.response.defer()
        
        messages = []
        async for message in interaction.channel.history(limit=last):
            if not message.author.bot:
                messages.append(f"{message.author.name}: {message.content}")
        
        if not messages:
            await interaction.followup.send("No messages found to summarize.")
            return

        memory = await self.get_server_memory(interaction.guild_id)
        context = memory.pinned_context if memory else ""
        
        summary_text = await self.bot.ai.summarize_messages(messages, context)
        
        embed = discord.Embed(
            title=f"Discussion Summary (Last {len(messages)} msgs)",
            description=summary_text or "Could not generate summary.",
            color=discord.Color.blue()
        )
        embed.set_footer(text="Powered by Sentinel AI")
        await interaction.followup.send(embed=embed)

async def setup(bot):
    await bot.add_cog(Knowledge(bot))
