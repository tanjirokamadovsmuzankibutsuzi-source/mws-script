import os
import re
import json
import base64
import logging
import asyncio
import requests
import datetime
import pytz
import io

from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
    ConversationHandler,
    CallbackQueryHandler,
)
from github import Github

# ━━━━━━━━━━━━━━━━━━━ CONFIG ━━━━━━━━━━━━━━━━━━━

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
OWNER_ID = int(os.getenv("OWNER_ID"))
TMDB_API_KEY = os.getenv("TMDB_API_KEY")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
REPO_NAME = os.getenv("REPO_NAME")
DB_PATH = "database.json"

TARGET_CHANNELS = [int(x.strip()) for x in os.getenv("TARGET_CHANNELS", "").split(",") if x.strip()]
WEBSITE_URL = os.getenv("WEBSITE_URL")
ALERTS_CHANNEL_LINK = os.getenv("ALERTS_CHANNEL_LINK", "https://t.me/+n16SmkkrN7Q0OWNl")
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID", 0))

AUTH_FILE = "auth_users.txt"
USERS_FILE = "all_users.txt"
IST = pytz.timezone("Asia/Kolkata")

# Conversation states
EDIT_MENU, EDIT_INPUT = range(2)
GETLINK_SELECT, GETLINK_SOURCE = range(2, 4)

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
log = logging.getLogger("MWS")

# ━━━━━━━━━━━━━━━━━━━ UTILS ━━━━━━━━━━━━━━━━━━━

def load_list(f):
    """Load user IDs from file"""
    if not os.path.exists(f): 
        open(f, 'w').close()
        return []
    with open(f) as file:
        return [int(x.strip()) for x in file if x.strip().isdigit()]

def save_to_list(f, uid):
    """Save user ID to file"""
    users = load_list(f)
    if uid not in users:
        with open(f, 'a') as file:
            file.write(f"{uid}\n")

def get_role(uid):
    """Get user role"""
    if uid == OWNER_ID: 
        return "owner"
    if uid in load_list(AUTH_FILE): 
        return "auth"
    return "user"

async def send_log(ctx, txt):
    """Send log to log channel"""
    if LOG_CHANNEL_ID and LOG_CHANNEL_ID != 0:
        try:
            await ctx.bot.send_message(
                LOG_CHANNEL_ID, 
                f"📝 <b>Log:</b>\n{txt}", 
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            log.error(f"Log send error: {e}")

def ist_now():
    """Get current IST time"""
    return datetime.datetime.now(IST)

def extract_imdb_tmdb(text):
    """
    Extract IMDB or TMDB ID
    Supports: tt1234567, -imdb=tt1234567, -tmdb=123456
    Returns: (imdb_id, tmdb_id)
    """
    # Try -imdb= format
    imdb_match = re.search(r'-imdb\s*=\s*(tt\d{7,})', text, re.I)
    if imdb_match:
        return imdb_match.group(1), None
    
    # Try -tmdb= format
    tmdb_match = re.search(r'-tmdb\s*=\s*(\d+)', text, re.I)
    if tmdb_match:
        return None, tmdb_match.group(1)
    
    # Try standalone tt format
    standalone = re.search(r'\b(tt\d{7,})\b', text)
    if standalone:
        return standalone.group(1), None
    
    return None, None

def detect_audio(full_text, name):
    """
    🔥 ENHANCED AUDIO DETECTION with STRICT PRIORITY
    Priority: Manual Tag > Keywords > Auto-detect
    Output format: "Hindi | English | Tamil"
    """
    combined = (full_text + " " + name).upper()
    
    # 1. 🔥 HIGHEST PRIORITY: Manual Audio Tag
    manual = re.search(r"-?audLang\s*=\s*([a-z,]+)", full_text, re.I)
    if manual:
        codes = {
            'hin': 'Hindi', 'eng': 'English', 'tam': 'Tamil',
            'tel': 'Telugu', 'kan': 'Kannada', 'mal': 'Malayalam',
            'jap': 'Japanese', 'jpn': 'Japanese', 'kor': 'Korean',
            'chi': 'Chinese', 'spa': 'Spanish', 'fre': 'French',
            'ger': 'German', 'ita': 'Italian', 'por': 'Portuguese',
            'rus': 'Russian', 'ara': 'Arabic', 'ben': 'Bengali'
        }
        langs = [codes.get(c.strip().lower(), c.strip().title()) for c in manual.group(1).lower().split(',')]
        # 🔥 Use | separator for consistency
        return " | ".join(langs) if langs else "Hindi Dubbed"
    
    # 2. Keywords
    if "MULTI" in combined: 
        return "Multi Audio"
    if "DUAL" in combined: 
        return "Dual Audio"
    
    # 3. Auto-detect from filename
    detected = []
    if re.search(r"\bHIN\b", name.upper()): detected.append("Hindi")
    if re.search(r"\bENG\b", name.upper()): detected.append("English")
    if re.search(r"\bTAM\b", name.upper()): detected.append("Tamil")
    if re.search(r"\bTEL\b", name.upper()): detected.append("Telugu")
    if re.search(r"\bKAN\b", name.upper()): detected.append("Kannada")
    if re.search(r"\bMAL\b", name.upper()): detected.append("Malayalam")
    
    return " | ".join(detected) if detected else "Hindi Dubbed"

# ━━━━━━━━━━━━━━━━━━━ TAG SYSTEM ━━━━━━━━━━━━━━━━━━━

def extract_tags(text):
    """Extract special tags from text"""
    tags = []
    tag_patterns = {
        'exclusive': r'#?Exclusive\b',
        'trending': r'#?Trending\b',
        'firstonnet': r'#?FirstOnNet\b',
        'new': r'#?New\b'
    }
    
    for tag_key, pattern in tag_patterns.items():
        if re.search(pattern, text, re.I):
            tags.append(tag_key)
    
    return tags

def add_tag_timestamp(item):
    """Add timestamp to tags"""
    if 'tags' in item and item['tags']:
        if 'tag_added_at' not in item:
            item['tag_added_at'] = ist_now().isoformat()
    return item

def remove_expired_tags(item):
    """Remove tags older than 24 hours"""
    if 'tags' in item and item['tags'] and 'tag_added_at' in item:
        try:
            added_time = datetime.datetime.fromisoformat(item['tag_added_at'])
            if added_time.tzinfo is None:
                added_time = IST.localize(added_time)
            
            current_time = ist_now()
            hours_diff = (current_time - added_time).total_seconds() / 3600
            
            if hours_diff >= 24:
                item['tags'] = []
                item.pop('tag_added_at', None)
        except:
            pass
    return item

# ━━━━━━━━━━━━━━━━━━━ TMDB METADATA ━━━━━━━━━━━━━━━━━━━

def fetch_tmdb_from_imdb(imdb_id):
    """Fetch TMDB metadata from IMDB ID"""
    try:
        # Find TMDB ID
        find_url = f"https://api.themoviedb.org/3/find/{imdb_id}?api_key={TMDB_API_KEY}&external_source=imdb_id"
        data = requests.get(find_url, timeout=10).json()

        result = None
        media_type = None
        
        if data.get("movie_results"):
            result = data["movie_results"][0]
            media_type = "movie"
        elif data.get("tv_results"):
            result = data["tv_results"][0]
            media_type = "tv"

        if not result: 
            return None

        tmdb_id = result["id"]
        
        # Get full details
        info_url = f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}?api_key={TMDB_API_KEY}"
        info = requests.get(info_url, timeout=10).json()

        # Backdrop image (prefer backdrop over poster)
        backdrop = None
        if info.get("backdrop_path"):
            backdrop = f"https://image.tmdb.org/t/p/original{info['backdrop_path']}"
        elif info.get("poster_path"):
            backdrop = f"https://image.tmdb.org/t/p/original{info['poster_path']}"

        # Clean genres (max 3)
        genres_list = [g["name"] for g in info.get("genres", [])[:3]]
        genres = " | ".join(genres_list)

        return {
            "title": info.get("title") or info.get("name"),
            "year": (info.get("release_date") or info.get("first_air_date") or "")[:4],
            "rating": str(round(info.get("vote_average", 0), 1)),
            "genres": genres,
            "backdrop": backdrop,
            "type": media_type,
            "imdb_id": imdb_id
        }

    except Exception as e:
        log.error(f"TMDB fetch error: {e}")
        return None

