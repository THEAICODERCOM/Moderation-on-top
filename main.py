import discord
from discord.ext import commands
import os
import asyncio
import logging
import config
from database import init_db
from utils.ai_handler import SentinelAI

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('sentinel')

class SentinelBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        
        super().__init__(
            command_prefix="!",
            intents=intents,
            help_command=None
        )
        self.ai = SentinelAI()

    async def setup_hook(self):
        # Initialize Database
        await init_db()
        logger.info("Database initialized.")
        # Load extensions (Cogs)
        for filename in os.listdir('./cogs'):
            if filename.endswith('.py'):
                try:
                    await self.load_extension(f'cogs.{filename[:-3]}')
                    logger.info(f'Loaded extension: {filename}')
                except Exception as e:
                    logger.error(f'Failed to load extension {filename}: {e}')

        # Sync slash commands
        await self.tree.sync()
        logger.info("Slash commands synced.")

    async def on_ready(self):
        logger.info(f'Logged in as {self.user} (ID: {self.user.id})')
        await self.change_presence(activity=discord.Game(name="Protecting your server | /help"))

async def main():
    bot = SentinelBot()
    
    # Ensure cogs directory exists
    if not os.path.exists('./cogs'):
        os.makedirs('./cogs')
        
    async with bot:
        await bot.start(config.DISCORD_TOKEN)

if __name__ == "__main__":
    if not config.DISCORD_TOKEN:
        logger.error("DISCORD_TOKEN not found in environment variables.")
    else:
        try:
            asyncio.run(main())
        except KeyboardInterrupt:
            pass
