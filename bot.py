import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
import aiohttp
import asyncio
import os
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("MTUwMTY2ODkyMTkzNjE4NzQwMw.GcG0sc.JzxoAXR3s6M2W77KMulV3hRww0MxSG9b2WsXYE")
NOWPAYMENTS_API_KEY = os.getenv("NOWPAYMENTS_API_KEY")
YOUR_MC_ACCOUNT = os.getenv("MC_ACCOUNT_NAME", "YourIGN")  # Your in-game account they pay
PRICE_PER_BILLION = float(os.getenv("PRICE_PER_BILLION", "38"))  # $ per billion
ADMIN_ROLE_ID = int(os.getenv("ADMIN_ROLE_ID", "0"))  # Role ID allowed to approve orders

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# ── Database setup ────────────────────────────────────────────────────────────
def init_db():
    con = sqlite3.connect("orders.db")
    cur = con.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            discord_id  TEXT NOT NULL,
            ign         TEXT NOT NULL,
            ltc_address TEXT NOT NULL,
            amount_b    REAL NOT NULL,
            usd_value   REAL NOT NULL,
            status      TEXT DEFAULT 'pending',
            payment_id  TEXT,
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    con.commit()
    con.close()

init_db()

# ── Modal: collect IGN + LTC + amount ─────────────────────────────────────────
class SellModal(discord.ui.Modal, title="💰 Sell DonutSMP Money"):
    ign = discord.ui.TextInput(
        label="Your Minecraft IGN",
        placeholder="e.g. Notch",
        required=True,
        max_length=16
    )
    ltc_address = discord.ui.TextInput(
        label="Your LTC Wallet Address",
        placeholder="e.g. LTC1q...",
        required=True,
        max_length=100
    )
    amount = discord.ui.TextInput(
        label="Amount to sell (in billions)",
        placeholder="e.g. 5  →  means 5b",
        required=True,
        max_length=10
    )

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount_b = float(self.amount.value.strip().lower().replace("b", ""))
        except ValueError:
            await interaction.response.send_message(
                "❌ Invalid amount. Enter a number like `5` (for 5 billion).", ephemeral=True
            )
            return

        usd_value = amount_b * PRICE_PER_BILLION
        ign_val = self.ign.value.strip()
        ltc_val = self.ltc_address.value.strip()
        user_id = str(interaction.user.id)

        # Save order
        con = sqlite3.connect("orders.db")
        cur = con.cursor()
        cur.execute(
            "INSERT INTO orders (discord_id, ign, ltc_address, amount_b, usd_value) VALUES (?,?,?,?,?)",
            (user_id, ign_val, ltc_val, amount_b, usd_value)
        )
        order_id = cur.lastrowid
        con.commit()
        con.close()

        embed = discord.Embed(
            title="📦 Order Created — Action Required",
            color=discord.Color.orange()
        )
        embed.add_field(name="Order ID", value=f"`#{order_id}`", inline=True)
        embed.add_field(name="Your IGN", value=f"`{ign_val}`", inline=True)
        embed.add_field(name="Amount", value=f"`{amount_b}b`", inline=True)
        embed.add_field(name="You Will Receive", value=f"`${usd_value:.2f} USD` in LTC", inline=True)
        embed.add_field(name="Your LTC Address", value=f"`{ltc_val}`", inline=False)
        embed.add_field(
            name="⚠️ Send In-Game Payment To",
            value=(
                f"**IGN:** `{YOUR_MC_ACCOUNT}`\n"
                f"**Amount:** `{amount_b}b` DonutSMP money\n\n"
                f"Once sent, click **Mark as Paid** below."
            ),
            inline=False
        )
        embed.set_footer(text="Payment is verified manually. Do not close this message.")

        view = MarkPaidView(order_id=order_id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ── Button: user marks themselves as paid ─────────────────────────────────────
class MarkPaidView(discord.ui.View):
    def __init__(self, order_id: int):
        super().__init__(timeout=3600)
        self.order_id = order_id

    @discord.ui.button(label="✅ I've Sent the Payment", style=discord.ButtonStyle.green)
    async def mark_paid(self, interaction: discord.Interaction, button: discord.ui.Button):
        con = sqlite3.connect("orders.db")
        cur = con.cursor()
        cur.execute("SELECT * FROM orders WHERE id=?", (self.order_id,))
        order = cur.fetchone()
        con.close()

        if not order:
            await interaction.response.send_message("❌ Order not found.", ephemeral=True)
            return
        if order[6] != "pending":
            await interaction.response.send_message("⚠️ This order is already being processed.", ephemeral=True)
            return

        # Notify admins in a log channel
        log_channel_id = int(os.getenv("LOG_CHANNEL_ID", "0"))
        log_channel = bot.get_channel(log_channel_id)
        if log_channel:
            admin_embed = discord.Embed(
                title=f"🔔 Payment Claim — Order #{self.order_id}",
                color=discord.Color.yellow()
            )
            admin_embed.add_field(name="Discord", value=f"<@{order[1]}>", inline=True)
            admin_embed.add_field(name="IGN", value=f"`{order[2]}`", inline=True)
            admin_embed.add_field(name="Amount", value=f"`{order[4]}b`", inline=True)
            admin_embed.add_field(name="USD Value", value=f"`${order[5]:.2f}`", inline=True)
            admin_embed.add_field(name="LTC Address", value=f"`{order[3]}`", inline=False)
            admin_embed.set_footer(text="Use /approve or /deny with the Order ID")
            await log_channel.send(embed=admin_embed)

        await interaction.response.send_message(
            f"✅ Your claim has been submitted for Order `#{self.order_id}`.\n"
            "An admin will verify your in-game payment and release your LTC shortly.",
            ephemeral=True
        )


# ── Slash: /sell ──────────────────────────────────────────────────────────────
@bot.tree.command(name="sell", description="Sell your DonutSMP money for LTC")
async def sell(interaction: discord.Interaction):
    await interaction.response.send_modal(SellModal())


# ── Slash: /approve <order_id> (admin only) ───────────────────────────────────
@bot.tree.command(name="approve", description="[Admin] Approve an order and send LTC")
@app_commands.describe(order_id="The order ID to approve")
async def approve(interaction: discord.Interaction, order_id: int):
    if not any(r.id == ADMIN_ROLE_ID for r in interaction.user.roles):
        await interaction.response.send_message("❌ No permission.", ephemeral=True)
        return

    con = sqlite3.connect("orders.db")
    cur = con.cursor()
    cur.execute("SELECT * FROM orders WHERE id=?", (order_id,))
    order = cur.fetchone()

    if not order:
        await interaction.response.send_message("❌ Order not found.", ephemeral=True)
        con.close()
        return
    if order[6] != "pending":
        await interaction.response.send_message(f"⚠️ Order is already `{order[6]}`.", ephemeral=True)
        con.close()
        return

    # Send LTC via NOWPayments
    ltc_address = order[3]
    usd_value = order[5]
    payment_id = await send_ltc_payment(ltc_address, usd_value)

    if payment_id:
        cur.execute("UPDATE orders SET status='approved', payment_id=? WHERE id=?", (payment_id, order_id))
        con.commit()
        con.close()

        # DM the user
        user = await bot.fetch_user(int(order[1]))
        if user:
            dm_embed = discord.Embed(
                title="💸 Payment Sent!",
                description=f"Your LTC payment of `${usd_value:.2f}` has been sent!",
                color=discord.Color.green()
            )
            dm_embed.add_field(name="Order ID", value=f"`#{order_id}`")
            dm_embed.add_field(name="LTC Address", value=f"`{ltc_address}`")
            dm_embed.add_field(name="Payment ID", value=f"`{payment_id}`")
            await user.send(embed=dm_embed)

        await interaction.response.send_message(f"✅ Order `#{order_id}` approved and LTC sent!", ephemeral=True)
    else:
        con.close()
        await interaction.response.send_message(
            "❌ Payment failed. Check your NOWPayments API key and balance.", ephemeral=True
        )


# ── Slash: /deny <order_id> (admin only) ─────────────────────────────────────
@bot.tree.command(name="deny", description="[Admin] Deny a fraudulent order")
@app_commands.describe(order_id="The order ID to deny", reason="Reason for denial")
async def deny(interaction: discord.Interaction, order_id: int, reason: str = "No reason provided"):
    if not any(r.id == ADMIN_ROLE_ID for r in interaction.user.roles):
        await interaction.response.send_message("❌ No permission.", ephemeral=True)
        return

    con = sqlite3.connect("orders.db")
    cur = con.cursor()
    cur.execute("SELECT * FROM orders WHERE id=?", (order_id,))
    order = cur.fetchone()
    if order:
        cur.execute("UPDATE orders SET status='denied' WHERE id=?", (order_id,))
        con.commit()
        user = await bot.fetch_user(int(order[1]))
        if user:
            await user.send(f"❌ Your order `#{order_id}` was denied. Reason: **{reason}**")
    con.close()
    await interaction.response.send_message(f"Order `#{order_id}` denied.", ephemeral=True)


# ── LTC Payout via NOWPayments ────────────────────────────────────────────────
async def send_ltc_payment(address: str, usd_amount: float) -> str | None:
    """
    Creates a payout via NOWPayments Mass Payments API.
    Returns payment ID or None on failure.
    """
    url = "https://api.nowpayments.io/v1/payout"
    headers = {
        "x-api-key": NOWPAYMENTS_API_KEY,
        "Content-Type": "application/json"
    }
    payload = {
        "withdrawals": [
            {
                "address": address,
                "currency": "ltc",
                "amount": usd_amount,
                "fiat_currency": "usd",
                "ipn_callback_url": ""
            }
        ]
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, headers=headers) as resp:
                data = await resp.json()
                if resp.status == 200 and data.get("withdrawals"):
                    return data["withdrawals"][0].get("id", "sent")
                print(f"NOWPayments error: {data}")
                return None
    except Exception as e:
        print(f"Payment error: {e}")
        return None


# ── On ready ──────────────────────────────────────────────────────────────────
@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"✅ Logged in as {bot.user} | Commands synced")


bot.run(MTUwMTY2ODkyMTkzNjE4NzQwMw.GcG0sc.JzxoAXR3s6M2W77KMulV3hRww0MxSG9b2WsXYE)