# ━━━━━━━━━━━━━━━━━━━ SMART PARSER ━━━━━━━━━━━━━━━━━━━

def parse_input(text):
    """
    🔥 COMPLETE PARSER FIX
    - Proper link assignment per file
    - Custom buttons support
    - Audio format: | separator
    """
    lines = text.strip().splitlines()
    
    # Extract IMDB/TMDB
    imdb_id, tmdb_id = extract_imdb_tmdb(text)
    
    # Fetch metadata
    meta = {}
    if imdb_id:
        meta = fetch_tmdb_from_imdb(imdb_id) or {}
    elif tmdb_id:
        meta = fetch_tmdb_directly(tmdb_id, "movie")
        if not meta:
            meta = fetch_tmdb_directly(tmdb_id, "tv")
        if not meta:
            meta = {}

    files = []
    current_file = None
    bulk_audio = None

    # Find bulk audio tag
    for line in lines:
        line = line.strip()
        if re.match(r"^-audLang\s*=", line, re.I) and not re.search(r'\[.*(?:GB|MB|TB).*\]', line, re.I):
            bulk_audio = line
            break

    # Parse files line by line
    for line in lines:
        line = line.strip()
        
        # Skip empty, metadata lines, bulk audio
        if not line or line == bulk_audio:
            continue
        if re.search(r'^-(?:imdb|tmdb)\s*=', line, re.I):
            continue
        if re.match(r'^tt\d{7,}$', line):
            continue

        # Custom download button
        dlbtn_match = re.match(r'-dlbtn(\d+)<([^>]+)>\s*=\s*(.+)', line, re.I)
        if dlbtn_match and current_file:
            btn_text = dlbtn_match.group(2).strip()
            btn_url = dlbtn_match.group(3).strip()
            
            if 'custom_buttons' not in current_file:
                current_file['custom_buttons'] = []
            
            current_file['custom_buttons'].append({
                'text': btn_text,
                'url': base64.b64encode(btn_url.encode()).decode()
            })
            continue

        # URL links
        if re.match(r"https?://", line, re.I):
            if current_file:
                url_enc = base64.b64encode(line.encode()).decode()
                if "hub" in line.lower() or "hubcloud" in line.lower():
                    current_file['hub'] = url_enc
                elif "gdf" in line.lower() or "gdflix" in line.lower() or "drive" in line.lower():
                    current_file['gdf'] = url_enc
                elif not current_file['hub']:
                    current_file['hub'] = url_enc
                elif not current_file['gdf']:
                    current_file['gdf'] = url_enc
            continue

        # Filename with size
        m = re.search(r"^(.*?)\s*\[(\d+\.?\d*\s*(?:GB|MB|TB))\](.*)$", line, re.I)
        if m:
            # Save previous file
            if current_file:
                files.append(current_file)
            
            name = m.group(1).strip()
            size = m.group(2).strip().upper()
            after_size = m.group(3).strip() if len(m.groups()) > 2 else ""
            
            # Audio detection
            full_line_for_detection = line
            if bulk_audio and not re.search(r'audLang', line, re.I):
                full_line_for_detection = line + " " + bulk_audio
            
            # Tags
            tags = extract_tags(line)
            
            current_file = {
                "name": name,
                "size": size,
                "audio": detect_audio(full_line_for_detection, name),
                "hub": "",
                "gdf": "",
                "custom_buttons": [],
                "tags": tags,
                "is_new": True
            }
            
            # Add metadata if available
            if meta:
                if meta.get('imdb_id'):
                    current_file['imdb_id'] = meta['imdb_id']
                if meta.get('tmdb_id'):
                    current_file['tmdb_id'] = meta['tmdb_id']
                if meta.get('backdrop'):
                    current_file['backdrop'] = meta['backdrop']
                if meta.get('genres'):
                    current_file['genre'] = meta['genres'].split(" | ")
                if meta.get('type'):
                    current_file['type'] = meta['type']
                if meta.get('title'):
                    current_file['title'] = meta['title']
                if meta.get('year'):
                    current_file['year'] = meta['year']
                if meta.get('rating'):
                    current_file['rating'] = meta['rating']
            
            current_file = add_tag_timestamp(current_file)

    # Don't forget last file
    if current_file:
        files.append(current_file)

    return meta, files

# ━━━━━━━━━━━━━━━━━━━ DATABASE ━━━━━━━━━━━━━━━━━━━

def get_db():
    """Get database from GitHub"""
    try:
        g = Github(GITHUB_TOKEN)
        repo = g.get_repo(REPO_NAME)
        contents = repo.get_contents(DB_PATH)
        data = json.loads(contents.decoded_content.decode())
        
        # Clean expired tags
        for item in data:
            item = remove_expired_tags(item)
        
        return data, contents.sha, repo
    except Exception as e:
        log.error(f"GitHub Error: {e}")
        return None, None, None

