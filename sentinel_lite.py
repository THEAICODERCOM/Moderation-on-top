import discord
from discord.ext import commands
from discord import app_commands
import os
import asyncio
import logging
import json
import sqlite3
import ssl
import re

# AGGRESSIVE Fix for macOS SSL certificate issues
# This bypasses SSL verification to get the bot online in restricted environments
try:
    _create_unverified_https_context = ssl._create_unverified_context
except AttributeError:
    pass
else:
    ssl._create_default_https_context = _create_unverified_https_context

from datetime import datetime, timedelta

# --- CONFIGURATION ---
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    logger.warning("python-dotenv not found, using system environment variables only.")

TOKEN = os.getenv("DISCORD_TOKEN")
OPENAI_KEY = os.getenv("OPENAI_API_KEY")

if not TOKEN:
    logger.error("CRITICAL: DISCORD_TOKEN not found in .env or environment!")
if not OPENAI_KEY:
    logger.error("CRITICAL: OPENAI_API_KEY not found in .env or environment!")

# --- AI HANDLER (LITE) ---
async def call_ai(prompt, system_prompt="You are Sentinel, a helpful and neutral Discord moderator."):
    if not OPENAI_KEY or OPENAI_KEY == "your_openai_api_key_here":
        logger.error("AI call failed: No API Key")
        return "⚠️ AI Error: OpenAI API Key not set. Check your .env file."
    
    import aiohttp
    url = "https://api.openai.com/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {OPENAI_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.7
    }
    
    try:
        # Use the same SSL bypass for AI calls if needed
        ssl_context = False 
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, headers=headers, ssl=ssl_context) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data['choices'][0]['message']['content']
                else:
                    err_data = await resp.text()
                    return f"⚠️ AI Error: {resp.status} - {err_data}"
    except Exception as e:
        return f"⚠️ AI Connection Error: {str(e)}"

# Note: You still need discord.py installed. If you can't install anything, 
# this will still fail. But I've removed SQLAlchemy and other complex deps.

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('sentinel')

