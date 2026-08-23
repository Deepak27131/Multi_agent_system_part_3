import os
import re
import uuid
import hashlib
import asyncio
import traceback
from datetime import datetime

import psycopg
import streamlit as st
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from graph import app
from config import DATABASE_URL

st.set_page_config(
    page_title="PlanMyTrip AI — Multi-Agent Travel Intelligence",
    page_icon="🪐",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ══════════════════════════════════════════════════════════════════════════
#  AUTH — Postgres-backed accounts (hashed passwords), with a demo fallback
# ══════════════════════════════════════════════════════════════════════════
DEMO_USERS = {"demo": "demo1234"}

# Usernames allowed to see the Admin Panel (edit this list, or set via env var)
ADMIN_USERS = {u.strip() for u in os.getenv("ADMIN_USERNAMES", "demo").split(",") if u.strip()}


def get_all_users():
    """Returns list of (username, first_login, last_login, login_count) for the admin panel."""
    if not DATABASE_URL:
        return []
    try:
        with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT username, first_login, last_login, COALESCE(login_count, 0)
                    FROM users
                    WHERE username IS NOT NULL
                    ORDER BY last_login DESC NULLS LAST;
                """)
                return cur.fetchall()
    except Exception as e:
        st.error(f"Couldn't load users: {e}")
        return []


def md(text) -> str:
    """Lightweight markdown → HTML so agent output (bold, bullets, line breaks)
    renders correctly inside our custom-styled cards instead of showing raw
    '**text**' / '-' characters."""
    if not text:
        return ""
    text = str(text)
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", text)
    text = re.sub(r"(?m)^-\s+", "• ", text)
    text = re.sub(r"(?m)^#{1,4}\s*(.+)$", r"<b>\1</b>", text)
    return text.replace("\n", "<br>")


def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def ensure_users_table():
    if not DATABASE_URL:
        return
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS users (id SERIAL PRIMARY KEY);")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS username TEXT;")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS first_login TIMESTAMP DEFAULT now();")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login TIMESTAMP DEFAULT now();")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS login_count INTEGER DEFAULT 0;")
            for col in ("provider", "provider_id", "name", "email"):
                try:
                    cur.execute(f"ALTER TABLE users ALTER COLUMN {col} DROP NOT NULL;")
                except Exception:
                    pass
            cur.execute("""
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint WHERE conname = 'users_username_key'
                    ) THEN
                        ALTER TABLE users ADD CONSTRAINT users_username_key UNIQUE (username);
                    END IF;
                END $$;
            """)


def create_user(username: str, password: str):
    if not DATABASE_URL:
        return False, "Database not configured — set DATABASE_URL to enable real accounts."
    username = username.strip()
    if not username or not password:
        return False, "Username and password can't be empty."
    if len(password) < 6:
        return False, "Password should be at least 6 characters."
    if username in DEMO_USERS:
        return False, "That username is reserved."
    try:
        with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM users WHERE username = %s", (username,))
                if cur.fetchone():
                    return False, "That username is already taken."
                cur.execute(
                    "INSERT INTO users (username, password_hash) VALUES (%s, %s)",
                    (username, hash_password(password)),
                )
        return True, "Account created! Switch to Log in to continue."
    except Exception as e:
        return False, f"Couldn't create account: {e}"


def verify_user(username: str, password: str) -> bool:
    if username in DEMO_USERS and DEMO_USERS[username] == password:
        return True
    if not DATABASE_URL:
        return False
    try:
        with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT password_hash FROM users WHERE username = %s", (username,))
                row = cur.fetchone()
                if row and row[0] == hash_password(password):
                    cur.execute(
                        "UPDATE users SET last_login = now(), "
                        "login_count = COALESCE(login_count, 0) + 1 WHERE username = %s",
                        (username,),
                    )
                    return True
    except Exception:
        pass
    return False


# ══════════════════════════════════════════════════════════════════════════
#  STYLE
# ══════════════════════════════════════════════════════════════════════════
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=Inter:wght@300;400;500;600;700&display=swap');

@keyframes auroraShift { 0%{background-position:0% 50%;} 50%{background-position:100% 50%;} 100%{background-position:0% 50%;} }
@keyframes floatUp { 0%{opacity:0;transform:translateY(14px);} 100%{opacity:1;transform:translateY(0);} }
@keyframes pulseGlow { 0%,100%{box-shadow:0 0 22px rgba(139,92,246,0.45),0 0 4px rgba(236,72,153,0.3);} 50%{box-shadow:0 0 42px rgba(139,92,246,0.75),0 0 12px rgba(236,72,153,0.5);} }
@keyframes shimmer { 0%{background-position:-200% 0;} 100%{background-position:200% 0;} }

html, body, .stApp {
    font-family: 'Inter', sans-serif;
    background: linear-gradient(120deg, #0b0620, #150a35, #1a0d3d, #0d0821, #24123f);
    background-size: 300% 300%; animation: auroraShift 22s ease infinite;
}
h1, h2, h3, .brand-title, .login-title { font-family: 'Space Grotesk', sans-serif; }
#MainMenu, footer, header { visibility: hidden; }

/* ══ LOGIN ══ */
.login-wrapper {
    max-width: 440px; margin: 4vh auto 0;
    background: linear-gradient(160deg, rgba(30,15,60,0.85) 0%, rgba(15,8,35,0.9) 100%);
    border: 1px solid rgba(168,85,247,0.4); border-radius: 24px; padding: 2.4rem 2.2rem 1.8rem;
    box-shadow: 0 25px 70px rgba(0,0,0,0.6), 0 0 40px rgba(139,92,246,0.15);
    text-align: center; backdrop-filter: blur(10px); animation: floatUp 0.6s ease;
}
.login-icon {
    width: 66px; height: 66px; border-radius: 50%;
    background: linear-gradient(135deg, #a855f7, #ec4899, #f97316);
    display: flex; align-items: center; justify-content: center; font-size: 1.8rem;
    margin: 0 auto 1rem; animation: pulseGlow 2.8s ease-in-out infinite;
}
.login-title {
    background: linear-gradient(90deg, #c084fc, #f0abfc, #fb923c);
    -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
    font-size: 1.75rem; font-weight: 700; margin-bottom: 0.3rem;
}
.login-sub { color: #b3a8d9; font-size: 0.88rem; margin-bottom: 0.4rem; }
.login-hint { margin-top: 1rem; background: rgba(168,85,247,0.08); border: 1px solid rgba(168,85,247,0.25); border-radius: 10px; padding: 0.65rem 0.9rem; color: #c9b7ef; font-size: 0.76rem; text-align: left; }
.login-wrapper + div [data-baseweb="tab-list"] { background: rgba(20,10,45,0.6); border-radius: 12px; padding: 0.3rem; gap: 0.3rem; border: 1px solid rgba(168,85,247,0.25); }
.login-wrapper + div [data-baseweb="tab"] { color: #b3a8d9 !important; font-weight: 600; border-radius: 8px !important; }
.login-wrapper + div [aria-selected="true"] { background: rgba(168,85,247,0.25) !important; color: #f0e6ff !important; }
.login-wrapper + div [data-baseweb="tab-highlight"] { background: transparent !important; }

/* ══ Brand header ══ */
.brand-bar {
    display: flex; align-items: center; justify-content: space-between; padding: 1rem 1.6rem; margin-bottom: 1rem;
    background: linear-gradient(120deg, rgba(139,92,246,0.14), rgba(236,72,153,0.1), rgba(249,115,22,0.08));
    background-size: 200% 200%; animation: auroraShift 14s ease infinite;
    border: 1px solid rgba(168,85,247,0.3); border-radius: 20px;
}
.brand-title {
    font-size: 1.7rem; font-weight: 700;
    background: linear-gradient(90deg, #c084fc, #f0abfc, #fb923c, #38bdf8); background-size: 300% auto;
    -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
    animation: shimmer 6s linear infinite;
}
.brand-sub { color: #9d8fc2; font-size: 0.85rem; margin-top: 0.15rem; }

/* ══ Avatar ══ */
.avatar-circle {
    width: 40px; height: 40px; border-radius: 50%;
    background: linear-gradient(135deg, #a855f7, #ec4899, #f97316);
    display: flex; align-items: center; justify-content: center;
    font-weight: 700; font-size: 1.05rem; color: #fff;
    box-shadow: 0 0 16px rgba(168,85,247,0.4); flex-shrink: 0;
}
.sidebar-user-row { display: flex; align-items: center; gap: 0.7rem; background: rgba(168,85,247,0.1); border: 1px solid rgba(168,85,247,0.35); border-radius: 12px; padding: 0.6rem 0.8rem; margin-bottom: 0.8rem; }
.sidebar-user-name { color: #f0e6ff; font-weight: 600; font-size: 0.92rem; }
.sidebar-user-tag { color: #b3a8d9; font-size: 0.74rem; }

/* ══ Pipeline tracker ══ */
.pipeline-row { display: flex; gap: 0.6rem; flex-wrap: wrap; margin: 0.6rem 0 1.2rem; }
.pipe-step { display: flex; align-items: center; gap: 0.4rem; padding: 0.4rem 0.9rem; border-radius: 20px; font-size: 0.8rem; font-weight: 600; border: 1px solid rgba(168,85,247,0.25); color: #8579a8; background: rgba(255,255,255,0.02); }
.pipe-step.done { color: #6ee7b7; border-color: rgba(110,231,183,0.4); background: rgba(110,231,183,0.08); }
.pipe-step.active { color: #fbcfe8; border-color: rgba(236,72,153,0.6); background: rgba(236,72,153,0.14); animation: pulseGlow 1.8s ease-in-out infinite; }

/* ══ Cards ══ */
.glow-card { background: linear-gradient(160deg, rgba(30,18,58,0.75) 0%, rgba(14,8,30,0.85) 100%); border: 1px solid rgba(168,85,247,0.28); border-radius: 18px; padding: 1.4rem 1.5rem; margin-bottom: 1.1rem; backdrop-filter: blur(6px); animation: floatUp 0.5s ease; }
.card-head { display: flex; align-items: center; gap: 0.6rem; margin-bottom: 0.7rem; }
.card-icon { font-size: 1.3rem; }
.card-title { font-size: 1.02rem; font-weight: 700; color: #f0e6ff; }
.card-body { color: #d7cdf0; font-size: 0.93rem; line-height: 1.7; }
.flight-card { border-left: 4px solid #38bdf8; }
.hotel-card { border-left: 4px solid #f472b6; }
.weather-card { border-left: 4px solid #34d399; }
.budget-card { border-left: 4px solid #fbbf24; }

.chip-row { display: flex; flex-wrap: wrap; gap: 0.5rem; margin: 0.6rem 0 0.2rem; }
.chip { background: rgba(168,85,247,0.14); border: 1px solid rgba(168,85,247,0.35); color: #e4d4ff; font-size: 0.78rem; padding: 0.3rem 0.8rem; border-radius: 16px; }

.final-plan { background: linear-gradient(155deg, rgba(139,92,246,0.16), rgba(236,72,153,0.1), rgba(14,8,30,0.9)); border: 1px solid rgba(236,72,153,0.4); border-radius: 20px; padding: 2rem; line-height: 1.85; color: #f3ecff; font-size: 0.98rem; box-shadow: 0 0 50px rgba(139,92,246,0.15); }
.approval-box { background: rgba(251,191,36,0.08); border: 1px solid rgba(251,191,36,0.4); border-radius: 16px; padding: 1.3rem 1.5rem; margin: 1rem 0; }

/* ══ Chat bubbles ══ */
.user-bubble { background: linear-gradient(135deg, rgba(168,85,247,0.22), rgba(236,72,153,0.14)); border: 1px solid rgba(168,85,247,0.4); border-radius: 16px 16px 4px 16px; padding: 0.75rem 1.1rem; color: #f3ecff; font-size: 0.94rem; display: inline-block; }
.chat-time { color: #6f6390; font-size: 0.7rem; margin: 0.25rem 0.2rem; }

/* ══ Destination strip ══ */
.dest-card { border-radius: 16px; overflow: hidden; position: relative; height: 120px; box-shadow: 0 10px 24px rgba(0,0,0,0.4); border: 1px solid rgba(168,85,247,0.25); }
.dest-card img { width: 100%; height: 100%; object-fit: cover; filter: brightness(0.55) saturate(1.15); }
.dest-label { position: absolute; bottom: 8px; left: 0; right: 0; text-align: center; color: #f3ecff; font-weight: 700; font-size: 0.85rem; text-shadow: 0 2px 8px rgba(0,0,0,0.7); }

/* ══ Buttons ══ */
div.stButton > button[kind="primary"] {
    background: linear-gradient(135deg, #a855f7 0%, #ec4899 55%, #f97316 100%) !important;
    color: #fff !important; border: none !important; border-radius: 14px !important;
    padding: 0.85rem 2.2rem !important; font-size: 1.02rem !important; font-weight: 700 !important;
    width: 100% !important; box-shadow: 0 0 28px rgba(168,85,247,0.35), 0 6px 18px rgba(0,0,0,0.4) !important;
    transition: all 0.3s ease !important;
}
div.stButton > button[kind="primary"]:hover { box-shadow: 0 0 46px rgba(168,85,247,0.6) !important; transform: translateY(-2px) !important; }

/* Secondary buttons (logout, quick chips, new thread) — was invisible before, now clearly visible */
div.stButton > button[kind="secondary"] {
    background: rgba(168,85,247,0.12) !important; border: 1px solid rgba(168,85,247,0.45) !important;
    color: #f0e6ff !important; font-weight: 600 !important; border-radius: 12px !important;
    box-shadow: none !important;
}
div.stButton > button[kind="secondary"]:hover { background: rgba(168,85,247,0.28) !important; border-color: #c084fc !important; color: #ffffff !important; }

div[data-testid="stHorizontalBlock"] div[data-testid="stButton"] > button {
    font-size: 0.8rem !important; padding: 0.4rem 1rem !important; width: auto !important;
}

/* ══ Sidebar ══ */
section[data-testid="stSidebar"] { background: #0a0518 !important; border-right: 1px solid rgba(168,85,247,0.15) !important; }
.sidebar-title { color: #f0e6ff; font-size: 1rem; font-weight: 700; margin: 1.1rem 0 0.6rem; font-family: 'Space Grotesk', sans-serif; }
.sidebar-chip { background: rgba(255,255,255,0.03); border: 1px solid rgba(168,85,247,0.2); border-radius: 8px; padding: 0.5rem 0.8rem; margin-bottom: 0.4rem; font-size: 0.83rem; color: #b3a8d9; }
section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] span, section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] .stMarkdown { color: #b3a8d9 !important; }
section[data-testid="stSidebar"] hr { border-color: rgba(168,85,247,0.15) !important; }

/* ══ Inputs ══ */
.stTextArea textarea, .stChatInput textarea { background: rgba(20,10,45,0.75) !important; border: 1px solid rgba(168,85,247,0.35) !important; border-radius: 14px !important; color: #f0e6ff !important; font-size: 0.96rem !important; }
.stTextArea textarea:focus, .stChatInput textarea:focus { border-color: #c084fc !important; box-shadow: 0 0 0 2px rgba(168,85,247,0.25) !important; }
.stTextArea textarea::placeholder, .stChatInput textarea::placeholder { color: #6b5f8a !important; }
[data-testid="stChatInput"] { background: rgba(10,5,24,0.9) !important; border-top: 1px solid rgba(168,85,247,0.25) !important; }
input[type="text"], input[type="password"], .stTextInput input { background: rgba(20,10,45,0.6) !important; border: 1px solid rgba(168,85,247,0.3) !important; border-radius: 10px !important; color: #f0e6ff !important; }
input[type="text"]:focus, input[type="password"]:focus { border-color: #c084fc !important; box-shadow: 0 0 0 2px rgba(168,85,247,0.25) !important; }
input::placeholder { color: #5a4f7a !important; }
.stTextInput label, .stTextArea label, .stRadio label { color: #c084fc !important; font-size: 0.8rem !important; font-weight: 600 !important; letter-spacing: 0.05em !important; }

.stMarkdown p, .stMarkdown li, .stMarkdown td, .stMarkdown th { color: #d7cdf0 !important; }
.stMarkdown h1, .stMarkdown h2, .stMarkdown h3 { color: #f0e6ff !important; font-family: 'Space Grotesk', sans-serif; }
.stAlert { background: rgba(20,10,45,0.7) !important; border-radius: 12px !important; }
.stAlert p, .stAlert div { color: #f0e6ff !important; }
div[data-testid="stDownloadButton"] > button { background: rgba(56,189,248,0.15) !important; color: #bae6fd !important; border: 1px solid rgba(56,189,248,0.4) !important; border-radius: 10px !important; }
.stRadio > div { gap: 0.6rem; }

/* Chat message avatars (native st.chat_message) */
[data-testid="stChatMessageAvatarUser"] { background: linear-gradient(135deg, #a855f7, #ec4899) !important; }
[data-testid="stChatMessageAvatarAssistant"] { background: linear-gradient(135deg, #38bdf8, #a855f7) !important; }
</style>
""", unsafe_allow_html=True)