def push_db(data, sha, repo, msg="Bot Update"):
    """Push database to GitHub"""
    try:
        # Mark first 5 as new
        for i, item in enumerate(data):
            item['is_new'] = True if i < 5 else False
            item = remove_expired_tags(item)
        
        repo.update_file(
            DB_PATH, 
            msg, 
            json.dumps(data, indent=2), 
            sha
        )
        return True
    except Exception as e:
        log.error(f"Push error: {e}")
        return False

# ━━━━━━━━━━━━━━━━━━━ CLEAN POST FORMATTER ━━━━━━━━━━━━━━━━━━━

def format_post(meta, files, batch_num=1, total_batches=1):
    """
    🔥 DUAL FORMAT SYSTEM
    - Format 1: WITH metadata (IMDB/TMDB provided)
    - Format 2: WITHOUT metadata (simple upload)
    - COMPLETE FILENAME display (zero truncation)
    """
    
    title = meta.get("title")
    year = meta.get("year")
    rating = meta.get("rating")
    genres = meta.get("genres")
    backdrop = meta.get("backdrop")
    
    # Check if we have metadata
    has_metadata = bool(title)
    
    # Hidden link for image (TOP placement) if available
    hidden_image = f'<a href="{backdrop}">&#8203;</a>\n' if backdrop else ""
    
    # Build message
    text = hidden_image  # Image link first (if exists)
    
    if has_metadata:
        # ━━━━━━━━━━ FORMAT 1: WITH METADATA ━━━━━━━━━━
        text += f"<b>{title}</b>"
        if year:
            text += f" ({year})"
        text += "\n"
        
        # Rating and genres
        if rating and rating != "N/A":
            text += f"⭐️ <b>{rating}/10</b>"
        if genres:
            text += f"  |  🎭 {genres}"
        text += "\n\n"
        
        text += "━━━━━━━━━━━━━━━━━━━━━━\n"
        
        # Files section
        for f in files:
            # 🔥 COMPLETE FILENAME - NO TRUNCATION!
            text += f"📂 <b>{f['name']}</b>\n"
            text += f"└ 💾 <code>{f['size']}</code> • 🎵 {f.get('audio', 'N/A')}"
            
            if f.get('tags'):
                tags_str = " ".join([f"#{t.title()}" for t in f['tags']])
                text += f" | 🏷️ {tags_str}"
            
            text += "\n\n"
        
        text += "━━━━━━━━━━━━━━━━━━━━━━\n"
        
    else:
        # ━━━━━━━━━━ FORMAT 2: NO METADATA (Simple) ━━━━━━━━━━
        text += "┏━━━━━━━━━━━━━━━━━┓\n"
        text += "⌬ <b>New Upload</b>\n\n"
        text += "┏━ 📂 <b>Files Available</b>  ━━━━┛\n"
        
        for f in files:
            # Check available links
            has_hub = bool(f.get('hub'))
            has_gdf = bool(f.get('gdf'))
            has_custom = bool(f.get('custom_buttons'))
            
            # 🔥 COMPLETE FILENAME - ZERO TRUNCATION!
            text += f"┠ <code>{f['name']}</code>\n"
            text += f"┠ 💾 <b>{f['size']}</b>\n"
            text += f"┠ 🎵 Audio: {f.get('audio', 'N/A')}\n"
            
            if f.get('tags'):
                tags_str = " ".join([f"#{t.title()}" for t in f['tags']])
                text += f"┠ 🏷️ {tags_str}\n"
            
            text += "┖ ━ ━ ⌬\n"
        
        # Link availability section
        text += "⌬ <b>Download Links Available</b>\n"
        
        # Check what's available across all files
        has_any_hub = any(f.get('hub') for f in files)
        has_any_gdf = any(f.get('gdf') for f in files)
        has_any_custom = any(f.get('custom_buttons') for f in files)
        
        if has_any_hub:
            text += "┠ ☁️ HubCloud\n"
        if has_any_gdf:
            text += "┠ ⚡ GDFliX\n"
        if has_any_custom:
            text += "┠ 🎯 Custom Servers\n"
        
        text += "┖━━━━━━━━━━━━━━━━ ━ ⌬\n\n"
        text += "🌐 <b>Get Links → Visit Website</b>\n"
    
    # Batch info (both formats)
    if total_batches > 1:
        text += f"\n📦 <i>Batch {batch_num}/{total_batches}</i>\n"
    
    # Footer (both formats)
    text += "\n© <b>MWS - Muxing WorkStation • Dev END!</b>"

    return text

def create_buttons(files):
    """
    🔥 CREATE BUTTONS - Dynamic based on file links
    - Custom buttons if available
    - Default: Join Channel + Website
    """
    # Check if any file has custom buttons
    has_custom = any(f.get('custom_buttons') for f in files)
    
    if has_custom:
        # Use custom buttons from first file that has them
        buttons = []
        for f in files:
            if f.get('custom_buttons'):
                for btn in f['custom_buttons']:
                    try:
                        url = base64.b64decode(btn['url']).decode()
                        buttons.append([InlineKeyboardButton(f"📥 {btn['text']}", url=url)])
                    except:
                        pass
                break  # Use first file's custom buttons
        
        # Add default buttons at bottom
        buttons.append([
            InlineKeyboardButton("📢 Join Channel", url=ALERTS_CHANNEL_LINK),
            InlineKeyboardButton("🌐 Website", url=WEBSITE_URL)
        ])
        
        return InlineKeyboardMarkup(buttons)
    else:
        # Default buttons - side by side
        return InlineKeyboardMarkup([
            [
                InlineKeyboardButton("📢 Join Channel", url=ALERTS_CHANNEL_LINK),
                InlineKeyboardButton("🌐 Website", url=WEBSITE_URL)
            ]
        ])

