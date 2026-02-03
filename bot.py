#!/usr/bin/env python3
"""
LeaksFraud Database Bot v4.2
Enhanced Professional Credential Search System
"""

import json
import logging
import traceback
import os
import time
import threading
import requests
import asyncio
from datetime import datetime, timedelta
from urllib.parse import quote_plus, urlparse
from typing import Dict, List, Optional, Tuple

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    CallbackQueryHandler,
    MessageHandler,
    filters
)

# ==========================
# Configuration
# ==========================

BOT_TOKEN = "8556360179:AAHPYA9OTT704nu_gPQwVNmO8AaXL5SKJcI"
DATABASE_API_URL = "http://165.22.138.182:80/search"
ADMIN_USERNAME = "@OpCrime1312"
OWNER_IDS = ["8090221811", "8005797405"]

# Response time settings
MAX_WAIT_TIME = 120
STATUS_UPDATE_INTERVAL = 10
API_TIMEOUT = 30

# Search limits
FREE_MAX_SEARCHES = 10
PREMIUM_MAX_SEARCHES = 50
FREE_RATELIMIT = 30

# Database
DATABASE_FILE = "users.json"
MAX_REQUESTS_PER_MINUTE = 2

# ==========================
# Logging Setup
# ==========================

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ==========================
# Global State
# ==========================

admins_cache = []
user_temp_data = {}
user_request_count = {}
request_count_lock = threading.Lock()
active_searches = {}
user_cooldowns = {}
daily_search_count = {}

# ==========================
# Database Functions
# ==========================

