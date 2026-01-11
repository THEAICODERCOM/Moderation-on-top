import discord
from discord import app_commands
from discord.ext import commands
import config

class Meta(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="tos", description="Display Sentinel's Terms of Service")
    async def tos(self, interaction: discord.Interaction):
        """Displays the TOS summary."""
        embed = discord.Embed(
            title="Sentinel Terms of Service",
            description=config.TOS_SUMMARY,
            color=discord.Color.blue()
        )
        embed.set_footer(text="Powered by Sentinel AI")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="privacy", description="Display Sentinel's Privacy Policy")
    async def privacy(self, interaction: discord.Interaction):
        """Displays the Privacy Policy summary."""
        embed = discord.Embed(
            title="Sentinel Privacy Policy",
            description=config.PRIVACY_POLICY_SUMMARY,
            color=discord.Color.green()
        )
        embed.set_footer(text="Powered by Sentinel AI")
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(Meta(bot))