# ━━━━━━━━━━━━━━━━━━━ COMMANDS ━━━━━━━━━━━━━━━━━━━

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start command"""
    user = update.effective_user
    save_to_list(USERS_FILE, user.id)
    role = get_role(user.id)
    
    emoji = {"owner": "👑", "auth": "⚡", "user": "🎬"}[role]
    
    msg = (
        f"{emoji} <b>Hey {user.first_name}!</b> 🎉\n\n"
        f"🔰 <b>Role:</b> <code>{role.upper()}</code>\n"
        f"💫 Ready to rock the MWS database!\n\n"
    )
    
    if role in ["owner", "auth"]:
        msg += "Type /help for commands ✨"
    else:
        msg += "ℹ️ Contact admin for access"
    
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML)

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Help command"""
    role = get_role(update.effective_user.id)
    if role == "user":
        return await update.message.reply_text("🚫 Contact admin for access!")
    
    txt = (
        "🎯 <b>MWS Bot Commands</b>\n\n"
        "🔹 Reply <code>/p</code> → Post files\n"
        "🔹 <code>/search name</code> → Find files\n"
        "🔹 <code>/stats</code> → Database stats\n\n"
        "<b>📝 Format Examples:</b>\n\n"
        "<b>Single with inline audio:</b>\n"
        "<code>Movie [2GB] -audLang=hin,kor</code>\n"
        "<code>https://link1</code>\n\n"
        "<b>Bulk with audio tag:</b>\n"
        "<code>Movie1 [2GB] #Exclusive</code>\n"
        "<code>https://link1</code>\n"
        "<code>Movie2 [3GB]</code>\n"
        "<code>https://link2</code>\n"
        "<code>-audLang=hin,eng,tam</code>\n\n"
        "<b>With IMDB:</b>\n"
        "<code>tt1234567</code>\n"
        "<code>Movie [2GB]</code>\n"
        "<code>https://link</code>\n"
    )
    
    if role == "owner":
        txt += (
            "\n👑 <b>Owner Commands:</b>\n"
            "🔸 <code>/edit Name</code>\n"
            "🔸 <code>/delete Name</code>\n"
            "🔸 <code>/getfile json/txt</code>\n"
            "🔸 <code>/getlink Name</code>\n"
            "🔸 <code>/broadcast</code> (reply)\n"
            "🔸 <code>/auth add/rem ID</code>\n"
        )
    
    await update.message.reply_text(txt, parse_mode=ParseMode.HTML)

async def post_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Main post command with smart merge"""
    if get_role(update.effective_user.id) == "user":
        return await update.message.reply_text("🚫 Access denied!")

    if not update.message.reply_to_message:
        return await update.message.reply_text(
            "📝 Reply to your input message with <code>/p</code>",
            parse_mode=ParseMode.HTML
        )

    msg = await update.message.reply_text("⚙️ Processing... 🔄")

    try:
        # Parse input
        meta, files = parse_input(update.message.reply_to_message.text)
        
        if not files:
            return await msg.edit_text(
                "❌ Parse error!\n\n"
                "<b>Format:</b>\n"
                "<code>Movie [2GB] -audLang=hin,eng</code>\n"
                "<code>https://link</code>",
                parse_mode=ParseMode.HTML
            )

        # Save to database
        db, sha, repo = get_db()
        if not db:
            return await msg.edit_text("❌ GitHub Error!")
        
        added, updated = 0, 0
        
        # 🔥 SMART MERGE - Preserves existing links
        for new_file in reversed(files):
            found = False
            for old_file in db:
                if old_file['name'].strip().lower() == new_file['name'].strip().lower():
                    # Update existing entry
                    # 🔥 Only update if new value is non-empty
                    if new_file['hub']:
                        old_file['hub'] = new_file['hub']
                    if new_file['gdf']:
                        old_file['gdf'] = new_file['gdf']
                    
                    old_file['size'] = new_file['size']
                    
                    # 🔥 AUDIO FIX: Always update audio if specified
                    if new_file['audio']:
                        old_file['audio'] = new_file['audio']
                    
                    # Update metadata
                    if new_file.get('backdrop'):
                        old_file['backdrop'] = new_file['backdrop']
                    if new_file.get('imdb_id'):
                        old_file['imdb_id'] = new_file['imdb_id']
                    if new_file.get('genre'):
                        old_file['genre'] = new_file['genre']
                    if new_file.get('type'):
                        old_file['type'] = new_file['type']
                    
                    # Tags
                    if new_file.get('tags'):
                        old_file['tags'] = new_file['tags']
                        old_file = add_tag_timestamp(old_file)
                    
                    old_file['is_new'] = True
                    
                    # Move to top
                    db.remove(old_file)
                    db.insert(0, old_file)
                    
                    found = True
                    updated += 1
                    break
            
            if not found:
                db.insert(0, new_file)
                added += 1
        
        # Push to GitHub
        if push_db(db, sha, repo, f"Bot: +{added} ~{updated}"):
            await msg.edit_text(
                f"✅ <b>Database Updated!</b>\n\n"
                f"🆕 New: {added}\n"
                f"🔄 Updated: {updated}\n\n"
                f"🚀 Broadcasting to channels...",
                parse_mode=ParseMode.HTML
            )
        else:
            await msg.edit_text(
                f"⚠️ <b>Database push failed!</b>\n\n"
                f"Continuing with broadcast...",
                parse_mode=ParseMode.HTML
            )
        
        # Log
        await send_log(
            context, 
            f"✅ Post by {update.effective_user.first_name} ({update.effective_user.id})\n"
            f"Files: {len(files)} (+{added} ~{updated})\n"
            f"Title: {meta.get('title', 'Unknown')}"
        )

        # Broadcast in batches
        batch_size = 5
        batches = [files[i:i + batch_size] for i in range(0, len(files), batch_size)]
        total_batches = len(batches)

        backdrop_url = meta.get("backdrop")

        success_count = 0
        for batch_num, batch in enumerate(batches, 1):
            text = format_post(meta, batch, batch_num, total_batches)
            buttons = create_buttons(batch)  # 🔥 Dynamic buttons per batch

            # 🔥 Link preview options for image at top
            preview_options = LinkPreviewOptions(
                url=backdrop_url,
                is_disabled=False,
                prefer_large_media=True,
                show_above_text=True
            ) if backdrop_url else None

            for ch in TARGET_CHANNELS:
                try:
                    await context.bot.send_message(
                        chat_id=ch,
                        text=text,
                        parse_mode=ParseMode.HTML,
                        reply_markup=buttons,
                        link_preview_options=preview_options
                    )
                    success_count += 1
                except Exception as e:
                    log.error(f"Broadcast error to {ch}: {e}")

            # Delay between batches
            if batch_num < total_batches:
                await asyncio.sleep(2)

        await msg.edit_text(
            f"✅ <b>Broadcast Complete!</b>\n\n"
            f"📤 Batches: {total_batches}\n"
            f"📢 Channels: {success_count}/{len(TARGET_CHANNELS) * total_batches}\n"
            f"📂 Files: {len(files)}\n\n"
            f"🕐 {ist_now().strftime('%I:%M %p IST')}",
            parse_mode=ParseMode.HTML
        )

    except Exception as e:
        log.error(f"Post error: {e}", exc_info=True)
        await msg.edit_text(f"⚠️ <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Database stats"""
    if get_role(update.effective_user.id) == "user":
        return await update.message.reply_text("🚫 Access denied!")
    
    msg = await update.message.reply_text("📊 Calculating...")
    db, _, _ = get_db()
    
    if not db:
        return await msg.edit_text("❌ GitHub Error!")
    
    hub_count = sum(1 for i in db if i.get('hub'))
    gdf_count = sum(1 for i in db if i.get('gdf'))
    both_count = sum(1 for i in db if i.get('hub') and i.get('gdf'))
    new_count = sum(1 for i in db if i.get('is_new'))
    
    # Calculate total size
    total_size = 0
    for item in db:
        try:
            size_str = item['size'].upper()
            size_val = float(re.search(r'[\d.]+', size_str).group())
            if 'MB' in size_str:
                size_val /= 1024
            elif 'TB' in size_str:
                size_val *= 1024
            total_size += size_val
        except:
            pass
    
    size_display = f"{total_size / 1024:.2f} TB" if total_size > 1024 else f"{total_size:.2f} GB"
    
    total_users = len(load_list(USERS_FILE))
    auth_users = len(load_list(AUTH_FILE))
    
    await msg.edit_text(
        f"📊 <b>MWS Database Stats</b>\n\n"
        f"🕐 {ist_now().strftime('%I:%M %p IST')}\n"
        f"📅 {ist_now().strftime('%d %B %Y')}\n\n"
        f"📂 Total Files: <code>{len(db)}</code>\n"
        f"🆕 New Files: <code>{new_count}</code>\n"
        f"📦 Total Size: <code>{size_display}</code>\n\n"
        f"☁️ HubCloud: <code>{hub_count}</code>\n"
        f"⚡ GDFliX: <code>{gdf_count}</code>\n"
        f"🔗 Both Links: <code>{both_count}</code>\n\n"
        f"👥 Total Users: <code>{total_users}</code>\n"
        f"⚡ Auth Users: <code>{auth_users}</code>",
        parse_mode=ParseMode.HTML
    )