ensure_users_table()

# ══════════════════════════════════════════════════════════════════════════
#  SESSION STATE
# ══════════════════════════════════════════════════════════════════════════
defaults = {
    "authenticated": False,
    "username": "",
    "thread_id": None,
    "latest_result": None,
    "waiting_for_approval": False,
    "trip_history": [],       # completed turns: [{query, timestamp, result}]
    "pending_query": None,    # query submitted, not yet run
}
for key, val in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = val

# ══════════════════════════════════════════════════════════════════════════
#  LOGIN GATE
# ══════════════════════════════════════════════════════════════════════════
if not st.session_state.authenticated:
    st.markdown("<div style='height:3vh'></div>", unsafe_allow_html=True)
    st.markdown("""
    <div class="login-wrapper">
        <div class="login-icon">🪐</div>
        <div class="login-title">PlanMyTrip AI</div>
        <div class="login-sub">Real-world multi-agent travel intelligence</div>
    </div>
    """, unsafe_allow_html=True)

    _, mid, _ = st.columns([1, 1.3, 1])
    with mid:
        login_tab, signup_tab = st.tabs(["🔐 Log in", "✨ Sign up"])

        with login_tab:
            with st.form("login_form"):
                username = st.text_input("Username", placeholder="e.g. demo")
                password = st.text_input("Password", type="password", placeholder="••••••••")
                submitted = st.form_submit_button("🔐  Log in", use_container_width=True, type="primary")
            if submitted:
                if verify_user(username, password):
                    st.session_state.authenticated = True
                    st.session_state.username = username
                    st.session_state.thread_id = f"{username}_{uuid.uuid4().hex[:8]}"
                    st.rerun()
                else:
                    st.error("Invalid username or password.")
            st.markdown(
                "<div class='login-hint'>Try the demo account — <code>demo / demo1234</code> — "
                "or sign up for your own in the next tab.</div>",
                unsafe_allow_html=True,
            )

        with signup_tab:
            with st.form("signup_form", clear_on_submit=True):
                new_username = st.text_input("Choose a username", placeholder="e.g. rahul_travels")
                new_password = st.text_input("Choose a password", type="password", placeholder="min. 6 characters")
                confirm_password = st.text_input("Confirm password", type="password")
                signup_submitted = st.form_submit_button("✨  Create account", use_container_width=True, type="primary")
            if signup_submitted:
                if new_password != confirm_password:
                    st.error("Passwords don't match.")
                else:
                    ok, msg = create_user(new_username, new_password)
                    (st.success if ok else st.error)(msg)
            st.markdown(
                "<div class='login-hint'>Accounts are stored in Postgres with a hashed password — never plaintext.</div>",
                unsafe_allow_html=True,
            )

    st.stop()