# --- DATABASE SETUP (LITE) ---
DB_PATH = "sentinel_lite.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS server_memory 
                 (guild_id INTEGER PRIMARY KEY, rules_logic TEXT, cultural_notes TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS moderation_logs 
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER, user_id INTEGER, 
                  reason TEXT, excerpt TEXT, explanation TEXT, timestamp DATETIME)''')
    c.execute('''CREATE TABLE IF NOT EXISTS trust_scores 
                 (user_id INTEGER, guild_id INTEGER, score INTEGER DEFAULT 100, 
                  PRIMARY KEY (user_id, guild_id))''')
    c.execute('''CREATE TABLE IF NOT EXISTS blocked_users 
                 (user_id INTEGER PRIMARY KEY)''')
    c.execute('''CREATE TABLE IF NOT EXISTS server_settings
                 (guild_id INTEGER PRIMARY KEY, antiraid INTEGER DEFAULT 0)''')
    conn.commit()
    conn.close()

def get_trust(user_id: int, guild_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT score FROM trust_scores WHERE user_id = ? AND guild_id = ?", (user_id, guild_id))
    row = c.fetchone()
    conn.close()
    return row[0] if row else 100

async def update_trust(member: discord.Member, amount: int, reason: str, interaction: discord.Interaction, excerpt: str = "N/A"):
    guild_id = interaction.guild.id
    user_id = member.id
    current_score = get_trust(user_id, guild_id)
    new_score = max(0, min(100, current_score + amount))
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO trust_scores (user_id, guild_id, score) VALUES (?, ?, ?)", 
              (user_id, guild_id, new_score))
    
    # Log to moderation_logs for AI context
    c.execute("INSERT INTO moderation_logs (guild_id, user_id, reason, excerpt, explanation, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
              (guild_id, user_id, f"Trust Change ({amount})", excerpt, f"Reason: {reason}. New Score: {new_score}", datetime.now().isoformat()))
    
    conn.commit()
    conn.close()

    if new_score <= 0:
        try:
            try:
                await member.send(f"⚠️ You have been automatically banned from **{interaction.guild.name}** because your trust score reached 0.\n**Last Action:** {reason}")
            except:
                pass
            await member.ban(reason=f"Trust score reached 0. Last action: {reason}")
            await interaction.channel.send(f"🚨 {member.mention} has been automatically banned for reaching 0 trust score.")
        except discord.Forbidden:
            await interaction.channel.send(f"⚠️ Failed to auto-ban {member.mention} (missing permissions).")
    
    return new_score

def is_blocked(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT user_id FROM blocked_users WHERE user_id = ?", (user_id,))
    row = c.fetchone()
    conn.close()
    return row is not None

def toggle_antiraid(guild_id: int, enabled: bool):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO server_settings (guild_id, antiraid) VALUES (?, ?)", (guild_id, 1 if enabled else 0))
    conn.commit()
    conn.close()

def get_antiraid(guild_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT antiraid FROM server_settings WHERE guild_id = ?", (guild_id,))
    row = c.fetchone()
    conn.close()
    return row[0] == 1 if row else False

# --- BOT CLASS ---
class SentinelBot(commands.Bot):
    def __init__(self):
        # Full intents enabled (Make sure they are toggled ON in the Developer Portal)
        intents = discord.Intents.default()
        intents.message_content = True 
        intents.members = True         
        
        super().__init__(
            command_prefix="!", 
            intents=intents
        )

    async def login(self, token):
        # This fix runs INSIDE the event loop, avoiding the RuntimeError
        import aiohttp
        # Use certifi if available, otherwise disable SSL verification
        ssl_context = None
        try:
            import certifi
            ssl_context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ssl_context = False # Fallback to no verification
        
        # Replace the connector with one that uses our context
        self.http.connector = aiohttp.TCPConnector(ssl=ssl_context)
        
        return await super().login(token)

    async def setup_hook(self):
        init_db()
        logger.info("Lite Database initialized.")
        
        # Global Error Handler for Slash Commands
        @self.tree.error
        async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
            logger.error(f"Slash Command Error: {error}")
            if interaction.response.is_done():
                await interaction.followup.send(f"⚠️ Error: {error}", ephemeral=True)
            else:
                await interaction.response.send_message(f"⚠️ Error: {error}", ephemeral=True)

        await self.tree.sync()
        logger.info("Slash commands synced.")

    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.type == discord.InteractionType.application_command:
            logger.info(f"Received command: /{interaction.command.name} from {interaction.user}")
        await super().on_interaction(interaction)

    async def on_member_join(self, member: discord.Member):
        if get_antiraid(member.guild.id):
            try:
                await member.send(f"🛡️ The server **{member.guild.name}** is currently in **Anti-Raid Mode**. New joins are temporarily restricted. Please try again later.")
                await member.kick(reason="Anti-Raid Mode Active")
            except:
                await member.kick(reason="Anti-Raid Mode Active")

class InviteView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=None)
        self.user_id = user_id

    @discord.ui.button(label="Stop receiving invites from this bot", style=discord.ButtonStyle.danger)
    async def block_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = self.user_id
        if not is_blocked(user_id):
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute("INSERT INTO blocked_users (user_id) VALUES (?)", (user_id,))
            conn.commit()
            conn.close()
            await interaction.response.send_message("✅ You have successfully blocked all future invites from this bot. You can leave the server now.", ephemeral=True)
            button.disabled = True
            await interaction.message.edit(view=self)
        else:
            await interaction.response.send_message("You are already on the block list.", ephemeral=True)

bot = SentinelBot()

# --- COMMANDS ---

@bot.tree.command(name="tos", description="Sentinel Terms of Service")
async def tos(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        embed = discord.Embed(title="Sentinel TOS", description="Advisory only. Server owners responsible.", color=discord.Color.blue())
        await interaction.followup.send(embed=embed)
    except Exception as e:
        logger.error(f"Error in /tos: {e}")

@bot.tree.command(name="privacy", description="Sentinel Privacy Policy")
async def privacy(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        embed = discord.Embed(title="Sentinel Privacy", description="No DM scanning. Data isolated.", color=discord.Color.green())
        await interaction.followup.send(embed=embed)
    except Exception as e:
        logger.error(f"Error in /privacy: {e}")

@bot.tree.command(name="ping", description="Check if the bot is alive")
async def ping(interaction: discord.Interaction):
    await interaction.response.defer()
    await interaction.followup.send(f"🏓 Pong! Latency: {round(bot.latency * 1000)}ms")

@bot.tree.command(name="userinfo", description="Get detailed information about a user")
async def userinfo(interaction: discord.Interaction, member: discord.Member = None):
    await interaction.response.defer()
    target = member or interaction.user
    
    # Get trust score
    score = get_trust(target.id, interaction.guild_id)
    
    # Get last mod action
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT reason, timestamp FROM moderation_logs WHERE guild_id = ? AND user_id = ? ORDER BY timestamp DESC LIMIT 1", 
              (interaction.guild_id, target.id))
    last_log = c.fetchone()
    conn.close()

    roles = [role.mention for role in target.roles[1:]] # Skip @everyone
    
    embed = discord.Embed(title=f"User Info: {target.display_name}", color=target.color)
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name="Name", value=target.name, inline=True)
    embed.add_field(name="ID", value=target.id, inline=True)
    embed.add_field(name="Trust Score", value=f"**{score}/100**", inline=True)
    embed.add_field(name="Joined Discord", value=discord.utils.format_dt(target.created_at), inline=False)
    embed.add_field(name="Joined Server", value=discord.utils.format_dt(target.joined_at) if target.joined_at else "Unknown", inline=False)
    embed.add_field(name="Last Action", value=f"{last_log[0]} ({last_log[1]})" if last_log else "None", inline=False)
    embed.add_field(name="Roles", value=" ".join(roles) if roles else "None", inline=False)
    
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="trust", description="Check a user's trust score")
async def trust_check(interaction: discord.Interaction, member: discord.Member = None):
    await interaction.response.defer()
    target = member or interaction.user
    score = get_trust(target.id, interaction.guild_id)
    
    color = discord.Color.green() if score > 70 else discord.Color.orange() if score > 30 else discord.Color.red()
    status = "Trusted" if score > 70 else "Warning" if score > 30 else "Critical"
    
    embed = discord.Embed(title=f"Trust Score: {target.display_name}", description=f"Current Score: **{score}/100**", color=color)
    embed.set_thumbnail(url=target.display_avatar.url)
    embed.add_field(name="Status", value=status)
    
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="settrust", description="Moderator only: Set a user's trust score")
@app_commands.checks.has_permissions(manage_guild=True)
async def set_trust(interaction: discord.Interaction, member: discord.Member, score: int):
    if score < 0 or score > 100:
        await interaction.response.send_message("Score must be between 0 and 100.", ephemeral=True)
        return
        
    old_score = get_trust(member.id, interaction.guild_id)
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO trust_scores (user_id, guild_id, score) VALUES (?, ?, ?)", 
              (member.id, interaction.guild_id, score))
    conn.commit()
    conn.close()
    
    await interaction.response.send_message(f"Updated {member.mention}'s trust score from {old_score} to **{score}**.")
    
    if score <= 0:
        try:
            await member.ban(reason="Trust score set to 0 by admin.")
            await interaction.channel.send(f"🚨 {member.mention} has been automatically banned (Score set to 0).")
        except:
            pass

@bot.tree.command(name="cleartrust", description="Moderator only: Reset a user's trust score to 100")
@app_commands.checks.has_permissions(manage_guild=True)
async def clear_trust(interaction: discord.Interaction, member: discord.Member):
    await interaction.response.defer()
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR REPLACE INTO trust_scores (user_id, guild_id, score) VALUES (?, ?, ?)", 
              (member.id, interaction.guild_id, 100))
    conn.commit()
    conn.close()
    
    await interaction.followup.send(f"♻️ Reset {member.mention}'s trust score to **100**.")

@bot.tree.command(name="purge", description="Deletes a specified number of messages")
@app_commands.checks.has_permissions(manage_messages=True)
async def purge(interaction: discord.Interaction, amount: int):
    await interaction.response.defer(ephemeral=True)
    deleted = await interaction.channel.purge(limit=amount)
    await interaction.followup.send(f"Deleted {len(deleted)} messages.", ephemeral=True)

@bot.tree.command(name="kick", description="Kicks a member and reduces trust score")
@app_commands.checks.has_permissions(kick_members=True)
async def kick(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    await interaction.response.defer()
    
    excerpt = "N/A"
    async for msg in interaction.channel.history(limit=10):
        if msg.author == member:
            excerpt = f"{msg.author.name}: {msg.content}"
            break

    try:
        await member.send(f"👢 You have been kicked from **{interaction.guild.name}**.\n**Reason:** {reason}")
    except:
        pass
    await member.kick(reason=reason)
    new_score = await update_trust(member, -30, f"Kicked: {reason}", interaction, excerpt=excerpt)
    await interaction.followup.send(f"Kicked {member.mention}. Trust score reduced by 30 (Now: {new_score}). Reason: {reason}")

@bot.tree.command(name="ban", description="Bans a member and reduces trust score")
@app_commands.checks.has_permissions(ban_members=True)
async def ban(interaction: discord.Interaction, member: discord.Member, reason: str = "No reason provided"):
    await interaction.response.defer()
    
    excerpt = "N/A"
    async for msg in interaction.channel.history(limit=10):
        if msg.author == member:
            excerpt = f"{msg.author.name}: {msg.content}"
            break

    try:
        await member.send(f"🔨 You have been permanently banned from **{interaction.guild.name}**.\n**Reason:** {reason}")
    except:
        pass
    await member.ban(reason=reason)
    await update_trust(member, -100, f"Manual Ban: {reason}", interaction, excerpt=excerpt)
    await interaction.followup.send(f"Banned {member.mention}. Reason: {reason}")

@bot.tree.command(name="timeout", description="Times out a member and reduces trust score")
@app_commands.checks.has_permissions(moderate_members=True)
async def timeout(interaction: discord.Interaction, member: discord.Member, minutes: int, reason: str = "No reason provided"):
    await interaction.response.defer()
    
    excerpt = "N/A"
    async for msg in interaction.channel.history(limit=10):
        if msg.author == member:
            excerpt = f"{msg.author.name}: {msg.content}"
            break

    duration = timedelta(minutes=minutes)
    try:
        await member.send(f"⏳ You have been timed out in **{interaction.guild.name}** for {minutes} minutes.\n**Reason:** {reason}")
    except:
        pass
    await member.timeout(duration, reason=reason)
    deduction = min(50, (minutes // 10) * 5 + 5)
    new_score = await update_trust(member, -deduction, f"Timeout ({minutes}m): {reason}", interaction, excerpt=excerpt)
    await interaction.followup.send(f"Timed out {member.mention} for {minutes} minutes. Trust reduced by {deduction} (Now: {new_score}). Reason: {reason}")

@bot.tree.command(name="warn", description="Warns a member and reduces trust score")
@app_commands.checks.has_permissions(manage_messages=True)
async def warn(interaction: discord.Interaction, member: discord.Member, reason: str):
    await interaction.response.defer()
    
    # Try to find recent messages from the user for context
    excerpt = "N/A"
    async for msg in interaction.channel.history(limit=10):
        if msg.author == member:
            excerpt = f"{msg.author.name}: {msg.content}"
            break

    try:
        await member.send(f"⚠️ You have been warned in **{interaction.guild.name}**.\n**Reason:** {reason}")
    except:
        pass
    
    new_score = await update_trust(member, -10, f"Warned: {reason}", interaction, excerpt=excerpt)
    await interaction.followup.send(f"⚠️ {member.mention} has been warned. Trust reduced by 10 (Now: {new_score}). Reason: {reason}")

@bot.tree.command(name="softban", description="Bans and immediately unbans to clear messages")
@app_commands.checks.has_permissions(ban_members=True)
async def softban(interaction: discord.Interaction, member: discord.Member, reason: str = "Softban"):
    await interaction.response.defer()
    # Create invite if possible
    invite_url = ""
    for channel in interaction.guild.text_channels:
        if channel.permissions_for(interaction.guild.me).create_instant_invite:
            invite = await channel.create_invite(max_age=3600, max_uses=1)
            invite_url = f"\n**Join back here:** {invite.url}"
            break

    try:
        await member.send(f"💨 You have been softbanned from **{interaction.guild.name}** to clear your message history.\n**Reason:** {reason}{invite_url}")
    except:
        pass
    await member.ban(reason=reason, delete_message_days=7)
    await interaction.guild.unban(member)
    new_score = await update_trust(member, -50, f"Softban: {reason}", interaction)
    await interaction.followup.send(f"💨 Softbanned {member.mention}. Messages cleared, trust reduced by 50 (Now: {new_score}).")

@bot.tree.command(name="unban", description="Unbans a user by their ID")
@app_commands.checks.has_permissions(ban_members=True)
async def unban(interaction: discord.Interaction, user_id: str):
    await interaction.response.defer()
    try:
        user = await bot.fetch_user(int(user_id))
        await interaction.guild.unban(user)
        await interaction.followup.send(f"✅ Unbanned {user.name} ({user_id}).")
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to unban: {e}")

@bot.tree.command(name="massban", description="Bans multiple users by IDs or mentions")
@app_commands.checks.has_permissions(ban_members=True)
async def massban(interaction: discord.Interaction, user_ids: str, reason: str = "Mass ban"):
    await interaction.response.defer()
    import re
    ids = re.findall(r'\d+', user_ids)
    banned = []
    failed = []
    
    for uid in ids:
        try:
            user = await bot.fetch_user(int(uid))
            await interaction.guild.ban(user, reason=reason)
            banned.append(user.name)
        except:
            failed.append(uid)
            
    await interaction.followup.send(f"✅ Banned: {', '.join(banned) if banned else 'None'}\n❌ Failed IDs: {', '.join(failed) if failed else 'None'}")

@bot.tree.command(name="lock", description="Locks the current channel")
@app_commands.checks.has_permissions(manage_channels=True)
async def lock(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.channel.set_permissions(interaction.guild.default_role, send_messages=False)
    await interaction.followup.send("🔒 Channel locked.", ephemeral=True)

@bot.tree.command(name="unlock", description="Unlocks the current channel")
@app_commands.checks.has_permissions(manage_channels=True)
async def unlock(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.channel.set_permissions(interaction.guild.default_role, send_messages=True)
    await interaction.followup.send("🔓 Channel unlocked.", ephemeral=True)

@bot.tree.command(name="vmute", description="Mutes a member in voice channels")
@app_commands.checks.has_permissions(mute_members=True)
async def vmute(interaction: discord.Interaction, member: discord.Member, reason: str = "Voice mute"):
    await interaction.response.defer()
    if member.voice:
        await member.edit(mute=True, reason=reason)
        await interaction.followup.send(f"🔇 Voice muted {member.mention}.")
    else:
        await interaction.followup.send(f"❌ {member.mention} is not in a voice channel.")

@bot.tree.command(name="vunmute", description="Unmutes a member in voice channels")
@app_commands.checks.has_permissions(mute_members=True)
async def vunmute(interaction: discord.Interaction, member: discord.Member):
    await interaction.response.defer()
    if member.voice:
        await member.edit(mute=False)
        await interaction.followup.send(f"🔊 Voice unmuted {member.mention}.")
    else:
        await interaction.followup.send(f"❌ {member.mention} is not in a voice channel.")

@bot.tree.command(name="nickname", description="Changes a user's nickname")
@app_commands.checks.has_permissions(manage_nicknames=True)
async def nickname(interaction: discord.Interaction, member: discord.Member, nick: str = None):
    await interaction.response.defer()
    try:
        await member.edit(nick=nick)
        await interaction.followup.send(f"✅ Changed {member.mention}'s nickname to `{nick if nick else 'Default'}`.")
    except:
        await interaction.followup.send(f"❌ Failed to change nickname for {member.mention} (missing permissions).")

@bot.tree.command(name="roleadd", description="Adds a role to a member")
@app_commands.checks.has_permissions(manage_roles=True)
async def roleadd(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    await interaction.response.defer()
    try:
        await member.add_roles(role)
        await interaction.followup.send(f"✅ Added role {role.name} to {member.mention}.")
    except:
        await interaction.followup.send(f"❌ Failed to add role (check hierarchy/permissions).")

@bot.tree.command(name="roleremove", description="Removes a role from a member")
@app_commands.checks.has_permissions(manage_roles=True)
async def roleremove(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    await interaction.response.defer()
    try:
        await member.remove_roles(role)
        await interaction.followup.send(f"✅ Removed role {role.name} from {member.mention}.")
    except:
        await interaction.followup.send(f"❌ Failed to remove role (check hierarchy/permissions).")

@bot.tree.command(name="slowmode", description="Sets the slowmode for the current channel")
@app_commands.checks.has_permissions(manage_channels=True)
async def slowmode(interaction: discord.Interaction, seconds: int):
    await interaction.response.defer()
    await interaction.channel.edit(slowmode_delay=seconds)
    await interaction.followup.send(f"⏲️ Slowmode set to {seconds} seconds.")

@bot.tree.command(name="antiraid", description="Toggles anti-raid mode (auto-kicks new joins)")
@app_commands.checks.has_permissions(manage_guild=True)
async def antiraid_toggle(interaction: discord.Interaction, enabled: bool):
    toggle_antiraid(interaction.guild_id, enabled)
    status = "ENABLED 🛡️" if enabled else "DISABLED 🔓"
    await interaction.response.send_message(f"Anti-Raid Mode is now **{status}**.")

@bot.tree.command(name="lockdown", description="Locks all text channels in the server")
@app_commands.checks.has_permissions(manage_guild=True)
async def lockdown(interaction: discord.Interaction):
    await interaction.response.defer()
    locked_channels = []
    for channel in interaction.guild.text_channels:
        overwrite = channel.overwrites_for(interaction.guild.default_role)
        if overwrite.send_messages != False:
            overwrite.send_messages = False
            await channel.set_permissions(interaction.guild.default_role, overwrite=overwrite, reason="Server Lockdown")
            locked_channels.append(channel.name)
    
    await interaction.followup.send(f"🚨 **Server Lockdown Active**. Locked {len(locked_channels)} channels.")

@bot.tree.command(name="unlockdown", description="Unlocks all text channels in the server")
@app_commands.checks.has_permissions(manage_guild=True)
async def unlockdown(interaction: discord.Interaction):
    await interaction.response.defer()
    unlocked_channels = []
    for channel in interaction.guild.text_channels:
        overwrite = channel.overwrites_for(interaction.guild.default_role)
        if overwrite.send_messages == False:
            overwrite.send_messages = None
            await channel.set_permissions(interaction.guild.default_role, overwrite=overwrite, reason="Server Lockdown Lifted")
            unlocked_channels.append(channel.name)
    
    await interaction.followup.send(f"🔓 **Server Lockdown Lifted**. Unlocked {len(unlocked_channels)} channels.")

@bot.tree.command(name="cleanuser", description="Purges all messages from a specific user across all channels")
@app_commands.checks.has_permissions(manage_messages=True)
async def cleanuser(interaction: discord.Interaction, member: discord.Member, limit: int = 100):
    await interaction.response.defer()
    total_deleted = 0
    for channel in interaction.guild.text_channels:
        try:
            deleted = await channel.purge(limit=limit, check=lambda m: m.author == member)
            total_deleted += len(deleted)
        except:
            continue
    await interaction.followup.send(f"🧹 Cleaned up **{total_deleted}** messages from {member.mention} across the server.")

@bot.tree.command(name="nuke", description="Deletes and recreates a channel to clear all messages")
@app_commands.checks.has_permissions(administrator=True)
async def nuke(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    channel = interaction.channel
    pos = channel.position
    new_channel = await channel.clone(reason="Nuked channel")
    await channel.delete()
    await new_channel.edit(position=pos)
    await new_channel.send("☢️ Channel Nuked!")

@bot.tree.command(name="serverinfo", description="Get detailed information about the server")
async def serverinfo(interaction: discord.Interaction):
    await interaction.response.defer()
    guild = interaction.guild
    
    embed = discord.Embed(title=f"Server Info: {guild.name}", color=discord.Color.blue())
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    
    embed.add_field(name="Owner", value=guild.owner.mention, inline=True)
    embed.add_field(name="ID", value=guild.id, inline=True)
    embed.add_field(name="Created", value=discord.utils.format_dt(guild.created_at), inline=True)
    embed.add_field(name="Members", value=guild.member_count, inline=True)
    embed.add_field(name="Roles", value=len(guild.roles), inline=True)
    embed.add_field(name="Channels", value=len(guild.channels), inline=True)
    embed.add_field(name="Boost Tier", value=guild.premium_tier, inline=True)
    embed.add_field(name="Anti-Raid", value="ENABLED 🛡️" if get_antiraid(guild.id) else "DISABLED 🔓", inline=True)
    
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="poll", description="Creates a simple yes/no poll")
async def poll(interaction: discord.Interaction, question: str):
    await interaction.response.defer()
    embed = discord.Embed(title="📊 Poll", description=question, color=discord.Color.purple())
    embed.set_footer(text=f"Asked by {interaction.user.name}")
    await interaction.followup.send(embed=embed)
    message = await interaction.original_response()
    await message.add_reaction("✅")
    await message.add_reaction("❌")

@bot.tree.command(name="8ball", description="Ask the magic 8-ball a question")
async def eightball(interaction: discord.Interaction, question: str):
    await interaction.response.defer()
    import random
    responses = [
        "It is certain.", "It is decidedly so.", "Without a doubt.", "Yes definitely.",
        "You may rely on it.", "As I see it, yes.", "Most likely.", "Outlook good.",
        "Yes.", "Signs point to yes.", "Reply hazy, try again.", "Ask again later.",
        "Better not tell you now.", "Cannot predict now.", "Concentrate and ask again.",
        "Don't count on it.", "My reply is no.", "My sources say no.",
        "Outlook not so good.", "Very doubtful."
    ]
    await interaction.followup.send(f"**Question:** {question}\n**🎱 Answer:** {random.choice(responses)}")

@bot.tree.command(name="roll", description="Rolls a dice")
async def roll(interaction: discord.Interaction, sides: int = 6):
    await interaction.response.defer()
    import random
    result = random.randint(1, sides)
    await interaction.followup.send(f"🎲 Rolled a {result} (1-{sides})")

@bot.tree.command(name="coinflip", description="Flips a coin")
async def coinflip(interaction: discord.Interaction):
    await interaction.response.defer()
    import random
    result = random.choice(["Heads", "Tails"])
    await interaction.followup.send(f"🪙 It's **{result}**!")

@bot.tree.command(name="slap", description="Slaps someone!")
async def slap(interaction: discord.Interaction, member: discord.Member):
    await interaction.response.defer()
    if member == interaction.user:
        await interaction.followup.send(f"Why would you slap yourself, {interaction.user.mention}? 🤨")
    else:
        await interaction.followup.send(f"{interaction.user.mention} slapped {member.mention}! Ouch. ✋")

@bot.tree.command(name="hug", description="Sends a hug to a member")
async def hug(interaction: discord.Interaction, member: discord.Member):
    await interaction.response.defer()
    await interaction.followup.send(f"🤗 {interaction.user.mention} gives {member.mention} a big warm hug!")

@bot.tree.command(name="avatar", description="Shows a user's avatar")
async def avatar(interaction: discord.Interaction, member: discord.Member = None):
    await interaction.response.defer()
    target = member or interaction.user
    embed = discord.Embed(title=f"{target.display_name}'s Avatar", color=discord.Color.blue())
    embed.set_image(url=target.display_avatar.url)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="inviteuser", description="Sends a server invite to a user via DM (Bot Owner only)")
async def inviteuser(interaction: discord.Interaction, user_id: str):
    await interaction.response.defer(ephemeral=True)
    app_info = await bot.application_info()
    if interaction.user.id != app_info.owner.id:
        await interaction.followup.send("❌ This command is restricted to the **Bot Owner**.", ephemeral=True)
        return

    try:
        user = await bot.fetch_user(int(user_id))
    except:
        await interaction.followup.send("❌ User not found.", ephemeral=True)
        return

    if is_blocked(user.id):
        await interaction.followup.send(f"❌ **{user.name}** has blocked invites.", ephemeral=True)
        return

    try:
        invite = await interaction.channel.create_invite(max_age=86400, max_uses=1)
        view = InviteView(user.id)
        await user.send(f"👋 **{interaction.user.name}** invited you to **{interaction.guild.name}**!\n{invite.url}", view=view)
        await interaction.followup.send(f"✅ Sent invite to **{user.name}**.", ephemeral=True)
    except Exception as e:
        await interaction.followup.send(f"❌ Error: {e}", ephemeral=True)

@bot.tree.command(name="massinvite", description="Invites multiple users by ID (Bot Owner only)")
async def massinvite(interaction: discord.Interaction, user_ids: str):
    await interaction.response.defer(ephemeral=True)
    app_info = await bot.application_info()
    if interaction.user.id != app_info.owner.id:
        await interaction.followup.send("❌ This command is restricted to the **Bot Owner**.", ephemeral=True)
        return

    import re
    target_ids = re.findall(r'\d+', user_ids)
    if not target_ids:
        await interaction.followup.send("❌ No valid User IDs found.", ephemeral=True)
        return

    success = 0
    blocked_count = 0
    failed = 0

    invite = await interaction.channel.create_invite(max_age=86400, max_uses=0)

    for uid in target_ids:
        if is_blocked(int(uid)):
            blocked_count += 1
            continue
        try:
            user = await bot.fetch_user(int(uid))
            view = InviteView(user.id)
            await user.send(f"👋 **{interaction.user.name}** invited you to **{interaction.guild.name}**!\n{invite.url}", view=view)
            success += 1
        except:
            failed += 1

    await interaction.followup.send(f"✅ Sent: {success} | 🛑 Blocked: {blocked_count} | ❌ Failed: {failed}", ephemeral=True)

@bot.tree.command(name="roleinfo", description="Get information about a role")
async def roleinfo(interaction: discord.Interaction, role: discord.Role):
    await interaction.response.defer()
    
    embed = discord.Embed(title=f"Role Info: {role.name}", color=role.color)
    embed.add_field(name="ID", value=role.id, inline=True)
    embed.add_field(name="Color", value=str(role.color), inline=True)
    embed.add_field(name="Position", value=role.position, inline=True)
    embed.add_field(name="Mentionable", value="Yes" if role.mentionable else "No", inline=True)
    embed.add_field(name="Hoisted", value="Yes" if role.hoist else "No", inline=True)
    embed.add_field(name="Members", value=len(role.members), inline=True)
    
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="setup", description="Setup Sentinel for this server")
@app_commands.checks.has_permissions(administrator=True)
async def setup_cmd(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        # Strategy: 
        # 1. Look for a channel named "rules" or "info" first
        # 2. If found, scan IT for context
        # 3. Also scan the current channel for general culture
        
        messages = []
        target_channels = [c for c in interaction.guild.text_channels if "rule" in c.name.lower() or "info" in c.name.lower()]
        
        # Add the current channel to the list to scan
        if interaction.channel not in target_channels:
            target_channels.append(interaction.channel)
            
        for channel in target_channels[:3]: # Limit to 3 channels to avoid bloat
            try:
                async for msg in channel.history(limit=30):
                    if not msg.author.bot and msg.content:
                        messages.append(f"#{channel.name} - {msg.author.display_name}: {msg.content}")
            except:
                continue
        
        context_blob = "\n".join(messages)
        ai_response = await call_ai(
            prompt=f"Based on these messages from various channels (rules, info, etc.), summarize the server's official rules, culture, and core purpose:\n\n{context_blob}",
            system_prompt="Create a comprehensive internal memory blob for a Discord bot. Focus on rules, staff expectations, and server culture."
        )

        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("INSERT OR REPLACE INTO server_memory (guild_id, rules_logic) VALUES (?, ?)", 
                  (interaction.guild_id, ai_response))
        conn.commit()
        conn.close()
        
        await interaction.followup.send(f"✅ Setup complete! Sentinel has scanned important channels and learned the server's context.\n\n**Memory Summary:**\n{ai_response[:500]}...")
    except Exception as e:
        logger.error(f"Error in /setup: {e}")
        await interaction.followup.send(f"❌ Setup failed: {str(e)}")

@bot.tree.command(name="ask", description="Ask Sentinel anything about the server")
async def ask(interaction: discord.Interaction, question: str):
    await interaction.response.defer()
    
    guild = interaction.guild
    user = interaction.user
    
    # Discovery: Find important channels and roles
    channels_list = [f"#{c.name} (ID: {c.id})" for c in guild.text_channels]
    roles_list = [f"{r.name} (ID: {r.id})" for r in guild.roles if r.name != "@everyone"]
    
    # Look for specific important channels
    rules_channels = [c.mention for c in guild.text_channels if "rule" in c.name.lower()]
    faq_channels = [c.mention for c in guild.text_channels if "faq" in c.name.lower() or "info" in c.name.lower()]
    
    # Check for mentioned roles or users in the question
    role_mentions = re.findall(r'<@&(\d+)>', question)
    user_mentions = re.findall(r'<@!?(\d+)>', question)
    
    discovery_context = ""
    if role_mentions:
        for rid in role_mentions:
            role = guild.get_role(int(rid))
            if role:
                members_with_role = [m.display_name for m in role.members[:10]] # Limit to 10 for context
                discovery_context += f"\nRole <@&{rid}> ({role.name}): Found {len(role.members)} members. Some members: {', '.join(members_with_role)}"

    if user_mentions:
        for uid in user_mentions:
            member = guild.get_member(int(uid))
            if member:
                roles = [r.name for r in member.roles if r.name != "@everyone"]
                discovery_context += f"\nUser <@{uid}> ({member.display_name}): Roles: {', '.join(roles) if roles else 'No roles'}"
            else:
                # If member not found in cache, try fetching
                try:
                    member = await guild.fetch_member(int(uid))
                    roles = [r.name for r in member.roles if r.name != "@everyone"]
                    discovery_context += f"\nUser <@{uid}> ({member.display_name}): Roles: {', '.join(roles) if roles else 'No roles'}"
                except:
                    discovery_context += f"\nUser <@{uid}>: Member not found in this server."

    # Fetch real-time data for the AI
    server_context = f"""
    CURRENT SERVER DATA:
    - Server Name: {guild.name}
    - Server Owner: {guild.owner.name if guild.owner else 'Unknown'} (ID: {guild.owner_id})
    - Member Count: {guild.member_count}
    - Channels: {', '.join(channels_list[:30])}{'...' if len(channels_list) > 30 else ''}
    - Roles: {', '.join(roles_list[:50])}{'...' if len(roles_list) > 50 else ''}
    - Rules Channel(s): {', '.join(rules_channels) if rules_channels else 'None found by name.'}
    - Info/FAQ Channel(s): {', '.join(faq_channels) if faq_channels else 'None found by name.'}
    - User Asking: {user.name} (Roles: {', '.join([r.name for r in user.roles if r.name != '@everyone'])})
    {discovery_context}
    """

    # Get DB memory
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT rules_logic FROM server_memory WHERE guild_id = ?", (interaction.guild_id,))
    row = c.fetchone()
    memory = row[0] if row else "No custom memory yet. Run /setup to initialize."
    
    # Get user's moderation history
    c.execute("SELECT reason, explanation, timestamp FROM moderation_logs WHERE guild_id = ? AND user_id = ? ORDER BY timestamp DESC LIMIT 3", 
              (interaction.guild_id, interaction.user.id))
    logs = c.fetchall()
    log_context = "\n".join([f"[{l[2]}] {l[0]}: {l[1]}" for l in logs]) if logs else "No recent warnings/actions."
    conn.close()

    prompt = f"""
    You are Sentinel, a helpful AI moderator. Use the following context to answer the user's question.
    
    {server_context}
    
    USER MODERATION HISTORY:
    {log_context}
    
    SERVER MEMORY (from /setup):
    {memory}
    
    USER QUESTION: {question}
    
    INSTRUCTIONS:
    1. If the user asks about a specific role (like <@&ID>), check the 'Roles' list and 'discovery_context' provided.
    2. If the user asks about a specific user (like <@ID>), check the 'discovery_context' for their real-time roles and display name.
    3. If the user asks about rules, refer to the 'Rules Channel(s)' and the 'SERVER MEMORY'.
    4. Be proactive: if you see a channel or role that matches their query but isn't explicitly mentioned in memory, point it out.
    5. NEVER say a user isn't in the database if their info is provided in 'discovery_context'. Use that real-time data first.
    6. Answer calmly and accurately.
    """
    
    response = await call_ai(prompt)
    await interaction.followup.send(response)

@bot.tree.command(name="summary", description="Summarize recent chat history")
async def summary(interaction: discord.Interaction, limit: int = 50):
    await interaction.response.defer()
    
    messages = []
    async for msg in interaction.channel.history(limit=min(limit, 100)):
        messages.append(f"{msg.author.display_name}: {msg.content}")
    
    chat_log = "\n".join(messages)
    ai_response = await call_ai(
        prompt=f"Summarize this chat history briefly, highlighting the main topics and any notable interactions:\n\n{chat_log}",
        system_prompt="You are a helpful assistant providing neutral, concise chat summaries."
    )
    
    embed = discord.Embed(title="Chat Summary", description=ai_response, color=discord.Color.blue())
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="modsuggest", description="Get an AI suggestion for a specific message")
@app_commands.checks.has_permissions(manage_messages=True)
async def modsuggest(interaction: discord.Interaction, message_id: str):
    await interaction.response.defer()
    
    try:
        msg = await interaction.channel.fetch_message(int(message_id))
    except:
        await interaction.followup.send("Could not find that message. Make sure the ID is correct.")
        return

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT rules_logic FROM server_memory WHERE guild_id = ?", (interaction.guild_id,))
    row = c.fetchone()
    conn.close()
    
    server_context = row[0] if row else "Standard moderation rules."
    
    prompt = f"Server Rules/Context: {server_context}\n\nMessage to evaluate:\n{msg.author.display_name}: {msg.content}"
    ai_response = await call_ai(
        prompt=prompt,
        system_prompt="Evaluate if this message violates server rules. Provide a calm, neutral explanation and suggest an action (keep, warn, delete)."
    )
    
    # Log the suggestion to moderation_logs for future context
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT INTO moderation_logs (guild_id, user_id, reason, excerpt, explanation, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
              (interaction.guild_id, msg.author.id, "AI Evaluation", f"{msg.author.name}: {msg.content}", ai_response, datetime.now().isoformat()))
    conn.commit()
    conn.close()

    embed = discord.Embed(title="Moderation Suggestion", description=ai_response, color=discord.Color.purple())
    embed.set_footer(text=f"Evaluating message from {msg.author.display_name}")
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="whywarn", description="Explain recent moderation")
async def whywarn(interaction: discord.Interaction, user: discord.Member = None):
    await interaction.response.defer()
    target = user or interaction.user
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT reason, excerpt, explanation FROM moderation_logs WHERE guild_id = ? AND user_id = ? ORDER BY timestamp DESC LIMIT 1", 
              (interaction.guild_id, target.id))
    log = c.fetchone()
    conn.close()

    if not log:
        await interaction.followup.send("No recent logs found.", ephemeral=True)
        return

    embed = discord.Embed(title=f"Explanation for {target.name}", color=discord.Color.orange())
    embed.add_field(name="Action", value=log[0], inline=True)
    embed.add_field(name="Context/Excerpt", value=log[1] if log[1] != "N/A" else "No excerpt available", inline=False)
    embed.add_field(name="AI Reasoning", value=log[2], inline=False)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="help", description="Shows a list of available commands")
async def help_command(interaction: discord.Interaction):
    await interaction.response.defer()
    embed = discord.Embed(title="🤖 Sentinel Bot Commands Help", color=discord.Color.gold())
    embed.description = "Here is a list of all available slash commands categorized by their usage."

    mod_cmds = (
        "**/purge <amount>** - Delete multiple messages\n"
        "**/kick <@user> [reason]** - Kick member (-30 trust)\n"
        "**/ban <@user> [reason]** - Ban member (-100 trust)\n"
        "**/massban <ids/mentions>** - Ban multiple users\n"
        "**/unban <user_id>** - Unban a user\n"
        "**/timeout <@user> <mins> [reason]** - Mute member\n"
        "**/warn <@user> <reason>** - Warn member (-10 trust)\n"
        "**/softban <@user> [reason]** - Ban/Unban (-50 trust)\n"
        "**/vmute / /vunmute** - Voice mute/unmute\n"
        "**/nickname <@user> [nick]** - Change nickname\n"
        "**/roleadd / /roleremove** - Manage user roles\n"
        "**/lock / /unlock** - Lock/Unlock channel\n"
        "**/lockdown / /unlockdown** - Server-wide lockdown\n"
        "**/antiraid <on/off>** - Auto-kick new joins\n"
        "**/cleanuser <@user>** - Purge user from all channels\n"
        "**/slowmode <secs>** - Set channel slowmode\n"
        "**/nuke** - Recreate channel"
    )
    embed.add_field(name="🛡️ Moderation", value=mod_cmds, inline=False)
    
    ai_cmds = (
        "**/setup** - Initialize AI memory for the server\n"
        "**/ask <question>** - Ask Sentinel about the server/rules\n"
        "**/summary [limit]** - Get an AI summary of recent chat\n"
        "**/whywarn [@user]** - AI explanation for recent moderation\n"
        "**/modsuggest <msg_id>** - AI evaluation of a specific message"
    )
    embed.add_field(name="🧠 AI Features", value=ai_cmds, inline=False)

    trust_cmds = (
        "**/trust [@user]** - Check trust score\n"
        "**/settrust <@user> <score>** - Set trust score (Admin)\n"
        "**/cleartrust <@user>** - Reset trust to 100 (Admin)"
    )
    embed.add_field(name="⚖️ Trust System", value=trust_cmds, inline=False)
    
    util_cmds = (
        "**/serverinfo** - Detailed server statistics\n"
        "**/userinfo [@user]** - Detailed user data\n"
        "**/roleinfo <@role>** - Info about a specific role\n"
        "**/ping** - Check bot latency\n"
        "**/poll <question>** - Create a simple poll\n"
        "**/avatar [@user]** - View user avatar\n"
        "**/inviteuser <user_id>** - Invite a user via DM (Owner)\n"
        "**/massinvite <ids>** - Mass invite users (Owner)"
    )
    embed.add_field(name="🛠️ Utility & Owner", value=util_cmds, inline=False)

    fun_cmds = (
        "**/roll [sides]** - Roll a dice\n"
        "**/coinflip** - Flip a coin\n"
        "**/slap <@user>** - Slap a user\n"
        "**/hug <@user>** - Hug a user\n"
        "**/8ball <question>** - Ask the magic 8-ball"
    )
    embed.add_field(name="🎉 Fun", value=fun_cmds, inline=False)
    
    embed.set_footer(text="Tip: All commands are slash commands!")
    await interaction.followup.send(embed=embed)

@bot.event
async def on_ready():
    logger.info(f"Sentinel Lite online as {bot.user}")

if __name__ == "__main__":
    bot.run(TOKEN)