async def search_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Search files"""
    if get_role(update.effective_user.id) == "user":
        return await update.message.reply_text("🚫 Access denied!")
    
    query = " ".join(context.args).lower()
    if not query:
        return await update.message.reply_text(
            "Usage: <code>/search movie name</code>", 
            parse_mode=ParseMode.HTML
        )
    
    msg = await update.message.reply_text(f"🔍 Searching '<b>{query}</b>'...", parse_mode=ParseMode.HTML)
    db, _, _ = get_db()
    
    if not db:
        return await msg.edit_text("❌ GitHub Error!")
    
    results = [i for i in db if query in i['name'].lower()]
    
    if not results:
        return await msg.edit_text(
            f"❌ No results for '<b>{query}</b>'", 
            parse_mode=ParseMode.HTML
        )
    
    # Send as file if too many results
    if len(results) > 10:
        text = "\n".join([f"{i['name']} [{i['size']}]" for i in results])
        bio = io.BytesIO(text.encode())
        bio.name = "search_results.txt"
        await msg.delete()
        await update.message.reply_document(
            bio, 
            caption=f"🔍 <b>Found {len(results)} files</b>", 
            parse_mode=ParseMode.HTML
        )
    else:
        text = f"🔍 <b>Found {len(results)} result(s)</b>\n\n"
        for r in results:
            h = "✅" if r.get('hub') else "❌"
            g = "✅" if r.get('gdf') else "❌"
            name_display = r['name'][:50] + "..." if len(r['name']) > 50 else r['name']
            text += f"📂 <code>{name_display}</code>\n"
            text += f"💾 {r['size']} • 🎵 {r.get('audio', 'N/A')}\n"
            text += f"Links: H:{h} G:{g}\n\n"
        
        await msg.edit_text(text, parse_mode=ParseMode.HTML)

async def delete_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Delete file from database"""
    if update.effective_user.id != OWNER_ID:
        return await update.message.reply_text("🚫 Owner only!")
    
    query = " ".join(context.args)
    if not query:
        return await update.message.reply_text(
            "Usage: <code>/delete exact file name</code>", 
            parse_mode=ParseMode.HTML
        )
    
    db, sha, repo = get_db()
    if not db:
        return await update.message.reply_text("❌ GitHub Error!")
    
    # Find and remove
    new_db = [i for i in db if i['name'].strip().lower() != query.strip().lower()]
    
    if len(db) == len(new_db):
        return await update.message.reply_text(
            f"❌ Not found: <code>{query}</code>", 
            parse_mode=ParseMode.HTML
        )
    
    if push_db(new_db, sha, repo, f"Del: {query}"):
        await update.message.reply_text(
            f"✅ Deleted: <code>{query}</code>", 
            parse_mode=ParseMode.HTML
        )
        await send_log(context, f"🗑️ Deleted: {query}")
    else:
        await update.message.reply_text("❌ Push to database failed!")

async def getfile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Get database file"""
    if update.effective_user.id != OWNER_ID:
        return
    
    file_type = context.args[0].lower() if context.args else "help"
    
    if file_type not in ["json", "txt"]:
        return await update.message.reply_text(
            "📦 <b>Get Database File:</b>\n\n"
            "<code>/getfile json</code> → Raw JSON backup\n"
            "<code>/getfile txt</code> → Decoded links",
            parse_mode=ParseMode.HTML
        )
    
    msg = await update.message.reply_text("📦 Preparing file...")
    db, _, _ = get_db()
    
    if not db:
        return await msg.edit_text("❌ GitHub Error!")
    
    current_time = ist_now()
    
    if file_type == "json":
        bio = io.BytesIO(json.dumps(db, indent=2).encode())
        bio.name = f"mws_backup_{current_time.strftime('%Y%m%d')}.json"
        await msg.delete()
        await update.message.reply_document(
            bio, 
            caption=f"📦 <b>JSON Backup</b>\n\n📅 {current_time.strftime('%d %B %Y')}\n📂 {len(db)} files",
            parse_mode=ParseMode.HTML
        )
    else:
        output = ""
        for item in db:
            output += f"[+] {item['name']} [{item['size']}]\n"
            output += f"Audio: {item.get('audio', 'N/A')}\n"
            if item.get('hub'):
                try:
                    output += f"HubCloud: {base64.b64decode(item['hub']).decode()}\n"
                except:
                    output += "HubCloud: [Error decoding]\n"
            if item.get('gdf'):
                try:
                    output += f"GDFliX: {base64.b64decode(item['gdf']).decode()}\n"
                except:
                    output += "GDFliX: [Error decoding]\n"
            output += "\n"
        
        bio = io.BytesIO(output.encode())
        bio.name = f"mws_links_{current_time.strftime('%Y%m%d')}.txt"
        await msg.delete()
        await update.message.reply_document(
            bio, 
            caption=f"📦 <b>TXT Backup with Links</b>\n\n📂 {len(db)} files",
            parse_mode=ParseMode.HTML
        )

async def broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Broadcast message to all users"""
    if update.effective_user.id != OWNER_ID:
        return await update.message.reply_text("🚫 Owner only!")
    
    if not update.message.reply_to_message:
        return await update.message.reply_text(
            "Reply to a message with <code>/broadcast</code>", 
            parse_mode=ParseMode.HTML
        )
    
    reply = update.message.reply_to_message
    status = await update.message.reply_text("📢 Broadcasting...")
    
    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📢 Join Channel", url=ALERTS_CHANNEL_LINK),
            InlineKeyboardButton("🌐 Website", url=WEBSITE_URL)
        ]
    ])
    
    # Broadcast to channels
    for chat_id in TARGET_CHANNELS:
        try:
            await context.bot.copy_message(
                chat_id, 
                reply.chat_id, 
                reply.message_id, 
                reply_markup=buttons
            )
        except Exception as e:
            log.error(f"Broadcast to channel {chat_id}: {e}")
    
    # Broadcast to users
    users = load_list(USERS_FILE)
    success = 0
    for uid in users:
        try:
            await context.bot.copy_message(
                uid, 
                reply.chat_id, 
                reply.message_id, 
                reply_markup=buttons
            )
            success += 1
            await asyncio.sleep(0.05)
        except:
            pass
    
    await status.edit_text(
        f"✅ <b>Broadcast Complete!</b>\n\n"
        f"📢 Channels: {len(TARGET_CHANNELS)}\n"
        f"👥 Users: {success}/{len(users)}",
        parse_mode=ParseMode.HTML
    )
    await send_log(context, f"📢 Broadcast to {success} users")