def load_db():
    try:
        if os.path.exists(DATABASE_FILE):
            with open(DATABASE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        else:
            return create_default_db()
    except Exception as e:
        logger.error(f"Error loading database: {e}")
        return create_default_db()

def create_default_db():
    default = {
        "users": {},
        "admins": OWNER_IDS.copy(),
        "premium_users": [],
        "settings": {
            "free_enabled": True,
            "maintenance": False,
            "welcome_message": "Welcome to LeaksFraud Database Bot"
        },
        "stats": {
            "total_searches": 0,
            "premium_searches": 0,
            "total_users": 0,
            "broadcasts_sent": 0,
            "points_added": 0,
            "premium_upgrades": 0
        },
        "broadcast_history": [],
        "transactions": []
    }
    save_db(default)
    return default

def save_db(data):
    try:
        with open(DATABASE_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Error saving database: {e}")

def get_user(user_id):
    db = load_db()
    uid = str(user_id)
    if uid not in db["users"]:
        return {}
    return db["users"][uid]

def update_user(user_id, data):
    db = load_db()
    uid = str(user_id)
    db["users"][uid] = {**db["users"].get(uid, {}), **data}
    save_db(db)

def create_user_if_not_exists(user_id, username):
    db = load_db()
    uid = str(user_id)
    
    if uid not in db["users"]:
        user_data = {
            "username": username or "Unknown",
            "joined": datetime.now().isoformat(),
            "points": 0,
            "searches": 0,
            "premium_searches": 0,
            "banned": False,
            "premium": False,
            "last_active": datetime.now().isoformat()
        }
        db["users"][uid] = user_data
        db["stats"]["total_users"] = db["stats"].get("total_users", 0) + 1
        save_db(db)
        return user_data
    else:
        # Update username and last active
        db["users"][uid]["username"] = username or db["users"][uid].get("username", "Unknown")
        db["users"][uid]["last_active"] = datetime.now().isoformat()
        save_db(db)
        return db["users"][uid]

def add_points(user_id, amount, admin_id=None, reason=""):
    db = load_db()
    uid = str(user_id)
    
    create_user_if_not_exists(user_id, "Unknown")
    
    current = db["users"][uid].get("points", 0)
    new_balance = max(0, current + amount)
    db["users"][uid]["points"] = new_balance
    
    # Record transaction
    transaction = {
        "user_id": uid,
        "type": "points_added",
        "amount": amount,
        "admin_id": str(admin_id) if admin_id else "system",
        "reason": reason or "Manual addition",
        "timestamp": datetime.now().isoformat(),
        "old_balance": current,
        "new_balance": new_balance
    }
    db["transactions"].append(transaction)
    
    # Update stats
    db["stats"]["points_added"] = db["stats"].get("points_added", 0) + max(0, amount)
    
    save_db(db)
    
    # Notify user
    if amount > 0:
        notify_user(user_id, 
                   f"🎉 Points Added!\n"
                   f"Amount: +{amount} points\n"
                   f"Reason: {reason or 'Admin addition'}\n"
                   f"New Balance: {new_balance} points")
    
    return new_balance

def set_premium(user_id, status=True, admin_id=None, reason=""):
    db = load_db()
    uid = str(user_id)
    
    create_user_if_not_exists(user_id, "Unknown")
    
    old_status = db["users"][uid].get("premium", False)
    db["users"][uid]["premium"] = status
    
    # Update premium users list
    if status and uid not in db["premium_users"]:
        db["premium_users"].append(uid)
    elif not status and uid in db["premium_users"]:
        db["premium_users"].remove(uid)
    
    # Record transaction
    transaction = {
        "user_id": uid,
        "type": "premium_status_change",
        "old_status": old_status,
        "new_status": status,
        "admin_id": str(admin_id) if admin_id else "system",
        "reason": reason or "Manual change",
        "timestamp": datetime.now().isoformat()
    }
    db["transactions"].append(transaction)
    
    # Update stats
    if status and not old_status:
        db["stats"]["premium_upgrades"] = db["stats"].get("premium_upgrades", 0) + 1
    
    save_db(db)
    
    # Notify user
    if status:
        notify_user(user_id,
                   f"⭐ Premium Status Activated!\n"
                   f"You are now a Premium user!\n"
                   f"Benefits:\n"
                   f"• {PREMIUM_MAX_SEARCHES} daily searches\n"
                   f"• No cooldown\n"
                   f"• Full results access\n"
                   f"Reason: {reason or 'Admin upgrade'}")
    else:
        notify_user(user_id,
                   f"⚠️ Premium Status Removed\n"
                   f"You are now a Free user\n"
                   f"Reason: {reason or 'Admin action'}")
    
    return status

def is_admin(user_id):
    db = load_db()
    return str(user_id) in db["admins"]

def is_banned(user_id):
    user = get_user(user_id)
    return user.get("banned", False)

def is_premium(user_id):
    db = load_db()
    uid = str(user_id)
    return uid in db["premium_users"]

def increment_search(user_id, premium=False):
    db = load_db()
    uid = str(user_id)
    
    if uid not in db["users"]:
        create_user_if_not_exists(user_id, "Unknown")
    
    db["users"][uid]["searches"] = db["users"][uid].get("searches", 0) + 1
    if premium:
        db["users"][uid]["premium_searches"] = db["users"][uid].get("premium_searches", 0) + 1
    
    db["stats"]["total_searches"] = db["stats"].get("total_searches", 0) + 1
    if premium:
        db["stats"]["premium_searches"] = db["stats"].get("premium_searches", 0) + 1
    
    save_db(db)

def get_settings():
    db = load_db()
    return db["settings"]

def update_settings(new_settings):
    db = load_db()
    db["settings"].update(new_settings)
    save_db(db)

def get_stats():
    db = load_db()
    return db["stats"]

def record_transaction(user_id, transaction_type, data):
    db = load_db()
    transaction = {
        "user_id": str(user_id),
        "type": transaction_type,
        "data": data,
        "timestamp": datetime.now().isoformat()
    }
    db.setdefault("transactions", []).append(transaction)
    save_db(db)

# ==========================
# Notification System
# ==========================

async def notify_user(user_id, message):
    """Send notification to user"""
    try:
        from telegram.error import TelegramError
        app = Application.builder().token(BOT_TOKEN).build()
        await app.initialize()
        await app.bot.send_message(chat_id=user_id, text=message)
        await app.shutdown()
    except Exception as e:
        logger.error(f"Failed to notify user {user_id}: {e}")

# ==========================
# Rate Limiting & Cooldowns
# ==========================

def check_rate_limit(user_id):
    with request_count_lock:
        now = time.time()
        uid = str(user_id)
        
        if uid not in user_request_count:
            user_request_count[uid] = []
        
        # Clean old requests
        user_request_count[uid] = [
            t for t in user_request_count[uid] if now - t < 60
        ]
        
        if len(user_request_count[uid]) >= MAX_REQUESTS_PER_MINUTE:
            return False
        
        user_request_count[uid].append(now)
        return True

def check_daily_limit(user_id):
    uid = str(user_id)
    today = datetime.now().strftime('%Y-%m-%d')
    daily_key = f"{uid}_{today}"
    
    max_searches = PREMIUM_MAX_SEARCHES if is_premium(uid) else FREE_MAX_SEARCHES
    used_searches = daily_search_count.get(daily_key, 0)
    
    if used_searches >= max_searches:
        return False, used_searches, max_searches
    
    return True, used_searches, max_searches

def check_cooldown(user_id):
    uid = str(user_id)
    
    if is_premium(uid):
        return True, 0
    
    now = time.time()
    if uid in user_cooldowns:
        time_passed = now - user_cooldowns[uid]
        if time_passed < FREE_RATELIMIT:
            wait_time = FREE_RATELIMIT - int(time_passed)
            return False, wait_time
    
    return True, 0

# ==========================
# API Search Function
# ==========================

async def search_api_with_waiting(query, user_id, update_func, chat_id, msg_id):
    start_time = time.time()
    search_id = f"{user_id}_{int(start_time)}"
    uid = str(user_id)
    
    active_searches[uid] = {
        "search_id": search_id,
        "start_time": start_time,
        "query": query,
        "status_msg_id": msg_id,
        "last_update": start_time,
        "status_counter": 0
    }
    
    encoded_query = quote_plus(query)
    api_url = f"{DATABASE_API_URL}?url={encoded_query}"
    
    logger.info(f"API Search: {query} for user {user_id}")
    
    # Initial status
    await update_status_message(
        update_func, chat_id, msg_id, query, 
        0, 1, search_id, user_id, "🔍 Searching databases..."
    )
    
    try:
        elapsed_time = 0
        status_counter = 1
        
        while elapsed_time < MAX_WAIT_TIME:
            current_time = time.time()
            elapsed_time = current_time - start_time
            
            if elapsed_time >= status_counter * STATUS_UPDATE_INTERVAL:
                status_counter += 1
                status_text = get_search_status(status_counter)
                await update_status_message(
                    update_func, chat_id, msg_id, query, 
                    elapsed_time, status_counter, search_id, user_id, status_text
                )
                
                if uid in active_searches:
                    active_searches[uid]["status_counter"] = status_counter
                    active_searches[uid]["last_update"] = current_time
            
            try:
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
                }
                
                response = requests.get(api_url, headers=headers, timeout=API_TIMEOUT)
                
                if response.status_code == 200:
                    data = response.json()
                    
                    if uid in active_searches:
                        del active_searches[uid]
                    
                    response_time = time.time() - start_time
                    
                    if data.get('status') == 'success' and data.get('data'):
                        await update_func(
                            chat_id, msg_id,
                            f"✅ Search Completed!\n"
                            f"Query: {query}\n"
                            f"Time: {response_time:.1f}s\n"
                            f"Results: {len(data.get('data', []))} credentials found\n"
                            f"Status: Success ✅"
                        )
                        
                        return {
                            'data': data,
                            'query': query,
                            'response_time': response_time,
                            'search_id': search_id,
                            'success': True
                        }
                    else:
                        await update_func(
                            chat_id, msg_id,
                            f"⚠️ Search Completed - No Results\n"
                            f"Query: {query}\n"
                            f"Time: {response_time:.1f}s\n"
                            f"Status: No data found in databases"
                        )
                        
                        return {
                            'data': data,
                            'query': query,
                            'response_time': response_time,
                            'search_id': search_id,
                            'success': False,
                            'message': 'No data found'
                        }
                else:
                    logger.warning(f"API status {response.status_code}")
            
            except requests.exceptions.Timeout:
                pass
            except requests.exceptions.RequestException as e:
                logger.warning(f"Request error: {e}")
            except json.JSONDecodeError:
                logger.warning("API returned invalid JSON")
            
            await asyncio.sleep(5)
        
        response_time = time.time() - start_time
        
        if uid in active_searches:
            del active_searches[uid]
        
        await update_func(
            chat_id, msg_id,
            f"⏰ Search Timed Out!\n"
            f"Query: {query}\n"
            f"Time: {response_time:.1f}s\n"
            f"Max wait: {MAX_WAIT_TIME}s\n"
            f"API not responding. Try again later."
        )
        return {
            'data': {},
            'query': query,
            'response_time': response_time,
            'search_id': search_id,
            'success': False,
            'message': 'Request timeout'
        }
        
    except Exception as e:
        logger.error(f"Search error: {str(e)}")
        
        if uid in active_searches:
            del active_searches[uid]
        
        await update_func(
            chat_id, msg_id,
            f"❌ Search Failed!\n"
            f"Query: {query}\n"
            f"Error: Internal error\n"
            f"Try again later."
        )
        return {
            'data': {},
            'query': query,
            'response_time': time.time() - start_time if 'start_time' in locals() else 0,
            'search_id': search_id,
            'success': False,
            'message': str(e)[:100]
        }

def get_search_status(status_counter):
    status_messages = [
        "🔍 Searching databases...",
        "📡 Connecting to API server...",
        "🔄 Sending search request...",
        "⏳ Waiting for API response...",
        "⚡ API is processing request...",
        "📥 Receiving data from databases...",
        "🔧 Processing results...",
        "📊 Analyzing credentials...",
        "✨ Finalizing search...",
        "✅ Almost done..."
    ]
    
    status_idx = min(status_counter - 1, len(status_messages) - 1)
    return status_messages[status_idx]

async def update_status_message(
    update_func, chat_id, msg_id, query, 
    elapsed_time, status_counter, search_id, user_id, status_text
):
    progress_percent = min(int((elapsed_time / MAX_WAIT_TIME) * 100), 100)
    progress_bar = "█" * (progress_percent // 10) + "░" * (10 - (progress_percent // 10))
    
    message = (
        f"🔎 ACTIVE SEARCH\n"
        f"═══════════════════════\n"
        f"📋 Query: {query}\n"
        f"👤 User: {user_id}\n"
        f"🆔 Search ID: {search_id[-8:]}\n\n"
        f"📊 STATUS:\n"
        f"{status_text}\n"
        f"⏱️ Elapsed: {elapsed_time:.1f} seconds\n"
        f"⏰ Max Wait: {MAX_WAIT_TIME} seconds\n\n"
        f"📈 Progress: {progress_bar} {progress_percent}%\n"
        f"🔄 Searching multiple databases..."
    )
    
    try:
        await update_func(chat_id, msg_id, message)
    except:
        pass

# ==========================
# Formatting Functions
# ==========================

def format_username_password(data, limit=5):
    """Format as Username:Password (first 5)"""
    credentials = data.get('data', [])
    result = []
    
    for i, cred in enumerate(credentials[:limit]):
        username = cred.get('Username', 'N/A')
        password = cred.get('Password', 'N/A')
        result.append(f"{username}:{password}")
    
    return "\n".join(result)

def format_url_username_password(data, limit=5):
    """Format as URL:Username:Password (first 5)"""
    credentials = data.get('data', [])
    result = []
    
    for i, cred in enumerate(credentials[:limit]):
        url = cred.get('URL', 'N/A')
        username = cred.get('Username', 'N/A')
        password = cred.get('Password', 'N/A')
        result.append(f"{url}:{username}:{password}")
    
    return "\n".join(result)

def format_full_results(data, query, user_id, format_type):
    """Format full results based on type"""
    credentials = data.get('data', [])
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    
    if format_type == "full":
        content = []
        content.append("=" * 60)
        content.append("LEAKSFRAUD DATABASE - FULL RESULTS")
        content.append("=" * 60)
        content.append(f"Search Query: {query}")
        content.append(f"User ID: {user_id}")
        content.append(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        content.append(f"Format: URL:Username:Password")
        content.append(f"Results: {len(credentials)} credentials")
        content.append("=" * 60)
        content.append("")
        
        for idx, cred in enumerate(credentials, 1):
            url = cred.get('URL', 'N/A')
            username = cred.get('Username', 'N/A')
            password = cred.get('Password', 'N/A')
            content.append(f"{idx:04d}. {url}:{username}:{password}")
        
        content.append("")
        content.append("=" * 60)
        content.append("LeaksFraud OSINT Database v4.2")
        content.append(f"Support: {ADMIN_USERNAME}")
        content.append("=" * 60)
        
        return '\n'.join(content), len(credentials)
    
    elif format_type == "creds":
        content = []
        content.append("=" * 60)
        content.append("LEAKSFRAUD DATABASE - CREDENTIALS ONLY")
        content.append("=" * 60)
        content.append(f"Search Query: {query}")
        content.append(f"User ID: {user_id}")
        content.append(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        content.append(f"Format: Username:Password")
        content.append(f"Results: {len(credentials)} credentials")
        content.append("=" * 60)
        content.append("")
        
        for idx, cred in enumerate(credentials, 1):
            username = cred.get('Username', 'N/A')
            password = cred.get('Password', 'N/A')
            content.append(f"{idx:04d}. {username}:{password}")
        
        content.append("")
        content.append("=" * 60)
        content.append("LeaksFraud OSINT Database v4.2")
        content.append(f"Support: {ADMIN_USERNAME}")
        content.append("=" * 60)
        
        return '\n'.join(content), len(credentials)
    
    else:  # raw
        content = []
        content.append("=" * 60)
        content.append("LEAKSFRAUD DATABASE - RAW API RESPONSE")
        content.append("=" * 60)
        content.append(f"Search Query: {query}")
        content.append(f"User ID: {user_id}")
        content.append(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        content.append(f"Format: Raw JSON")
        content.append("=" * 60)
        content.append("")
        content.append(json.dumps(data, indent=2))
        content.append("")
        content.append("=" * 60)
        content.append("LeaksFraud OSINT Database v4.2")
        content.append("=" * 60)
        
        return '\n'.join(content), 0

def save_formatted_file(content, user_id, filename_prefix):
    if not os.path.exists("results"):
        os.makedirs("results")
    
    timestamp = int(time.time())
    filename = f"results/{filename_prefix}_{user_id}_{timestamp}.txt"
    
    with open(filename, 'w', encoding='utf-8') as f:
        f.write(content)
    
    return filename

# ==========================
# User Commands
# ==========================

async def start_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    settings = get_settings()
    if settings.get("maintenance", False):
        return await update.message.reply_text(
            "⚠️ Bot is under maintenance.\n"
            f"Contact: {ADMIN_USERNAME}"
        )
    
    user_data = create_user_if_not_exists(uid, user.username)
    
    user_status = "⭐ PREMIUM" if is_premium(uid) else "🆓 FREE"
    free_status = "✅ ENABLED" if settings.get("free_enabled", True) else "❌ DISABLED"
    
    msg = (
        f"🔐 Welcome to LeaksFraud Database Bot v4.2\n\n"
        f"👤 Your ID: {uid}\n"
        f"⭐ Status: {user_status}\n"
        f"🆓 Free Search: {free_status}\n"
        f"💰 Points: {user_data.get('points', 0)}\n\n"
        f"📋 Commands:\n"
        f"• /search <domain> - Free search (5 results)\n"
        f"• /premium <domain> - Premium search (full results)\n"
        f"• /myplan - Account information\n"
        f"• /buy - Purchase points\n"
        f"• /stats - Bot statistics\n"
        f"• /help - Show help\n\n"
        f"⏱️ Max wait: {MAX_WAIT_TIME}s\n"
        f"👨‍💻 Support: {ADMIN_USERNAME}"
    )
    
    await update.message.reply_text(msg)

async def search_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if is_banned(uid):
        return await update.message.reply_text("❌ Account banned")
    
    settings = get_settings()
    if settings.get("maintenance", False):
        return await update.message.reply_text("⚠️ Bot under maintenance")
    
    if not settings.get("free_enabled", True):
        return await update.message.reply_text(
            "❌ Free search disabled. Use /premium"
        )
    
    if not check_rate_limit(uid):
        return await update.message.reply_text("⏰ Rate limit exceeded (2/min)")
    
    cooldown_ok, wait_time = check_cooldown(uid)
    if not cooldown_ok:
        return await update.message.reply_text(f"⏳ Cooldown: Wait {wait_time}s")
    
    limit_ok, used, max_limit = check_daily_limit(uid)
    if not limit_ok:
        return await update.message.reply_text(
            f"📊 Daily limit reached!\n"
            f"Used: {used}/{max_limit}\n"
            f"Reset: Midnight UTC"
        )
    
    if uid in active_searches:
        return await update.message.reply_text("⚠️ You have an active search")
    
    if not ctx.args:
        return await update.message.reply_text(
            "📝 Usage: /search <domain>\n"
            "Example: /search dccshost.com\n"
            "Example: /search example.com"
        )
    
    query = " ".join(ctx.args).strip()
    
    if query.startswith(('http://', 'https://')):
        parsed = urlparse(query)
        query = parsed.netloc or parsed.path
    
    if query.startswith('www.'):
        query = query[4:]
    
    if not query or len(query) < 2:
        return await update.message.reply_text("❌ Invalid domain name")
    
    today = datetime.now().strftime('%Y-%m-%d')
    daily_key = f"{uid}_{today}"
    daily_search_count[daily_key] = daily_search_count.get(daily_key, 0) + 1
    
    if not is_premium(uid):
        user_cooldowns[uid] = time.time()
    
    msg = await update.message.reply_text(
        f"🔄 Starting FREE search...\n"
        f"📋 Query: {query}\n"
        f"📊 Status: Initializing..."
    )
    
    async def update_progress(chat_id, msg_id, text):
        try:
            await ctx.bot.edit_message_text(
                chat_id=chat_id,
                message_id=msg_id,
                text=text
            )
        except:
            pass
    
    api_result = await search_api_with_waiting(query, uid, update_progress, msg.chat_id, msg.message_id)
    
    if api_result and api_result.get('success'):
        increment_search(uid, False)
        
        data = api_result['data']
        credentials = data.get('data', [])
        
        if not credentials:
            await ctx.bot.send_message(
                msg.chat_id,
                f"❌ No results found for: {query}\n"
                f"⏱️ Time: {api_result['response_time']:.1f}s\n"
                f"📊 Searches left today: {max_limit - daily_search_count.get(daily_key, 0)}"
            )
            return
        
        # Show both formats
        user_pass_text = format_username_password(data, 5)
        url_user_pass_text = format_url_username_password(data, 5)
        
        result_msg = (
            f"✅ FREE SEARCH RESULTS\n"
            f"═══════════════════════\n"
            f"📋 Query: {query}\n"
            f"📊 Results: {len(credentials)} credentials found\n"
            f"⏱️ Time: {api_result['response_time']:.1f}s\n\n"
            f"👤 Username:Password (First 5):\n"
            f"{user_pass_text}\n\n"
            f"🌐 URL:Username:Password (First 5):\n"
            f"{url_user_pass_text}\n\n"
            f"📝 Note: Free users see first 5 results only\n"
            f"⭐ Use /premium for full results\n"
            f"📊 Searches left today: {max_limit - daily_search_count.get(daily_key, 0)}"
        )
        
        await ctx.bot.send_message(msg.chat_id, result_msg)
    else:
        error_msg = api_result.get('message', 'Unknown error') if api_result else 'No response'
        await ctx.bot.send_message(
            msg.chat_id,
            f"❌ Search failed!\n"
            f"📋 Query: {query}\n"
            f"⚠️ Error: {error_msg}\n"
            f"📊 Searches left today: {max_limit - daily_search_count.get(daily_key, 0)}"
        )

async def premium_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if is_banned(uid):
        return await update.message.reply_text("❌ Account banned")
    
    settings = get_settings()
    if settings.get("maintenance", False):
        return await update.message.reply_text("⚠️ Bot under maintenance")
    
    if uid in active_searches:
        return await update.message.reply_text("⚠️ You have an active search")
    
    user_data = get_user(uid)
    if user_data.get("points", 0) < 1:
        return await update.message.reply_text(
            f"💰 Insufficient points!\n"
            f"Your points: {user_data.get('points', 0)}\n"
            f"Required: 1 point\n\n"
            f"💳 Buy points: /buy\n"
            f"👨‍💻 Contact: {ADMIN_USERNAME}"
        )
    
    if not ctx.args:
        return await update.message.reply_text(
            "📝 Usage: /premium <domain>\n"
            "Example: /premium dccshost.com\n"
            "Cost: 1 point per search"
        )
    
    query = " ".join(ctx.args).strip()
    
    if query.startswith(('http://', 'https://')):
        parsed = urlparse(query)
        query = parsed.netloc or parsed.path
    
    if query.startswith('www.'):
        query = query[4:]
    
    if not query or len(query) < 2:
        return await update.message.reply_text("❌ Invalid domain name")
    
    user_temp_data[uid] = {
        "query": query,
        "timestamp": time.time()
    }
    
    msg = (
        f"⭐ PREMIUM SEARCH\n"
        f"═══════════════════════\n"
        f"📋 Query: {query}\n"
        f"💰 Your Points: {user_data.get('points', 0)}\n"
        f"💳 Cost: 1 point\n\n"
        f"📄 Select Format:\n\n"
        f"• Full: URL:Username:Password\n"
        f"• Creds: Username:Password\n"
        f"• Raw: Raw API response"
    )
    
    keyboard = [
        [
            InlineKeyboardButton("📁 Full", callback_data=f"format_full_{uid}"),
            InlineKeyboardButton("👤 Creds", callback_data=f"format_creds_{uid}"),
            InlineKeyboardButton("📊 Raw", callback_data=f"format_raw_{uid}")
        ],
        [
            InlineKeyboardButton("❌ Cancel", callback_data=f"cancel_{uid}")
        ]
    ]
    
    await update.message.reply_text(
        msg,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def format_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user = query.from_user
    uid = str(user.id)
    data = query.data
    
    if data.startswith("format_"):
        parts = data.split("_")
        if len(parts) < 3:
            return
        
        format_type = parts[1]
        target_uid = parts[2]
        
        if target_uid != uid:
            return await query.edit_message_text("❌ Not your selection")
        
        temp_data = user_temp_data.get(uid)
        if not temp_data:
            return await query.edit_message_text("❌ Session expired")
        
        search_query = temp_data["query"]
        user_data = get_user(uid)
        
        if user_data.get("points", 0) < 1:
            user_temp_data.pop(uid, None)
            return await query.edit_message_text("❌ Insufficient points")
        
        format_names = {
            "full": "URL:Username:Password",
            "creds": "Username:Password",
            "raw": "Raw API Response"
        }
        
        await query.edit_message_text(
            f"⭐ Processing premium search...\n"
            f"📋 Query: {search_query}\n"
            f"📄 Format: {format_names.get(format_type, 'Unknown')}\n"
            f"⏳ Searching databases..."
        )
        
        async def update_progress(chat_id, msg_id, text):
            try:
                await ctx.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=msg_id,
                    text=text
                )
            except:
                pass
        
        api_result = await search_api_with_waiting(
            search_query, uid, update_progress, 
            query.message.chat_id, query.message.message_id
        )
        
        if not api_result:
            user_temp_data.pop(uid, None)
            return
        
        if not api_result.get('success'):
            await ctx.bot.send_message(
                query.message.chat_id,
                f"❌ Search failed!\n"
                f"📋 Query: {search_query}\n"
                f"⚠️ Error: {api_result.get('message', 'Unknown')}\n"
                f"💰 Points not deducted"
            )
            user_temp_data.pop(uid, None)
            return
        
        user_data = get_user(uid)
        if user_data.get("points", 0) < 1:
            user_temp_data.pop(uid, None)
            return await ctx.bot.send_message(
                query.message.chat_id,
                "❌ Insufficient points!"
            )
        
        add_points(uid, -1, reason="Premium search")
        increment_search(uid, True)
        
        data = api_result['data']
        credentials = data.get('data', [])
        
        if not credentials:
            await ctx.bot.send_message(
                query.message.chat_id,
                f"❌ No results found for: {search_query}\n"
                f"💰 Point refunded"
            )
            add_points(uid, 1, reason="Search refund - no results")
            user_temp_data.pop(uid, None)
            return
        
        content, count = format_full_results(data, search_query, uid, format_type)
        filename = save_formatted_file(content, uid, f"premium_{format_type}")
        
        try:
            with open(filename, 'rb') as f:
                await ctx.bot.send_document(
                    chat_id=query.message.chat_id,
                    document=f,
                    filename=f"LeaksFraud_{search_query.replace('.', '_')}.txt",
                    caption=(
                        f"✅ PREMIUM SEARCH COMPLETE\n"
                        f"═══════════════════════\n"
                        f"📋 Query: {search_query}\n"
                        f"📄 Format: {format_names.get(format_type, 'Unknown')}\n"
                        f"📊 Results: {count} credentials\n"
                        f"⏱️ Time: {api_result['response_time']:.1f}s\n"
                        f"💰 Points Left: {user_data.get('points', 0) - 1}"
                    )
                )
            
            os.remove(filename)
        except Exception as e:
            logger.error(f"Error sending file: {e}")
            await ctx.bot.send_message(
                query.message.chat_id,
                f"✅ Search completed!\n"
                f"📋 Query: {search_query}\n"
                f"📊 Results: {count} credentials\n"
                f"⏱️ Time: {api_result['response_time']:.1f}s\n"
                f"📄 Format: {format_names.get(format_type, 'Unknown')}"
            )
        
        user_temp_data.pop(uid, None)
        
        await ctx.bot.send_message(
            query.message.chat_id,
            text=(
                f"⭐ Premium search completed!\n"
                f"═══════════════════════\n"
                f"📊 Total Searches: {user_data.get('searches', 0) + 1}\n"
                f"⭐ Premium Searches: {user_data.get('premium_searches', 0) + 1}\n"
                f"💰 Points Remaining: {user_data.get('points', 0) - 1}\n\n"
                f"🔄 New search: /premium"
            )
        )
    
    elif data.startswith("cancel_"):
        target_uid = data.split("_")[1]
        if target_uid == uid:
            user_temp_data.pop(uid, None)
            await query.edit_message_text("❌ Premium search cancelled.")

# ==========================
# Admin Commands
# ==========================

async def freeon_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(str(update.effective_user.id)):
        return
    
    update_settings({"free_enabled": True})
    await update.message.reply_text("✅ Free searches enabled")

async def freeoff_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(str(update.effective_user.id)):
        return
    
    update_settings({"free_enabled": False})
    await update.message.reply_text("❌ Free searches disabled")

async def maintenance_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(str(update.effective_user.id)):
        return
    
    settings = get_settings()
    new_status = not settings.get("maintenance", False)
    update_settings({"maintenance": new_status})
    
    status = "ON ✅" if new_status else "OFF ⭕"
    await update.message.reply_text(f"Maintenance mode: {status}")

async def addpoints_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if not is_admin(uid):
        return await update.message.reply_text("❌ Admin access required")
    
    if len(ctx.args) < 2:
        return await update.message.reply_text(
            "📝 Usage: /addpoints <user_id> <amount>\n"
            "Example: /addpoints 123456789 100\n"
            "Example: /addpoints 123456789 -50 (remove points)"
        )
    
    try:
        target_id = ctx.args[0]
        amount = int(ctx.args[1])
        
        # Get user info
        db = load_db()
        target_user = db["users"].get(str(target_id), {})
        username = target_user.get("username", "Unknown")
        
        # Add points
        new_balance = add_points(target_id, amount, admin_id=uid, 
                               reason=f"Admin {uid} added {amount} points")
        
        await update.message.reply_text(
            f"✅ Points updated!\n"
            f"👤 User: {username} ({target_id})\n"
            f"📝 Action: {'Added' if amount > 0 else 'Removed'} {abs(amount)} points\n"
            f"💰 New Balance: {new_balance} points\n"
            f"👨‍💻 Admin: {user.username or uid}"
        )
        
        # Notify user
        if amount != 0:
            action = "added" if amount > 0 else "removed"
            await notify_user(
                target_id,
                f"💰 Points Updated!\n"
                f"Admin has {action} {abs(amount)} points\n"
                f"New Balance: {new_balance} points\n"
                f"Admin: {user.username or uid}"
            )
            
    except ValueError:
        await update.message.reply_text("❌ Invalid amount. Must be a number.")
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {str(e)}")

async def addpremium_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if not is_admin(uid):
        return await update.message.reply_text("❌ Admin access required")
    
    if not ctx.args:
        return await update.message.reply_text(
            "📝 Usage: /addpremium <user_id>\n"
            "Example: /addpremium 123456789"
        )
    
    target_id = ctx.args[0]
    
    # Get user info
    db = load_db()
    target_user = db["users"].get(str(target_id), {})
    username = target_user.get("username", "Unknown")
    
    # Set premium
    set_premium(target_id, True, admin_id=uid, reason=f"Admin {uid} added premium")
    
    await update.message.reply_text(
        f"⭐ Premium status added!\n"
        f"👤 User: {username} ({target_id})\n"
        f"✅ Status: Premium Activated\n"
        f"👨‍💻 Admin: {user.username or uid}"
    )
    
    # Notify user
    await notify_user(
        target_id,
        f"⭐ Premium Status Activated!\n"
        f"Congratulations! You are now a Premium user.\n\n"
        f"Benefits:\n"
        f"• {PREMIUM_MAX_SEARCHES} daily searches\n"
        f"• No cooldown between searches\n"
        f"• Full results access\n"
        f"• Priority support\n\n"
        f"Admin: {user.username or uid}"
    )

async def removepremium_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if not is_admin(uid):
        return await update.message.reply_text("❌ Admin access required")
    
    if not ctx.args:
        return await update.message.reply_text(
            "📝 Usage: /removepremium <user_id>\n"
            "Example: /removepremium 123456789"
        )
    
    target_id = ctx.args[0]
    
    # Get user info
    db = load_db()
    target_user = db["users"].get(str(target_id), {})
    username = target_user.get("username", "Unknown")
    
    # Remove premium
    set_premium(target_id, False, admin_id=uid, reason=f"Admin {uid} removed premium")
    
    await update.message.reply_text(
        f"⚠️ Premium status removed!\n"
        f"👤 User: {username} ({target_id})\n"
        f"❌ Status: Premium Deactivated\n"
        f"👨‍💻 Admin: {user.username or uid}"
    )
    
    # Notify user
    await notify_user(
        target_id,
        f"⚠️ Premium Status Removed\n"
        f"Your premium status has been deactivated.\n\n"
        f"You are now a Free user with:\n"
        f"• {FREE_MAX_SEARCHES} daily searches\n"
        f"• {FREE_RATELIMIT}s cooldown\n"
        f"• Limited results\n\n"
        f"Admin: {user.username or uid}"
    )

async def ban_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if not is_admin(uid):
        return await update.message.reply_text("❌ Admin access required")
    
    if not ctx.args:
        return await update.message.reply_text(
            "📝 Usage: /ban <user_id> [reason]\n"
            "Example: /ban 123456789 Spamming"
        )
    
    target_id = ctx.args[0]
    reason = " ".join(ctx.args[1:]) or "No reason provided"
    
    db = load_db()
    target_uid = str(target_id)
    
    if target_uid not in db["users"]:
        create_user_if_not_exists(target_id, "Unknown")
    
    db["users"][target_uid]["banned"] = True
    db["users"][target_uid]["ban_reason"] = reason
    db["users"][target_uid]["ban_date"] = datetime.now().isoformat()
    db["users"][target_uid]["banned_by"] = uid
    
    save_db(db)
    
    await update.message.reply_text(
        f"🚫 User banned!\n"
        f"👤 ID: {target_id}\n"
        f"📝 Reason: {reason}\n"
        f"👨‍💻 Admin: {user.username or uid}"
    )
    
    # Notify user
    await notify_user(
        target_id,
        f"🚫 Account Banned!\n"
        f"Your account has been banned from LeaksFraud Bot.\n\n"
        f"Reason: {reason}\n"
        f"Admin: {user.username or uid}\n"
        f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    )

async def unban_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if not is_admin(uid):
        return await update.message.reply_text("❌ Admin access required")
    
    if not ctx.args:
        return await update.message.reply_text(
            "📝 Usage: /unban <user_id>\n"
            "Example: /unban 123456789"
        )
    
    target_id = ctx.args[0]
    
    db = load_db()
    target_uid = str(target_id)
    
    if target_uid not in db["users"]:
        return await update.message.reply_text("❌ User not found")
    
    db["users"][target_uid]["banned"] = False
    if "ban_reason" in db["users"][target_uid]:
        del db["users"][target_uid]["ban_reason"]
    
    save_db(db)
    
    await update.message.reply_text(
        f"✅ User unbanned!\n"
        f"👤 ID: {target_id}\n"
        f"👨‍💻 Admin: {user.username or uid}"
    )
    
    # Notify user
    await notify_user(
        target_id,
        f"✅ Account Unbanned!\n"
        f"Your account has been unbanned.\n"
        f"You can now use the bot again.\n\n"
        f"Admin: {user.username or uid}"
    )

async def broadcast_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if not is_admin(uid):
        return await update.message.reply_text("❌ Admin access required")
    
    if not ctx.args:
        return await update.message.reply_text(
            "📝 Usage: /broadcast <message>\n"
            "Example: /broadcast New update available!"
        )
    
    message = " ".join(ctx.args)
    
    db = load_db()
    users = db["users"]
    
    await update.message.reply_text(f"📢 Broadcasting to {len(users)} users...")
    
    success = 0
    failed = 0
    
    for user_id, user_data in users.items():
        try:
            if not user_data.get("banned", False):
                await notify_user(user_id, f"📢 Announcement:\n\n{message}")
                success += 1
            await asyncio.sleep(0.1)  # Rate limiting
        except:
            failed += 1
    
    # Record broadcast
    broadcast_record = {
        "admin_id": uid,
        "message": message,
        "timestamp": datetime.now().isoformat(),
        "success": success,
        "failed": failed,
        "total": len(users)
    }
    db["broadcast_history"].append(broadcast_record)
    db["stats"]["broadcasts_sent"] = db["stats"].get("broadcasts_sent", 0) + 1
    save_db(db)
    
    await update.message.reply_text(
        f"✅ Broadcast complete!\n"
        f"📤 Sent: {success}\n"
        f"❌ Failed: {failed}\n"
        f"👥 Total: {len(users)}"
    )

# ==========================
# User Info Commands
# ==========================

async def myplan_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    user_data = get_user(uid)
    if not user_data:
        user_data = create_user_if_not_exists(uid, user.username)
    
    today = datetime.now().strftime('%Y-%m-%d')
    daily_key = f"{uid}_{today}"
    
    used_searches = daily_search_count.get(daily_key, 0)
    max_searches = PREMIUM_MAX_SEARCHES if is_premium(uid) else FREE_MAX_SEARCHES
    remaining = max_searches - used_searches
    
    cooldown_ok, wait_time = check_cooldown(uid)
    
    settings = get_settings()
    free_status = "✅ ENABLED" if settings.get("free_enabled", True) else "❌ DISABLED"
    
    # Calculate next reset
    now = datetime.now()
    tomorrow = now + timedelta(days=1)
    reset_time = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 0, 0, 0)
    time_to_reset = reset_time - now
    hours, remainder = divmod(time_to_reset.seconds, 3600)
    minutes, _ = divmod(remainder, 60)
    
    msg = (
        f"📊 ACCOUNT INFORMATION\n"
        f"═══════════════════════\n"
        f"👤 User ID: {uid}\n"
        f"📛 Username: @{user_data.get('username', 'N/A')}\n"
        f"⭐ Status: {'⭐ PREMIUM' if is_premium(uid) else '🆓 FREE'}\n"
        f"🆓 Free Search: {free_status}\n\n"
        f"💰 POINTS: {user_data.get('points', 0)}\n"
        f"🔍 Total Searches: {user_data.get('searches', 0)}\n"
        f"⭐ Premium Searches: {user_data.get('premium_searches', 0)}\n\n"
        f"📅 DAILY LIMIT:\n"
        f"Used: {used_searches}/{max_searches}\n"
        f"Remaining: {remaining}\n"
        f"⏳ Reset in: {hours}h {minutes}m\n\n"
        f"⏰ COOLDOWN:\n"
        f"{'✅ Ready' if is_premium(uid) else f'⏳ {wait_time}s' if not cooldown_ok else '✅ Ready'}\n\n"
        f"📅 Joined: {user_data.get('joined', 'Unknown')[:10]}"
    )
    
    await update.message.reply_text(msg)

async def buy_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = (
        f"💰 PREMIUM POINTS STORE\n"
        f"═══════════════════════\n\n"
        f"Packages:\n"
        f"• 50 Points - $5\n"
        f"• 150 Points - $12\n"
        f"• 300 Points - $20\n"
        f"• 500 Points - $30\n\n"
        f"Benefits of Premium:\n"
        f"⭐ {PREMIUM_MAX_SEARCHES} daily searches\n"
        f"⭐ No cooldown\n"
        f"⭐ Full results access\n"
        f"⭐ Priority support\n\n"
        f"👨‍💻 Contact: {ADMIN_USERNAME}\n\n"
        f"👤 Your ID: {update.effective_user.id}"
    )
    
    keyboard = [[InlineKeyboardButton("👨‍💻 Contact Admin", url=f"https://t.me/OpCrime1312")]]
    await update.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

async def stats_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    db = load_db()
    stats = db["stats"]
    settings = db["settings"]
    
    active_users = sum(1 for user in db["users"].values() if not user.get("banned", False))
    premium_count = len(db["premium_users"])
    
    # Calculate today's searches
    today = datetime.now().strftime('%Y-%m-%d')
    today_searches = sum(1 for key in daily_search_count if key.endswith(f"_{today}"))
    
    msg = (
        f"📊 BOT STATISTICS\n"
        f"═══════════════════════\n\n"
        f"👥 USERS:\n"
        f"Total: {stats.get('total_users', 0)}\n"
        f"Active: {active_users}\n"
        f"Premium: {premium_count}\n"
        f"Banned: {sum(1 for u in db['users'].values() if u.get('banned', False))}\n\n"
        f"🔍 SEARCHES:\n"
        f"Total: {stats.get('total_searches', 0)}\n"
        f"Today: {today_searches}\n"
        f"Premium: {stats.get('premium_searches', 0)}\n"
        f"Free: {stats.get('total_searches', 0) - stats.get('premium_searches', 0)}\n\n"
        f"💰 TRANSACTIONS:\n"
        f"Points Added: {stats.get('points_added', 0)}\n"
        f"Premium Upgrades: {stats.get('premium_upgrades', 0)}\n"
        f"Broadcasts: {stats.get('broadcasts_sent', 0)}\n\n"
        f"⚙️ SYSTEM:\n"
        f"Free Search: {'✅ ON' if settings['free_enabled'] else '❌ OFF'}\n"
        f"Maintenance: {'⚠️ ON' if settings['maintenance'] else '✅ OFF'}\n"
        f"Daily Free: {FREE_MAX_SEARCHES}\n"
        f"Daily Premium: {PREMIUM_MAX_SEARCHES}"
    )
    
    await update.message.reply_text(msg)

async def help_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = (
        f"📚 HELP & INFORMATION\n"
        f"═══════════════════════\n\n"
        f"📋 Commands:\n\n"
        f"🔍 /search <domain>\n"
        f"  Free search (5 results)\n"
        f"  Limit: {FREE_MAX_SEARCHES}/day\n"
        f"  Cooldown: {FREE_RATELIMIT}s\n\n"
        f"⭐ /premium <domain>\n"
        f"  Premium search (full results)\n"
        f"  Cost: 1 point\n"
        f"  Format options\n\n"
        f"📊 /myplan\n"
        f"  Account information\n\n"
        f"💰 /buy\n"
        f"  Purchase points\n\n"
        f"📈 /stats\n"
        f"  Bot statistics\n\n"
        f"❌ /cancel\n"
        f"  Cancel active search\n\n"
        f"👨‍💻 Admin Commands (Owner only):\n"
        f"  /admin - Admin panel\n"
        f"  /addpoints - Add points to user\n"
        f"  /addpremium - Add premium status\n"
        f"  /removepremium - Remove premium\n"
        f"  /ban - Ban user\n"
        f"  /unban - Unban user\n"
        f"  /broadcast - Send announcement\n\n"
        f"👨‍💻 SUPPORT: {ADMIN_USERNAME}"
    )
    
    await update.message.reply_text(msg)

async def cancel_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if uid not in active_searches:
        return await update.message.reply_text("❌ No active search")
    
    del active_searches[uid]
    
    today = datetime.now().strftime('%Y-%m-%d')
    daily_key = f"{uid}_{today}"
    if daily_key in daily_search_count and daily_search_count[daily_key] > 0:
        daily_search_count[daily_key] -= 1
    
    await update.message.reply_text("✅ Search cancelled")

async def admin_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = str(user.id)
    
    if not is_admin(uid):
        return await update.message.reply_text("❌ Admin access required")
    
    db = load_db()
    stats = db["stats"]
    settings = db["settings"]
    
    current_active = len(active_searches)
    
    msg = (
        f"👨‍💻 ADMIN PANEL\n"
        f"═══════════════════════\n\n"
        f"📊 Statistics:\n"
        f"Total Searches: {stats.get('total_searches', 0)}\n"
        f"Premium Searches: {stats.get('premium_searches', 0)}\n"
        f"Total Users: {stats.get('total_users', 0)}\n"
        f"Active Searches: {current_active}\n\n"
        f"⚙️ Settings:\n"
        f"Free Search: {'✅ ON' if settings['free_enabled'] else '❌ OFF'}\n"
        f"Maintenance: {'⚠️ ON' if settings['maintenance'] else '✅ OFF'}\n\n"
        f"📋 Commands:\n"
        f"🆓 /freeon - Enable free searches\n"
        f"❌ /freeoff - Disable free searches\n"
        f"⚙️ /maintenance - Toggle maintenance\n"
        f"💰 /addpoints <id> <amount>\n"
        f"⭐ /addpremium <user_id>\n"
        f"❌ /removepremium <user_id>\n"
        f"🚫 /ban <user_id> [reason]\n"
        f"✅ /unban <user_id>\n"
        f"📢 /broadcast <message>\n"
        f"📊 /stats - Detailed statistics"
    )
    
    await update.message.reply_text(msg)

# ==========================
# Main Application
# ==========================

def main():
    app = Application.builder().token(BOT_TOKEN).build()
    
    # User Commands
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("search", search_cmd))
    app.add_handler(CommandHandler("premium", premium_cmd))
    app.add_handler(CommandHandler("myplan", myplan_cmd))
    app.add_handler(CommandHandler("buy", buy_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("cancel", cancel_cmd))
    
    # Admin Commands
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CommandHandler("freeon", freeon_cmd))
    app.add_handler(CommandHandler("freeoff", freeoff_cmd))
    app.add_handler(CommandHandler("maintenance", maintenance_cmd))
    app.add_handler(CommandHandler("addpoints", addpoints_cmd))
    app.add_handler(CommandHandler("addpremium", addpremium_cmd))
    app.add_handler(CommandHandler("removepremium", removepremium_cmd))
    app.add_handler(CommandHandler("ban", ban_cmd))
    app.add_handler(CommandHandler("unban", unban_cmd))
    app.add_handler(CommandHandler("broadcast", broadcast_cmd))
    
    # Callback Handlers
    app.add_handler(CallbackQueryHandler(format_callback, pattern="^format_"))
    app.add_handler(CallbackQueryHandler(format_callback, pattern="^cancel_"))
    
    # Load existing premium users
    db = load_db()
    premium_users_list = db.get("premium_users", [])
    print(f"Loaded {len(premium_users_list)} premium users from database")
    
    print("=" * 60)
    print("LEAKSFRAUD DATABASE BOT v4.2")
    print("=" * 60)
    print(f"🤖 Bot Token: {BOT_TOKEN[:10]}...")
    print(f"🔗 API URL: {DATABASE_API_URL}")
    print(f"👨‍💻 Admin: {ADMIN_USERNAME}")
    print(f"⏱️ Max Wait: {MAX_WAIT_TIME}s")
    print(f"🆓 Free Searches/Day: {FREE_MAX_SEARCHES}")
    print(f"⭐ Premium Searches/Day: {PREMIUM_MAX_SEARCHES}")
    print(f"⏳ Free Cooldown: {FREE_RATELIMIT}s")
    print(f"📁 Database: {DATABASE_FILE}")
    print("=" * 60)
    print("✅ Bot is running...")
    print("=" * 60)
    
    try:
        app.run_polling(drop_pending_updates=True)
    except KeyboardInterrupt:
        print("\n🛑 Bot stopped by user")
    except Exception as e:
        print(f"❌ Error: {e}")
        traceback.print_exc()

if __name__ == "__main__":
    main()