# ══════════════════════════════════════════════════════════════════════════
#  SIDEBAR
# ══════════════════════════════════════════════════════════════════════════
with st.sidebar:
    initial = st.session_state.username[:1].upper() if st.session_state.username else "?"
    st.markdown("<div class='sidebar-title'>🪐 PlanMyTrip AI</div>", unsafe_allow_html=True)
    st.markdown(f"""
    <div class="sidebar-user-row">
        <div class="avatar-circle">{initial}</div>
        <div>
            <div class="sidebar-user-name">{st.session_state.username}</div>
            <div class="sidebar-user-tag">Signed in</div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    if st.button("🚪  Log out", use_container_width=True, type="secondary"):
        for key in defaults:
            st.session_state[key] = defaults[key]
        st.rerun()

    st.markdown("---")
    st.caption(f"Thread: `{st.session_state.thread_id}`")
    if st.button("🔄  New Thread", use_container_width=True, type="secondary"):
        st.session_state.thread_id = f"{st.session_state.username}_{uuid.uuid4().hex[:8]}"
        st.session_state.latest_result = None
        st.session_state.waiting_for_approval = False
        st.rerun()

    st.markdown("<div class='sidebar-title'>Agent Network</div>", unsafe_allow_html=True)
    for step in ["🧭 Supervisor — routes the request",
                 "✈️ Flight Agent", "🏨 Hotel Agent", "🌤️ Weather Agent",
                 "💰 Budget Agent", "🗓️ Itinerary Agent",
                 "🧑‍⚖️ Human Approval", "🧠 Final Response"]:
        st.markdown(f"<div class='sidebar-chip'>{step}</div>", unsafe_allow_html=True)

    # ── Admin panel (only visible to usernames in ADMIN_USERS) ──
    if st.session_state.username in ADMIN_USERS:
        st.markdown("---")
        st.markdown("<div class='sidebar-title'>🛡️ Admin Panel</div>", unsafe_allow_html=True)
        with st.expander("👥 Registered users", expanded=False):
            users = get_all_users()
            if not users:
                st.caption("No signed-up accounts yet (demo logins aren't stored).")
            else:
                st.caption(f"{len(users)} account(s) — sign-ups only, not demo logins")
                st.dataframe(
                    {
                        "Username": [u[0] for u in users],
                        "First login": [u[1].strftime("%Y-%m-%d %H:%M") if u[1] else "" for u in users],
                        "Last login": [u[2].strftime("%Y-%m-%d %H:%M") if u[2] else "" for u in users],
                        "Login count": [u[3] for u in users],
                    },
                    use_container_width=True,
                    hide_index=True,
                )
                if st.button("🔄 Refresh", key="admin_refresh", use_container_width=True):
                    st.rerun()

# ══════════════════════════════════════════════════════════════════════════
#  BRAND HEADER
#  Logout also lives here (not just the sidebar) so it's always reachable
#  even if the person collapses the sidebar.
# ══════════════════════════════════════════════════════════════════════════
header_left, header_right = st.columns([4, 1])
with header_left:
    st.markdown(f"""
    <div class="brand-bar">
        <div>
            <div class="brand-title">🪐 PlanMyTrip AI</div>
            <div class="brand-sub">Supervisor-orchestrated multi-agent trip planning — with a human in the loop</div>
        </div>
        <div style="text-align:right; color:#9d8fc2; font-size:0.85rem;">
            Welcome, <b style="color:#f0abfc;">{st.session_state.username}</b>
        </div>
    </div>
    """, unsafe_allow_html=True)
with header_right:
    st.markdown("<div style='height:0.4rem'></div>", unsafe_allow_html=True)
    if st.button("🚪 Logout", key="header_logout", use_container_width=True, type="secondary"):
        for key in defaults:
            st.session_state[key] = defaults[key]
        st.rerun()

# ══════════════════════════════════════════════════════════════════════════
#  EMPTY-STATE DESTINATION STRIP (only before the first trip, feels "real")
# ══════════════════════════════════════════════════════════════════════════
if not st.session_state.trip_history and not st.session_state.latest_result:
    DESTINATIONS = [
        ("🇯🇵 Tokyo",   "https://images.unsplash.com/photo-1540959733332-eab4deabeeaf?w=340&q=70"),
        ("🇮🇸 Iceland", "https://images.unsplash.com/photo-1500989145603-8e7ef71d639e?w=340&q=70"),
        ("🇹🇭 Bangkok", "https://images.unsplash.com/photo-1508009603885-50cf7c579365?w=340&q=70"),
        ("🇮🇹 Rome",    "https://images.unsplash.com/photo-1552832230-c0197dd311b5?w=340&q=70"),
        ("🇮🇩 Bali",    "https://images.unsplash.com/photo-1537996194471-e657df975ab4?w=340&q=70"),
    ]
    st.markdown("<div class='sidebar-title' style='color:#e4d4ff;'>Where should the agents plan for?</div>",
                unsafe_allow_html=True)
    cols = st.columns(5)
    for col, (name, img_url) in zip(cols, DESTINATIONS):
        with col:
            st.markdown(f"<div class='dest-card'><img src='{img_url}'/><div class='dest-label'>{name}</div></div>",
                        unsafe_allow_html=True)
    st.markdown("<br>", unsafe_allow_html=True)

    qcols = st.columns(4)
    QUICK = ["7-day Japan under ₹2L, no overnight flights", "Weekend in Dubai, budget hotels",
             "10-day Europe backpacking trip", "Bali honeymoon, 5 days, luxury"]
    for qc, label in zip(qcols, QUICK):
        with qc:
            if st.button(label, key=f"q_{label}", type="secondary"):
                st.session_state.pending_query = label

# ══════════════════════════════════════════════════════════════════════════
#  PIPELINE PROCESSING
# ══════════════════════════════════════════════════════════════════════════
def run_pipeline(user_query: str):
    graph_config = {"configurable": {"thread_id": st.session_state.thread_id}}
    try:
        with st.spinner("Agents are planning your trip..."):
            result = app.invoke(
                {
                    "messages": [HumanMessage(content=user_query)],
                    "user_id": st.session_state.username,
                    "user_query": user_query,
                    "flight_results": "", "hotel_results": "", "weather_results": "",
                    "budget_results": "", "itinerary": "", "final_response": "",
                    "llm_calls": 0,
                },
                config=graph_config,
            )
        st.session_state.latest_result = result
        st.session_state.latest_query = user_query
        st.session_state.waiting_for_approval = "__interrupt__" in result
    except Exception as e:
        tb = traceback.format_exc()
        print("\n========== PIPELINE ERROR (run_pipeline) ==========")
        print(tb)
        print("====================================================\n")
        st.error(f"Something went wrong while planning your trip: {e!r}")
        with st.expander("🔍 Full error details (for debugging)"):
            st.code(tb, language="python")


chat_query = st.chat_input("Describe your trip — destination, days, budget, preferences…")
if chat_query:
    st.session_state.pending_query = chat_query

if st.session_state.pending_query:
    run_pipeline(st.session_state.pending_query)
    st.session_state.pending_query = None

# ══════════════════════════════════════════════════════════════════════════
#  PAST TRIPS — rendered first, like scrollback in a chat
# ══════════════════════════════════════════════════════════════════════════
for turn in st.session_state.trip_history:
    with st.chat_message("user"):
        st.markdown(f"<div class='user-bubble'>{turn['query']}</div>", unsafe_allow_html=True)
        st.markdown(f"<div class='chat-time'>{turn['timestamp']}</div>", unsafe_allow_html=True)
    with st.chat_message("assistant"):
        st.markdown(f"<div class='final-plan'>{md(turn['final_response'])}</div>", unsafe_allow_html=True)

# ══════════════════════════════════════════════════════════════════════════
#  CURRENT TURN — pipeline tracker, agent cards, approval, final plan
# ══════════════════════════════════════════════════════════════════════════
result = st.session_state.get("latest_result")

if result:
    with st.chat_message("user"):
        st.markdown(f"<div class='user-bubble'>{st.session_state.get('latest_query','')}</div>",
                    unsafe_allow_html=True)

    with st.chat_message("assistant"):
        selected = result.get("selected_agents", [])
        stage = "complete" if result.get("final_response") else (
            "approval" if st.session_state.waiting_for_approval else "planned")

        labels = {
            "flight_agent": "✈️ Flight", "hotel_agent": "🏨 Hotel", "weather_agent": "🌤️ Weather",
            "budget_agent": "💰 Budget", "itinerary_agent": "🗓️ Itinerary",
            "human_approval": "🧑‍⚖️ Approval", "final_response": "🧠 Final",
        }
        chips = "<div class='pipe-step done'>🧭 Supervisor</div>"
        for key, label in labels.items():
            if key == "human_approval":
                cls = "active" if stage == "approval" else ("done" if stage == "complete" else "")
            elif key == "final_response":
                cls = "done" if stage == "complete" else ""
            else:
                cls = "done" if key in selected else ""
            chips += f"<div class='pipe-step {cls}'>{label}</div>"
        st.markdown(f"<div class='pipeline-row'>{chips}</div>", unsafe_allow_html=True)

        st.markdown(f"""
        <div class="glow-card">
            <div class="card-head"><span class="card-icon">🧭</span><span class="card-title">Supervisor Plan</span></div>
            <div class="card-body">{md(result.get("supervisor_reasoning", "")) or "No reasoning returned."}</div>
        </div>
        """, unsafe_allow_html=True)

        constraints = result.get("trip_constraints", {}) or {}
        if constraints:
            def _chip_value(v):
                if isinstance(v, (list, tuple)):
                    return ", ".join(str(x) for x in v) if v else ""
                return str(v)

            chip_html = "".join(
                f"<span class='chip'>{k.replace('_',' ').title()}: {_chip_value(v)}</span>"
                for k, v in constraints.items() if v
            )
            st.markdown(f"<div class='chip-row'>{chip_html}</div>", unsafe_allow_html=True)

        col1, col2 = st.columns(2)
        with col1:
            if result.get("flight_results"):
                st.markdown(f"""<div class="glow-card flight-card"><div class="card-head"><span class="card-icon">✈️</span><span class="card-title">Flights</span></div><div class="card-body">{md(result['flight_results'])}</div></div>""", unsafe_allow_html=True)
            if result.get("weather_results"):
                st.markdown(f"""<div class="glow-card weather-card"><div class="card-head"><span class="card-icon">🌤️</span><span class="card-title">Weather</span></div><div class="card-body">{md(result['weather_results'])}</div></div>""", unsafe_allow_html=True)
        with col2:
            if result.get("hotel_results"):
                st.markdown(f"""<div class="glow-card hotel-card"><div class="card-head"><span class="card-icon">🏨</span><span class="card-title">Hotels</span></div><div class="card-body">{md(result['hotel_results'])}</div></div>""", unsafe_allow_html=True)
            if result.get("budget_results"):
                st.markdown(f"""<div class="glow-card budget-card"><div class="card-head"><span class="card-icon">💰</span><span class="card-title">Budget</span></div><div class="card-body">{md(result['budget_results'])}</div></div>""", unsafe_allow_html=True)

        st.markdown("<div class='sidebar-title' style='color:#e4d4ff;'>🗓️ Draft Itinerary</div>", unsafe_allow_html=True)
        if "__interrupt__" in result:
            draft = result["__interrupt__"][0].value.get("draft_itinerary", "")
        else:
            draft = result.get("itinerary", "")
        st.markdown(f"<div class='glow-card'><div class='card-body'>{md(draft)}</div></div>", unsafe_allow_html=True)

        # ── Human approval ──
        if st.session_state.waiting_for_approval:
            st.markdown("""
            <div class="approval-box">
                <b style="color:#fde68a;">🧑‍⚖️ Your review is needed</b><br>
                <span style="color:#e9d5b8; font-size:0.9rem;">Approve this draft, or leave feedback so the agents can revise it.</span>
            </div>
            """, unsafe_allow_html=True)

            approved = st.radio("Approve this draft?", ["Yes", "No, revise it"], horizontal=True, key="approve_radio")
            feedback = st.text_area("Feedback (used if revising)", disabled=(approved == "Yes"), key="approve_feedback")

            if st.button("✅ Submit Approval", type="primary", key="submit_approval"):
                graph_config = {"configurable": {"thread_id": st.session_state.thread_id}}
                try:
                    with st.spinner("Finalizing your travel plan..."):
                        final_result = app.invoke(
                            Command(resume={"approved": approved == "Yes", "feedback": feedback}),
                            config=graph_config,
                        )
                    st.session_state.latest_result = final_result
                    st.session_state.waiting_for_approval = False
                    st.rerun()
                except Exception as e:
                    tb = traceback.format_exc()
                    print("\n========== PIPELINE ERROR (approval resume) ==========")
                    print(tb)
                    print("=======================================================\n")
                    st.error(f"Something went wrong while finalizing: {e!r}")
                    with st.expander("🔍 Full error details (for debugging)"):
                        st.code(tb, language="python")

        # ── Final plan ──
        if result.get("final_response"):
            st.markdown("<div class='sidebar-title' style='color:#f0abfc; font-size:1.1rem;'>🧠 Final Travel Plan</div>",
                        unsafe_allow_html=True)
            st.markdown(f"<div class='final-plan'>{md(result['final_response'])}</div>", unsafe_allow_html=True)

            already_saved = any(
                t.get("final_response") == result["final_response"] for t in st.session_state.trip_history
            )
            if not already_saved:
                st.session_state.trip_history.append({
                    "query": st.session_state.get("latest_query", ""),
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "final_response": result["final_response"],
                })

            file_content = f"""# PlanMyTrip AI — Travel Plan
**Traveler:** {st.session_state.username}
**Generated:** {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
**Request:** {st.session_state.get('latest_query','')}

---
## Supervisor Reasoning
{result.get('supervisor_reasoning', '')}

## Flights
{result.get('flight_results', 'N/A')}

## Hotels
{result.get('hotel_results', 'N/A')}

## Weather
{result.get('weather_results', 'N/A')}

## Budget
{result.get('budget_results', 'N/A')}

## Final Plan
{result['final_response']}
"""
            st.download_button(
                "⬇️ Download this plan",
                data=file_content,
                file_name=f"planmytrip_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md",
                mime="text/markdown",
            )