async def auth_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manage authorized users"""
    if update.effective_user.id != OWNER_ID:
        return
    
    try:
        action, uid = context.args[0].lower(), int(context.args[1])
        
        if action == "add":
            save_to_list(AUTH_FILE, uid)
            await update.message.reply_text(
                f"✅ Added auth user: <code>{uid}</code> ⚡",
                parse_mode=ParseMode.HTML
            )
            await send_log(context, f"⚡ Auth added: {uid}")
        
        elif action in ["rem", "remove"]:
            users = load_list(AUTH_FILE)
            if uid in users:
                users.remove(uid)
                with open(AUTH_FILE, 'w') as f:
                    for u in users:
                        f.write(f"{u}\n")
                await update.message.reply_text(
                    f"🚫 Removed auth user: <code>{uid}</code>",
                    parse_mode=ParseMode.HTML
                )
                await send_log(context, f"❌ Auth removed: {uid}")
            else:
                await update.message.reply_text("❌ User not in auth list!")
        else:
            raise ValueError
    except:
        await update.message.reply_text(
            "Usage: <code>/auth add/rem USER_ID</code>", 
            parse_mode=ParseMode.HTML
        )

# ==================== EDIT CONVERSATION ====================

async def edit_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start edit conversation"""
    if update.effective_user.id != OWNER_ID:
        return
    
    query = " ".join(context.args)
    if not query:
        return await update.message.reply_text(
            "Usage: <code>/edit File Name</code>", 
            parse_mode=ParseMode.HTML
        )
    
    msg = await update.message.reply_text("🔍 Searching...")
    db, _, _ = get_db()
    
    if not db:
        return await msg.edit_text("❌ GitHub Error!")
    
    target = next((i for i in db if i['name'].lower() == query.lower()), None)
    
    if not target:
        return await msg.edit_text(
            f"❌ Not found: <code>{query}</code>", 
            parse_mode=ParseMode.HTML
        )
    
    context.user_data['edit_temp'] = target.copy()
    context.user_data['edit_original'] = target.copy()
    context.user_data['edit_original_name'] = target['name']
    
    await show_edit_menu(update, context, msg)
    return EDIT_MENU

async def show_edit_menu(update, context, message=None):
    """Show edit menu"""
    data = context.user_data['edit_temp']
    original = context.user_data['edit_original']
    
    changes = []
    if data['name'] != original['name']:
        changes.append(f"📝 Name changed")
    if data['size'] != original['size']:
        changes.append(f"💾 Size: {original['size']} → {data['size']}")
    if data.get('audio') != original.get('audio'):
        changes.append(f"🎵 Audio: {original.get('audio', 'N/A')} → {data.get('audio', 'N/A')}")
    if data.get('hub') != original.get('hub'):
        changes.append(f"☁️ Hub {'updated' if data.get('hub') else 'removed'}")
    if data.get('gdf') != original.get('gdf'):
        changes.append(f"⚡ GDF {'updated' if data.get('gdf') else 'removed'}")
    
    txt = f"✏️ <b>Editing File</b>\n\n"
    
    if changes:
        txt += "🔄 <b>Changes:</b>\n" + "\n".join(changes) + "\n\n"
    else:
        txt += "ℹ️ <i>No changes yet</i>\n\n"
    
    name_display = data['name'][:40] + "..." if len(data['name']) > 40 else data['name']
    txt += (
        f"📂 <b>Name:</b> <code>{name_display}</code>\n"
        f"💾 <b>Size:</b> {data['size']}\n"
        f"🎵 <b>Audio:</b> {data.get('audio', 'N/A')}\n"
        f"☁️ <b>Hub:</b> {'✅' if data.get('hub') else '❌'}\n"
        f"⚡ <b>GDF:</b> {'✅' if data.get('gdf') else '❌'}\n"
    )
    
    kb = [
        [InlineKeyboardButton("✏️ Name/Size", callback_data="edit_name")],
        [InlineKeyboardButton("🎵 Audio", callback_data="edit_audio")],
        [InlineKeyboardButton("☁️ Hub Link", callback_data="edit_hub"),
         InlineKeyboardButton("⚡ GDF Link", callback_data="edit_gdf")],
    ]
    
    if changes:
        kb.append([InlineKeyboardButton("✅ SAVE CHANGES", callback_data="edit_save")])
    
    kb.append([InlineKeyboardButton("❌ Cancel", callback_data="edit_cancel")])
    
    try:
        if message:
            await message.edit_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
        else:
            await update.callback_query.edit_message_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
    except:
        pass

async def edit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle edit callbacks"""
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "edit_cancel":
        await query.edit_message_text("❌ Edit cancelled!")
        return ConversationHandler.END
    
    if data == "edit_save":
        await query.edit_message_text("💾 Saving changes...")
        temp = context.user_data['edit_temp']
        orig_name = context.user_data['edit_original_name']
        
        db, sha, repo = get_db()
        if not db:
            await query.edit_message_text("❌ GitHub Error!")
            return ConversationHandler.END
        
        for i, item in enumerate(db):
            if item['name'].lower() == orig_name.lower():
                db[i] = temp
                break
        
        if push_db(db, sha, repo, f"Edit: {temp['name'][:30]}"):
            name_display = temp['name'][:40] + "..." if len(temp['name']) > 40 else temp['name']
            await query.edit_message_text(
                f"✅ <b>Saved Successfully!</b>\n\n<code>{name_display}</code>", 
                parse_mode=ParseMode.HTML
            )
            await send_log(context, f"✏️ Edited: {orig_name}")
        else:
            await query.edit_message_text("❌ Push failed!")
        
        return ConversationHandler.END
    
    context.user_data['edit_mode'] = data
    
    prompts = {
        "edit_name": "📝 Send new format:\n<code>File Name [Size GB]</code>",
        "edit_audio": "🎵 Send audio languages:\n<code>Hindi - English - Tamil</code>",
        "edit_hub": "☁️ Send HubCloud URL:\n<code>https://hubcloud.com/...</code>",
        "edit_gdf": "⚡ Send GDFliX URL:\n<code>https://gdflix.com/...</code>"
    }
    
    await query.edit_message_text(prompts[data], parse_mode=ParseMode.HTML)
    return EDIT_INPUT

async def edit_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle edit input"""
    text = update.message.text
    mode = context.user_data.get('edit_mode')
    temp = context.user_data['edit_temp']
    
    msg = None
    
    if mode == "edit_name":
        match = re.search(r'(.*)\s*\[(\d+\.?\d*\s*(?:GB|MB|TB))\]$', text.strip(), re.IGNORECASE)
        if match:
            temp['name'] = match.group(1).strip()
            temp['size'] = match.group(2).strip().upper()
            msg = await update.message.reply_text("✅ Name & size updated! 👇")
        else:
            await update.message.reply_text("❌ Invalid format! Use: <code>Name [Size GB]</code>", parse_mode=ParseMode.HTML)
            return EDIT_INPUT
    
    elif mode == "edit_audio":
        temp['audio'] = text.strip()
        msg = await update.message.reply_text("✅ Audio updated! 👇")
    
    elif mode in ["edit_hub", "edit_gdf"]:
        key = "hub" if mode == "edit_hub" else "gdf"
        match = re.search(r'(https?://[^\s]+)', text)
        if match:
            temp[key] = base64.b64encode(match.group(1).encode()).decode()
            msg = await update.message.reply_text("✅ Link updated! 👇")
        else:
            await update.message.reply_text("❌ Invalid URL!", parse_mode=ParseMode.HTML)
            return EDIT_INPUT
    
    if msg:
        await show_edit_menu(update, context, msg)
    
    return EDIT_MENU

# ==================== GETLINK CONVERSATION ====================

async def getlink_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Start getlink conversation"""
    if get_role(update.effective_user.id) == "user":
        return
    
    query = " ".join(context.args).lower()
    if not query:
        return await update.message.reply_text(
            "Usage: <code>/getlink search term</code>", 
            parse_mode=ParseMode.HTML
        )
    
    msg = await update.message.reply_text(f"🔍 Searching '<b>{query}</b>'...", parse_mode=ParseMode.HTML)
    db, _, _ = get_db()
    
    if not db:
        return await msg.edit_text("❌ GitHub Error!")
    
    results = [i for i in db if query in i['name'].lower()]
    
    if not results:
        return await msg.edit_text(f"❌ Not found: '<b>{query}</b>'", parse_mode=ParseMode.HTML)
    
    context.user_data['gl_results'] = results[:10]
    context.user_data['gl_selected'] = []
    
    await show_getlink_menu(update, context, msg)
    return GETLINK_SELECT

async def show_getlink_menu(update, context, message=None):
    """Show getlink selection menu"""
    results = context.user_data['gl_results']
    selected = context.user_data['gl_selected']
    
    txt = f"🔗 <b>Found {len(results)} file(s)</b>\n\n👇 Select files to get links:\n"
    
    kb = []
    for i, item in enumerate(results):
        mark = "✅" if i in selected else "⬜"
        h = "☁️" if item.get('hub') else ""
        g = "⚡" if item.get('gdf') else ""
        links = f"{h}{g}" if h or g else "❌"
        btn_text = f"{mark} {item['name'][:25]}... {links}"
        kb.append([InlineKeyboardButton(btn_text, callback_data=f"gl_sel_{i}")])
    
    kb.append([InlineKeyboardButton("🚀 GET LINKS", callback_data="gl_done")])
    kb.append([InlineKeyboardButton("❌ Cancel", callback_data="gl_cancel")])
    
    if message:
        await message.edit_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
    else:
        await update.callback_query.edit_message_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

async def getlink_select_cb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle getlink selection"""
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "gl_cancel":
        await query.edit_message_text("❌ Cancelled!")
        return ConversationHandler.END
    
    if data == "gl_done":
        selected = context.user_data.get('gl_selected', [])
        if not selected:
            await query.answer("⚠️ Select at least 1 file!", show_alert=True)
            return GETLINK_SELECT
        
        kb = [
            [InlineKeyboardButton("☁️ HubCloud", callback_data="gl_src_hub"),
             InlineKeyboardButton("⚡ GDFliX", callback_data="gl_src_gdf")],
            [InlineKeyboardButton("🌟 BOTH", callback_data="gl_src_both")]
        ]
        await query.edit_message_text(
            f"📤 <b>Selected {len(selected)} file(s)</b>\n\nChoose source:",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(kb)
        )
        return GETLINK_SOURCE
    
    if 'gl_results' not in context.user_data:
        await query.edit_message_text("❌ Session expired!")
        return ConversationHandler.END
    
    idx = int(data.split("_")[-1])
    selected = context.user_data['gl_selected']
    
    if idx in selected:
        selected.remove(idx)
        await query.answer("❌ Deselected")
    else:
        selected.append(idx)
        await query.answer("✅ Selected")
    
    await show_getlink_menu(update, context)
    return GETLINK_SELECT

async def getlink_final(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Generate and send links"""
    query = update.callback_query
    await query.answer("🔗 Generating links...")
    
    source = query.data.split("_")[-1]
    results = context.user_data['gl_results']
    selected = context.user_data['gl_selected']
    
    source_name = {"hub": "HubCloud", "gdf": "GDFliX", "both": "Both Servers"}
    
    output = f"🔗 <b>Download Links ({source_name[source]})</b>\n\n"
    
    for idx in selected:
        item = results[idx]
        name_display = item['name'][:50] + "..." if len(item['name']) > 50 else item['name']
        output += f"📂 <code>{name_display}</code>\n"
        output += f"💾 {item['size']} • 🎵 {item.get('audio', 'N/A')}\n\n"
        
        if source in ["hub", "both"] and item.get('hub'):
            try:
                link = base64.b64decode(item['hub']).decode()
                output += f"☁️ <b>HubCloud:</b>\n{link}\n\n"
            except:
                output += f"☁️ <b>HubCloud:</b> ❌ Error\n\n"
        
        if source in ["gdf", "both"] and item.get('gdf'):
            try:
                link = base64.b64decode(item['gdf']).decode()
                output += f"⚡ <b>GDFliX:</b>\n{link}\n\n"
            except:
                output += f"⚡ <b>GDFliX:</b> ❌ Error\n\n"
        
        output += "━━━━━━━━━━━━━━━━━━\n\n"
    
    output += "✅ <b>Enjoy downloading!</b> 🎬"
    
    # Send as file if too long
    if len(output) > 4000:
        bio = io.BytesIO(output.encode())
        bio.name = f"links_{source}.txt"
        await query.message.reply_document(
            bio, 
            caption=f"🔗 {len(selected)} file(s) | {source_name[source]}"
        )
    else:
        await query.message.reply_text(output, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    
    await query.message.delete()
    await send_log(context, f"🔗 GetLink: {len(selected)} files ({source_name[source]})")
    return ConversationHandler.END

# ==================== AUTO JOBS ====================

async def auto_stats_job(context: ContextTypes.DEFAULT_TYPE):
    """Auto stats every 6 hours"""
    db, _, _ = get_db()
    if not db:
        return
    
    hub = sum(1 for i in db if i.get('hub'))
    gdf = sum(1 for i in db if i.get('gdf'))
    
    # Calculate size
    total_size = 0
    for item in db:
        try:
            size_str = item['size'].upper()
            size_val = float(re.search(r'[\d.]+', size_str).group())
            if 'MB' in size_str:
                size_val /= 1024
            elif 'TB' in size_str:
                size_val *= 1024
            total_size += size_val
        except:
            pass
    
    size_display = f"{total_size / 1024:.2f} TB" if total_size > 1024 else f"{total_size:.2f} GB"
    current_time = ist_now()
    
    txt = (
        f"📊 <b>MWS Database Status Update</b>\n\n"
        f"🕐 <b>Time:</b> {current_time.strftime('%I:%M %p IST')}\n"
        f"📅 <b>Date:</b> {current_time.strftime('%d %B %Y')}\n\n"
        f"📂 <b>Total Files:</b> {len(db)}\n"
        f"📦 <b>Total Size:</b> {size_display}\n"
        f"☁️ <b>HubCloud:</b> {hub} | ⚡ <b>GDFliX:</b> {gdf}\n\n"
        f"✅ <i>Database is online & syncing...</i>"
    )
    
    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📢 Join Channel", url=ALERTS_CHANNEL_LINK),
            InlineKeyboardButton("🌐 Website", url=WEBSITE_URL)
        ]
    ])
    
    for chat_id in TARGET_CHANNELS:
        try:
            await context.bot.send_message(chat_id, txt, parse_mode=ParseMode.HTML, reply_markup=buttons)
        except Exception as e:
            log.error(f"Auto-stats error: {e}")
    
    await send_log(context, f"⏰ Auto-Stats sent at {current_time.strftime('%I:%M %p IST')}")

async def weekly_backup_job(context: ContextTypes.DEFAULT_TYPE):
    """Weekly backup every Sunday"""
    db, _, _ = get_db()
    if not db:
        return
    
    try:
        current_time = ist_now()
        json_data = json.dumps(db, indent=2)
        bio = io.BytesIO(json_data.encode())
        bio.name = f"mws_weekly_backup_{current_time.strftime('%Y%m%d')}.json"
        
        await context.bot.send_document(
            OWNER_ID,
            bio,
            caption=(
                f"💾 <b>Weekly Backup</b>\n\n"
                f"📅 {current_time.strftime('%d %B %Y')}\n"
                f"📂 {len(db)} files"
            ),
            parse_mode=ParseMode.HTML
        )
        await send_log(context, f"💾 Weekly backup sent to owner")
    except Exception as e:
        log.error(f"Backup error: {e}")

# ━━━━━━━━━━━━━━━━━━━ MAIN ━━━━━━━━━━━━━━━━━━━

def main():
    """Start the bot"""
    # Create necessary files
    for f in [AUTH_FILE, USERS_FILE]:
        if not os.path.exists(f):
            open(f, 'w').close()

    # Build application
    app = Application.builder().token(BOT_TOKEN).build()

    # Conversation handlers
    edit_handler = ConversationHandler(
        entry_points=[CommandHandler("edit", edit_start)],
        states={
            EDIT_MENU: [CallbackQueryHandler(edit_callback)],
            EDIT_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_input)]
        },
        fallbacks=[]
    )
    
    getlink_handler = ConversationHandler(
        entry_points=[CommandHandler("getlink", getlink_start)],
        states={
            GETLINK_SELECT: [CallbackQueryHandler(getlink_select_cb)],
            GETLINK_SOURCE: [CallbackQueryHandler(getlink_final)]
        },
        fallbacks=[]
    )

    # Add handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("p", post_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))
    app.add_handler(CommandHandler("search", search_cmd))
    app.add_handler(CommandHandler("delete", delete_cmd))
    app.add_handler(CommandHandler("getfile", getfile_cmd))
    app.add_handler(CommandHandler("broadcast", broadcast_cmd))
    app.add_handler(CommandHandler("auth", auth_cmd))
    
    app.add_handler(edit_handler)
    app.add_handler(getlink_handler)

    # Schedule jobs
    if app.job_queue:
        # Auto-stats every 6 hours
        app.job_queue.run_repeating(auto_stats_job, interval=21600, first=10)
        
        # Weekly backup every Sunday at 12 AM IST (18:30 UTC)
        ist_midnight = datetime.time(hour=18, minute=30)
        app.job_queue.run_daily(weekly_backup_job, time=ist_midnight, days=(6,))
        
        print("⏰ Scheduled Jobs:")
        print("   • Auto-stats: Every 6 hours")
        print("   • Weekly backup: Sunday 12:00 AM IST")

    # Startup message
    print("\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print("🚀 MWS COMMANDER BOT LIVE!")
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print("✅ Clean professional format")
    print("✅ Image preview at top")
    print("✅ Side-by-side buttons")
    print("✅ Smart audio detection")
    print("✅ Smart merge (preserves links)")
    print("✅ Tag system (24h expiry)")
    print("✅ Edit & GetLink features")
    print("✅ Auto-stats & weekly backup")
    print("✅ IST timezone")
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print(f"Owner ID: {OWNER_ID}")
    print(f"Target Channels: {len(TARGET_CHANNELS)}")
    print(f"Website: {WEBSITE_URL}")
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n")
    
    # Start polling
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
