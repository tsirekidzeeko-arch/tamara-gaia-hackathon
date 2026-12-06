"""Tamara platform — Streamlit dashboard in Georgian (CLAUDE.md §6.6).

Same engine as the Telegram bot: the agent (agent.tamara), the control service (control.purchase),
the payment service (payments.*) and the gateway (gateway.*). Long agent runs happen in a background
thread; the chat area refreshes itself every 2 seconds while Tamara works.
Run: uv run streamlit run dashboard/app.py
"""
from __future__ import annotations

import html
import io
import json
import sys
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402
import yaml  # noqa: E402

from agent import session as store  # noqa: E402
from agent.session import Reply, Session  # noqa: E402
from agent.tamara import Tamara  # noqa: E402
from control import purchase as control  # noqa: E402
from control import reports  # noqa: E402
from gateway import catalog, firewall  # noqa: E402
from gateway.live_search import list_candidates  # noqa: E402
from payments import flitt  # noqa: E402
from shared import audit, config  # noqa: E402
from shared import sustainability as sus  # noqa: E402
from shared.config import DATA_DIR, DB_PATH  # noqa: E402
from shared.schemas import CATEGORY_KA, Category  # noqa: E402

ASSETS = Path(__file__).resolve().parent / "assets"
SLOGAN = "Tamara · Buys smart. Pays safe."
st.set_page_config(page_title="Tamara · Buys smart. Pays safe.", page_icon=str(ASSETS / "avatar.png"), layout="wide")
st.markdown("""<style>
@import url('https://fonts.googleapis.com/css2?family=Noto+Sans+Georgian:wght@400;500;600;700&family=Noto+Serif+Georgian:wght@600;700&display=swap');
:root{--plum:#3a1450;--plum2:#6b2a6e;--gold:#e8a820;--gold2:#f6c95b;--cream:#fffaf1;--ink:#2a1430;--line:#eee3d3}
html,body,[class*="css"],.stMarkdown,button,input,textarea{font-family:'Noto Sans Georgian',system-ui,sans-serif!important}
.stApp{background:radial-gradient(1200px 500px at 90% -10%,#fff1d6 0%,transparent 60%),var(--cream)}
.block-container{padding-top:1.2rem;max-width:1180px}
h1,h2,h3{color:var(--plum);font-family:'Noto Serif Georgian',serif!important;letter-spacing:.2px}
[data-testid="stHeader"]{background:transparent}
/* hero */
.hero{position:relative;overflow:hidden;border-radius:22px;padding:26px 30px;margin:4px 0 18px;
 background:linear-gradient(120deg,var(--plum) 0%,#5a1f63 55%,#8a3a7a 100%);color:#fff;box-shadow:0 12px 30px rgba(58,20,80,.25)}
.hero:after{content:"";position:absolute;right:-60px;top:-60px;width:220px;height:220px;border-radius:50%;
 background:radial-gradient(circle,rgba(246,201,91,.55),rgba(246,201,91,0) 70%)}
.hero h1{color:#fff!important;margin:0;font-size:2rem;line-height:1.25}
.hero p{margin:.35rem 0 0;color:#f3e6f5;font-size:1rem;max-width:760px}
.hero .crown{color:var(--gold2)}
/* sidebar */
[data-testid="stSidebar"]{background:linear-gradient(180deg,#fff 0%,#fbf3e4 100%);border-right:1px solid var(--line)}
[data-testid="stSidebar"] img{border-radius:14px;background:#fff;padding:6px 4px}
.slogan{color:var(--plum);font-weight:700;font-size:1.02rem;margin:8px 0 2px}
[data-testid="stSidebar"] [role="radiogroup"]{gap:4px;width:100%}
[data-testid="stSidebar"] .stRadio,[data-testid="stSidebar"] .stRadio>div,[data-testid="stSidebar"] .stRadio [role="radiogroup"]>*{width:100%!important}
h3{font-size:1.3rem!important}
[data-testid="stSidebar"] [role="radiogroup"] label{width:100%;display:flex!important;box-sizing:border-box;padding:9px 12px;border-radius:12px;transition:all .15s;margin:0}
[data-testid="stSidebar"] [role="radiogroup"] label:hover{background:#f4e8f2}
[data-testid="stSidebar"] [role="radiogroup"] label[data-selected="true"]{background:linear-gradient(90deg,var(--plum),var(--plum2));color:#fff}
[data-testid="stSidebar"] [role="radiogroup"] label[data-selected="true"] *{color:#fff!important}
[data-testid="stSidebar"] [role="radiogroup"] label>div>div:first-child{display:none}
[data-testid="stSidebar"] [role="radiogroup"] label p{font-size:.98rem;font-weight:500}
.side-chip{display:block;background:#fff;border:1px solid var(--line);border-radius:12px;padding:8px 12px;margin:6px 0;font-size:.85rem;color:var(--ink)}
/* buttons */
.stButton>button,.stDownloadButton>button,.stLinkButton>a,[data-testid="stFormSubmitButton"]>button{border-radius:12px!important;
 border:1px solid #d9c3dd!important;color:var(--plum)!important;background:#fff!important;font-weight:600;transition:all .15s;min-height:42px}
.stButton>button:hover,.stDownloadButton>button:hover{border-color:var(--plum2)!important;background:#faf2fa!important;transform:translateY(-1px);box-shadow:0 4px 12px rgba(58,20,80,.12)}
.stButton>button[kind="primary"],[data-testid="stFormSubmitButton"]>button[kind="primary"]{background:linear-gradient(90deg,var(--gold),var(--gold2))!important;
 color:#3a1450!important;border:none!important;box-shadow:0 6px 16px rgba(232,168,32,.35)}
/* cards */
[data-testid="stVerticalBlockBorderWrapper"]:has(>div>[data-testid="stVerticalBlock"]){border-radius:18px!important}
div[data-testid="stVerticalBlockBorderWrapper"]{background:#fff;border-color:var(--line)!important;box-shadow:0 4px 18px rgba(58,20,80,.06)}
[data-testid="stExpander"]{background:#fff;border-radius:16px;border:1px solid var(--line);box-shadow:0 4px 18px rgba(58,20,80,.05)}
[data-testid="stMetric"]{background:#fff;border:1px solid var(--line);border-radius:16px;padding:14px 18px;box-shadow:0 4px 14px rgba(58,20,80,.06)}
[data-testid="stMetricValue"]{color:var(--plum);font-weight:700}
[data-testid="stDataFrame"]{border-radius:14px;overflow:hidden}
.stTabs [data-baseweb="tab-list"]{gap:6px}
.stTabs [data-baseweb="tab"]{background:#fff;border:1px solid var(--line);border-radius:12px 12px 0 0;padding:8px 14px}
.stTabs [aria-selected="true"]{background:#f6ecf5;color:var(--plum)}
/* chat */
.me{margin:10px 0 10px auto;max-width:78%;background:linear-gradient(120deg,var(--plum),var(--plum2));color:#fff;
 padding:12px 16px;border-radius:18px 18px 4px 18px;box-shadow:0 6px 16px rgba(58,20,80,.2);width:fit-content}
.prog{color:#7a5a80;font-size:.92rem;background:#fff6e3;border:1px dashed var(--gold2);padding:8px 12px;border-radius:12px;margin:6px 0;width:fit-content}
.who{display:flex;align-items:center;gap:8px;font-weight:700;color:var(--plum);margin-bottom:4px}
.who img{width:30px;height:30px;border-radius:50%;object-fit:cover;border:2px solid var(--gold2)}
[data-testid="stChatInput"]{border-radius:16px!important;border:1.5px solid #d9c3dd!important;box-shadow:0 8px 24px rgba(58,20,80,.10)}
/* badges */
.badge{display:inline-block;padding:3px 12px;border-radius:999px;font-size:.82rem;background:#f1eaf3;color:var(--plum);margin-right:4px;font-weight:600}
.ok{background:#dcf5e5;color:#13643a}.warn{background:#fff1cc;color:#7a5200}.bad{background:#fde2e1;color:#9b1c1c}
.feature{background:#fff;border:1px solid var(--line);border-radius:16px;padding:14px 16px;height:100%;box-shadow:0 4px 14px rgba(58,20,80,.05)}
.feature b{color:var(--plum)}
footer{visibility:hidden}
</style>""", unsafe_allow_html=True)


def avatar_b64() -> str:
    import base64
    return base64.b64encode((ASSETS / "avatar.png").read_bytes()).decode()


AVATAR = avatar_b64()


def hero(title: str, sub: str = "") -> None:
    st.markdown(f'<div class="hero"><h1>{title}</h1>' + (f"<p>{sub}</p>" if sub else "") + "</div>",
                unsafe_allow_html=True)

STATUS_KA = {
    "CREATED": "შექმნილი", "AWAITING_APPROVAL": "⏳ ელოდება დასტურს", "APPROVED": "✅ დადასტურებული",
    "REJECTED": "❌ უარყოფილი", "BLOCKED": "⛔ დაბლოკილი", "PAYING": "💳 იხდება", "PAYMENT_PENDING": "💳 მუშავდება",
    "PAID": "✅ გადახდილი", "DECLINED": "❌ გადახდა უარყოფილია", "FAILED": "⚠️ შეცდომა",
    "PARTIALLY_PAID": "⚠️ ნაწილობრივ გადახდილი", "PRICE_CHANGED": "🔄 ფასი შეიცვალა",
    "AWAITING_DELIVERY": "🚚 მიწოდება მიმდინარეობს", "DELIVERED": "📦 მიღებულია",
    "REFUND_REQUESTED": "↩️ თანხის დაბრუნება მოთხოვნილია", "REFUNDED": "↩️ თანხა დაბრუნდა",
}
BADGE = {"PAID": "ok", "DELIVERED": "ok", "APPROVED": "ok", "AWAITING_APPROVAL": "warn",
         "AWAITING_DELIVERY": "warn", "PRICE_CHANGED": "warn", "REJECTED": "bad", "DECLINED": "bad",
         "BLOCKED": "bad", "FAILED": "bad", "REFUNDED": "warn"}


def badge(status: str) -> str:
    return f'<span class="badge {BADGE.get(status, "")}">{STATUS_KA.get(status, status)}</span>'


def esc(text: str) -> str:
    """Plain text -> markdown that keeps line breaks and does not turn $ into formulas."""
    return text.replace("$", "\\$").replace("\n", "  \n")


# ------------------------------------------------------------------ engine + runs (shared across reruns)
@st.cache_resource
def engine() -> Tamara:
    return Tamara()


@st.cache_resource
def runs() -> dict:
    return {}


def run_of(sid: str) -> dict:
    r = runs()
    if sid not in r:
        r[sid] = {"log": [], "running": False, "lock": threading.Lock()}
    return r[sid]


def telegram_push(reply: Reply, force: bool = False) -> None:
    """Approvals / accountant alerts from the platform are also delivered to Telegram (best effort).
    force=True: always mirror (decisions taken on the platform must show up in Telegram too)."""
    token = config.get("TELEGRAM_BOT_TOKEN")
    if reply.to == "dashboard":
        reply.to = None
    chat = reply.to or config.get("TELEGRAM_CHAT_ID")
    has_control_buttons = any(b.data.split(":")[0] in ("appr", "dlv", "wait", "refund")
                              for row in reply.buttons for b in row)
    if not token or not chat or not (force or reply.to or has_control_buttons):
        return
    markup = {"inline_keyboard": [[{"text": b.label, "callback_data": b.data} for b in row]
                                  for row in reply.buttons]} if reply.buttons else None
    try:
        httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=10,
                   json={"chat_id": chat, "text": ("🖥 პლატფორმიდან:\n" + reply.text)[:3900],
                         "reply_markup": markup, "disable_web_page_preview": True})
    except Exception:
        pass


def start_job(sid: str, fn, *args) -> None:
    """Run an agent/control call in the background; every reply lands in the session's log."""
    run = run_of(sid)

    def notify(r: Reply) -> None:
        run["log"].append(("tamara", r))
        telegram_push(r)

    def job():
        with run["lock"]:
            run["running"] = True
            try:
                for r in fn(*args, notify):
                    notify(r)
            except Exception as e:
                audit.log("dashboard", "agent.error", {"error": type(e).__name__})
                run["log"].append(("tamara", Reply("ბოდიში, ტექნიკური შეფერხებაა 🙏 სცადეთ თავიდან.")))
            finally:
                run["running"] = False

    threading.Thread(target=job, daemon=True).start()


def control_action(data: str, who: str, sid: str | None = None) -> list[str]:
    """appr / dlv / wait / refund buttons -> control service (same functions as the Telegram bot)."""
    kind, _, rest = data.partition(":")
    parts = rest.split(":")
    if kind == "appr":
        fn = lambda notify: control.decide(parts[0], int(parts[1]), parts[2] == "y", who, "dashboard", notify)  # noqa: E731
    elif kind == "dlv":
        fn = lambda notify: control.confirm_delivery(parts[0], parts[1], who)  # noqa: E731
    elif kind == "wait":
        fn = lambda notify: control.wait_more(parts[0], parts[1], who)  # noqa: E731
    else:
        fn = lambda notify: control.refund(parts[0], parts[1], who)  # noqa: E731
    if sid:
        start_job(sid, fn)
    else:
        with st.spinner("ვამუშავებ…"):
            out = []
            for r in fn(out.append):
                out.append(r)
        for r in out:
            st.info(r.text)
            telegram_push(r, force=True)                 # same result shows up in Telegram
        return [r.text for r in out]
    return []


def who() -> str:
    return st.session_state.get("user_name") or "თანამშრომელი"


# ------------------------------------------------------------------ access (public link -> password)
def gate() -> None:
    pw = config.get("DASHBOARD_PASSWORD")
    if not pw or st.session_state.get("authed"):
        return
    c = st.columns([1, 2, 1])[1]
    with c:
        st.image(str(ASSETS / "logo.png"), width="stretch")
        with st.form("login"):
            typed = st.text_input("🔒 პაროლი", type="password")
            if st.form_submit_button("შესვლა", type="primary", width="stretch"):
                import hmac
                if hmac.compare_digest(typed, pw):
                    st.session_state["authed"] = True
                    st.rerun()
                st.error("პაროლი არასწორია")
    st.stop()


gate()

# ------------------------------------------------------------------ sidebar
PAGES = ["🏠 მთავარი", "💬 ახალი მოთხოვნა", "✅ დასტურები", "📦 შეკვეთები", "📊 ისტორია / ანგარიში",
         "⚙️ პარამეტრები", "🛡️ უსაფრთხოება", "📜 ჟურნალი"]
with st.sidebar:
    st.image(str(ASSETS / "logo.png"), width="stretch")
    st.caption("AI შესყიდვების აგენტი ქართული კომპანიებისთვის")
    page = st.radio("გვერდი", PAGES, label_visibility="collapsed", key="nav")
    st.text_input("თქვენი სახელი", key="user_name", placeholder="თანამშრომელი")
    company = catalog.load_company()
    v = flitt.vault()
    st.markdown(f'<span class="side-chip">🏢 {company.name}</span>'
                f'<span class="side-chip">💳 ' + (f'Flitt sandbox (TBC) · {(v.get("masked_card") or "")[-4:]}'
                                                 if v.get("rectoken") else "MOCK TBC") + '</span>'
                '<span class="side-chip">🧪 მხოლოდ sandbox, ნამდვილი ფული არ მოძრაობს</span>',
                unsafe_allow_html=True)


# ================================================================== 1. new request (chat with Tamara)
def answered(r: Reply, s: Session | None) -> str | None:
    """For a question card: the answer already given (then the buttons are hidden)."""
    for row in r.buttons:
        for b in row:
            if s and b.data.startswith(("ans:", "man:")):
                qid = b.data.split(":")[1]
                q = next((q for q in s.questions if q.id == qid), None)
                if q is None:                            # questions of an earlier round: already answered
                    return "პასუხი მიღებულია"
                return q.answer or ("✍️ ველოდები თქვენს პასუხს…" if s.awaiting_answer == qid else None)
    return None


def render_reply(r: Reply, key: str, sid: str, s: Session | None = None) -> None:
    if r.kind == "progress":
        st.markdown(f'<div class="prog">⏳ {r.text}</div>', unsafe_allow_html=True)
        return
    with st.container(border=True):
        st.markdown(f'<div class="who"><img src="data:image/png;base64,{AVATAR}">თამარა</div>',
                    unsafe_allow_html=True)
        if r.to and r.to != "dashboard":
            st.caption("📨 გაეგზავნა დამდასტურებელს / ბუღალტერს (Telegram)")
        imgs = [(u, c) for u, c in r.photos if u][:6]
        if imgs:
            cols = st.columns(min(len(imgs), 3))
            for i, (u, c) in enumerate(imgs):
                with cols[i % len(cols)]:
                    try:
                        st.image(u, caption=c[:120], width="stretch")
                    except Exception:
                        st.caption(c[:120])
        if not alternatives_table(r, s):
            st.markdown(esc(r.text))
        if r.document and Path(r.document).exists():
            st.download_button("📄 ანგარიშ-ფაქტურა + ზედნადები (MOCK)", Path(r.document).read_bytes(),
                               file_name=Path(r.document).name, mime="text/html", key=f"doc-{key}")
        ans = answered(r, s)
        if ans:
            st.markdown(f"**✅ {esc(ans)}**")
            return
        flat = [b for row in r.buttons for b in row]
        rows = [flat[i:i + 3] for i in range(0, len(flat), 3)] if len(r.buttons) == 1 and len(flat) > 3 else r.buttons
        for j, row in enumerate(rows):
            cols = st.columns(len(row))
            for c, b in zip(cols, row):
                if c.button(b.label, key=f"b-{key}-{j}-{b.data}", width="stretch"):
                    press(sid, b.data)


def alternatives_table(r: Reply, s: Session | None) -> bool:
    """Tamara's 3 options as clean tables (Excel-style). False -> caller shows the plain text."""
    if r.kind != "alternatives" or not r.parts or not s:
        return False
    ids = [b.data.split(":", 1)[1] for row in r.buttons for b in row if b.data.startswith("choose:")]
    baskets = [b for b in s.baskets if b.id in ids]
    if not baskets or len(baskets) != len(ids):
        return False
    from gateway.optimizer import basket_rows
    by_id = {p.id: p for ps in s.offers.values() for p in ps}
    sups = {x.id: x for x in catalog.get_suppliers(trusted_only=False)}
    st.markdown(esc(r.parts[0]))
    for b in baskets:
        if s.pickup:
            st.markdown(f"##### 🛒 ვარიანტი #{b.rank}{' ⭐ რეკომენდაცია' if b.rank == 1 else ''}: "
                        f"**{b.total_gel:.2f} ₾** · 🚶 თავად გატანით · {b.suppliers_count} მაღაზია")
            from gateway.optimizer import branch_map_url
            st.caption("📍 უახლოესი ფილიალი: " + " · ".join(
                f"[{sups[d.supplier_id].name}]({branch_map_url(sups[d.supplier_id])})" for d in b.delivery))
        else:
            st.markdown(f"##### 🛒 ვარიანტი #{b.rank}{' ⭐ რეკომენდაცია' if b.rank == 1 else ''}: "
                        f"**{b.total_gel:.2f} ₾** მიტანის ჩათვლით · {b.suppliers_count} მაღაზია · "
                        f"მიტანა {b.delivery_days} დღე · ≈{b.co2_kg:g} კგ CO₂")
        df = pd.DataFrame(basket_rows(b, by_id, sups, pickup=s.pickup))
        df = df.drop(columns=[c for c in ("🌱", "ფასდაკლება", "₾ / ერთეული", "შეფუთვა") if c in df.columns and not df[c].astype(bool).any()])
        # link right after the product, so it is visible without scrolling sideways
        df = df[[c for c in df.columns if c != "ბმული"][:2] + ["ბმული"] +
                [c for c in df.columns if c != "ბმული"][2:]]
        st.dataframe(df, hide_index=True, width="stretch", column_config={
            "მაღაზია": st.column_config.TextColumn(width="medium"),
            "პროდუქტი": st.column_config.TextColumn(width="medium"),
            "ბმული": st.column_config.LinkColumn("ბმული", display_text="🔗 გახსნა", width="small"),
            "რაოდ.": st.column_config.NumberColumn(width="small"),
            "ფასი ₾": st.column_config.NumberColumn(format="%.2f ₾", width="small"),
            "ჯამი ₾": st.column_config.NumberColumn(format="%.2f ₾", width="small")})
        if b.note_ka:
            st.caption("💬 " + b.note_ka)
    rest = r.text.split(r.parts[-1], 1)
    st.markdown(esc(r.parts[-1] + (rest[1] if len(rest) > 1 else "")))
    return True


def press(sid: str, data: str) -> None:
    run = run_of(sid)
    if run["running"] or data == "noop":
        return
    run["log"].append(("me_button", data))
    if data.split(":")[0] in ("appr", "dlv", "wait", "refund"):
        control_action(data, who(), sid)
    else:
        s = store.load(sid) or st.session_state.get("session_obj")
        if s.id != sid:
            return
        if data.startswith("man:"):
            q = next((q for q in s.questions if q.id == data[4:]), None)
            st.session_state["manual_for"] = q.text if q else ""
        run["session"] = s
        start_job(sid, engine().handle_button, s, data)
    st.rerun()


def new_session() -> Session:
    s = Session(channel="dashboard", requester=who(), chat="dashboard")
    store.save(s, chat="dashboard")
    st.session_state["sid"] = s.id
    st.session_state["session_obj"] = s
    return s


def page_request() -> None:
    hero("💬 ახალი მოთხოვნა <span class='crown'>👑</span>", "მომწერეთ, რა სჭირდება ოფისს. თამარა იპოვის, შეადარებს და თვითონ იყიდის, საჭიროებისას კი დასტურს ითხოვს.")
    c1, c2 = st.columns([2, 5])
    if c1.button("🆕 ახალი მოთხოვნა", width="stretch") or "sid" not in st.session_state:
        new_session()
        st.rerun()
    c2.caption("მომწერეთ, რისი შესყიდვა გსურთ და რამდენი. დანარჩენს თამარა თქვენთან ერთად დააზუსტებს და საუკეთესო შეთავაზებას მოძებნის.")
    sid = st.session_state["sid"]
    if not run_of(sid)["log"]:
        f1, f2, f3 = st.columns(3)
        n_trusted = len(catalog.get_suppliers(trusted_only=True))
        f1.markdown(f'<div class="feature">🔎 <b>იპოვის</b><br>ეძებს {n_trusted} სანდო ქართულ მაღაზიაში, '
                    'ფასდაკლებებს პირველ რიგში.</div>', unsafe_allow_html=True)
        f2.markdown('<div class="feature">⚖️ <b>შეადარებს</b><br>შეადარებს 3 ყველაზე იაფ ვარიანტს მიტანის ჩათვლით, '
                    'ფოტოებით, ბმულებითა და დასაბუთებით.</div>', unsafe_allow_html=True)
        f3.markdown('<div class="feature">🛡️ <b>უსაფრთხოდ იყიდის</b><br>კომპანიის წესების მიხედვით თვითონ იხდის, '
                    'საჭიროებისას დასტურს ითხოვს.</div>', unsafe_allow_html=True)

    @st.fragment(run_every="2s")
    def chat_area():
        run = run_of(sid)
        s = run.get("session") if run["running"] else None
        s = s or store.load(sid)
        for n, (role, item) in enumerate(run["log"]):
            if role == "me":
                st.markdown(f'<div class="me">{html.escape(item)}</div>', unsafe_allow_html=True)
            elif role == "me_button":
                continue
            else:
                render_reply(item, f"{sid}-{n}", sid, s)
        if run["running"]:
            st.markdown('<div class="prog">✍️ თამარა მუშაობს…</div>', unsafe_allow_html=True)
        if s and s.steps:
            with st.expander(f"🔎 თამარას ნაბიჯები ({len(s.steps)})"):
                st.markdown(esc("\n".join(s.steps[-40:])))

    chat_area()
    hint = st.session_state.get("manual_for")
    text = st.chat_input(f"✍️ {hint}" if hint else "მაგ.: 2 კგ ყავა, 10 შეკვრა A4 ქაღალდი…")
    text = text or st.session_state.pop("example", None)
    if text:
        st.session_state["manual_for"] = ""
        run = run_of(sid)
        if run["running"]:
            st.toast("თამარა ჯერ კიდევ მუშაობს, ერთი წამით 🙏")
            return
        s = store.load(sid) or st.session_state["session_obj"]
        s.requester = who()
        run["log"].append(("me", text))
        run["session"] = s
        start_job(sid, engine().handle_text, s, text)
        st.rerun()


# ================================================================== 2. approvals
def lines_table(p: control.Purchase) -> pd.DataFrame:
    rows = []
    for o in p.orders:
        for l in o.lines:
            rows.append({"ფოტო": l.image_url or None, "ნივთი": l.title, "მაღაზია": o.supplier_name,
                         "რაოდ.": l.qty, "ფასი ₾": l.unit_price, "ჯამი ₾": l.line_total, "ბმული": l.url})
    return pd.DataFrame(rows)


TABLE_CFG = {"ფოტო": st.column_config.ImageColumn("ფოტო", width="small"),
             "ბმული": st.column_config.LinkColumn("ბმული", display_text="🔗 გახსნა")}


def page_approvals() -> None:
    hero("✅ დასტურები", "შესყიდვები, რომლებიც ადამიანის გადაწყვეტილებას ელოდება კატეგორიის წესის ან ლიმიტის გამო.")
    for msg in st.session_state.pop("flash", None) or []:   # result of the click before the rerun
        st.success(msg)
    pending = [p for p in control.all_purchases() if p.status == "AWAITING_APPROVAL"]
    if not pending:
        st.info("ახლა დასადასტურებელი სხვა არაფერია 🙂")
    for p in pending:
        st_ = p.current_step()
        with st.container(border=True):
            st.markdown(f"### {p.id} · {p.total:.2f} ₾ · მომთხოვნი: {p.requester}")
            st.markdown(" → ".join(f"{'✅' if s.status == 'approved' else '❌' if s.status == 'rejected' else '⏳'} "
                                   f"{s.approver_name}" for s in p.steps))
            if st_ and st_.reason:
                st.caption("რატომ სჭირდება დასტური: " + st_.reason)
            st.dataframe(lines_table(p), column_config=TABLE_CFG, hide_index=True, width="stretch")
            if st_:
                idx = p.steps.index(st_)
                c1, c2 = st.columns(2)
                if c1.button(f"✅ ვადასტურებ ({st_.approver_name})", key=f"ap-{p.id}-{idx}", width="stretch"):
                    st.session_state["flash"] = control_action(f"appr:{p.id}:{idx}:y", who())
                    st.rerun()
                if c2.button("❌ უარყოფა", key=f"rj-{p.id}-{idx}", width="stretch"):
                    st.session_state["flash"] = control_action(f"appr:{p.id}:{idx}:n", who())
                    st.rerun()


# ================================================================== 3. orders
def page_orders() -> None:
    hero("📦 შეკვეთები", "ყოველ მაღაზიას აქვს ცალკე შეკვეთა, გადახდა, ანგარიშ-ფაქტურა და ზედნადები.")
    ps = control.all_purchases()
    if not ps:
        st.info("ჯერ შესყიდვა არ ყოფილა.")
    for p in ps:
        head = f"{p.id} · {p.created_at:%d.%m %H:%M} · {p.total:.2f} ₾ · {STATUS_KA.get(p.status, p.status)}"
        with st.expander(head, expanded=p.id == st.session_state.get("open_purchase", ps[0].id)):
            st.markdown(badge(p.status) + (" · 🤖 თამარამ თვითონ გადაიხადა (დასტური არ სჭირდებოდა)" if p.auto else ""),
                        unsafe_allow_html=True)
            if p.steps:
                st.caption("დასტურები: " + " → ".join(
                    f"{s.approver_name}: {s.status}" + (f" ({s.decided_by}, {s.channel})" if s.decided_by else "")
                    for s in p.steps))
            if p.note:
                st.warning(p.note)
            if p.mandate:
                st.caption(f"🔏 Cart Mandate {p.mandate.id} · Ed25519 ხელმოწერა · ჰეში {(p.mandate_hash or '')[:16]}…")
            if p.solana_signature:
                st.markdown(f"⛓️ [Solana Devnet დადასტურება]({'https://explorer.solana.com/tx/' + p.solana_signature + '?cluster=devnet'})")
            for o in p.orders:
                with st.container(border=True):
                    st.markdown(f"**🏪 {o.supplier_name}** · შეკვეთა {o.id} · {badge(o.status)}", unsafe_allow_html=True)
                    pay = o.payment or {}
                    st.caption(f"ქვეჯამი {o.subtotal:.2f} ₾ + მიტანა {o.delivery_fee:.2f} ₾ = **{o.amount:.2f} ₾** · "
                               f"მიტანა ~{o.delivery_days} დღე · გადახდა: {pay.get('provider', '—')} "
                               f"{'(რეალური sandbox)' if pay.get('real_sandbox') else ''} · {pay.get('provider_status', '')}")
                    rows = [{"ფოტო": l.image_url or None, "ნივთი": l.title, "რაოდ.": l.qty, "ფასი ₾": l.unit_price,
                             "ჯამი ₾": l.line_total, "ბმული": l.url} for l in o.lines]
                    st.dataframe(pd.DataFrame(rows), column_config=TABLE_CFG, hide_index=True, width="stretch")
                    c1, c2, c3 = st.columns(3)
                    if o.invoice_no:
                        f = DATA_DIR / "invoices" / f"{o.invoice_no}.html"
                        if f.exists():
                            c1.download_button(f"📄 {o.invoice_no} / {o.waybill_no}", f.read_bytes(),
                                               file_name=f.name, mime="text/html", key=f"inv-{o.id}")
                    if o.status == "AWAITING_DELIVERY":
                        if c2.button("📦 მივიღე", key=f"dl-{o.id}", width="stretch"):
                            control_action(f"dlv:{p.id}:{o.id}", who())
                            st.rerun()
                    if o.status in ("AWAITING_DELIVERY", "DELIVERED"):
                        if c3.button("↩️ დაბრუნება / თანხის მოთხოვნა", key=f"rf-{o.id}", width="stretch",
                                     help="ნივთს აბრუნებთ ან არ მოგივიდათ: თამარა გააუქმებს გადახდას და თანხა "
                                          "კომპანიის ანგარიშზე დაბრუნდება (sandbox)."):
                            control_action(f"refund:{p.id}:{o.id}", who())
                            st.rerun()
                    if o.status not in ("CREATED", "PAYMENT_PENDING"):
                        with st.popover("⚖️ პრეტენზია მაღაზიას (დავის პაკეტი)", width="stretch"):
                            st.caption("თამარა შეაგროვებს ყველა მტკიცებულებას: შეკვეთა, ფოტოები, ბმულები, გადახდა, "
                                       "მანდატი, Solana, დასტურები, თამარას ნაბიჯები და ჟურნალი.")
                            reason = st.text_area("რა პრობლემაა?", key=f"dr-{o.id}",
                                                  placeholder="მაგ.: მოვიდა 2 შეკვრა 3-ის ნაცვლად / დაზიანებული შეფუთვა")
                            pics = st.file_uploader("ფოტოები", type=["jpg", "jpeg", "png"], accept_multiple_files=True,
                                                    key=f"dp-{o.id}")
                            if st.button("📦 პაკეტის შექმნა", key=f"db-{o.id}", type="primary"):
                                from control import dispute
                                d = dispute.build(p.id, o.id, reason, who(), [(f.name, f.getvalue()) for f in pics or []])
                                st.session_state[f"dispute-{o.id}"] = d
                            d = st.session_state.get(f"dispute-{o.id}")
                            if d:
                                st.success(f"✅ {d['id']}: {d['events']} ჟურნალის ჩანაწერი, SHA-256 {d['sha256'][:12]}…")
                                b1, b2 = st.columns(2)
                                if b1.button("📨 მაღაზიისთვის გაგზავნა", key=f"ds-{o.id}", type="primary",
                                             width="stretch"):
                                    from control import dispute
                                    st.session_state[f"dispute-sent-{o.id}"] = dispute.send(p.id, o.id, d["id"], who())
                                b2.download_button("⬇️ ასლი ჩემთვის", Path(d["path"]).read_bytes(),
                                                   file_name=Path(d["path"]).name, mime="text/html", key=f"dd-{o.id}",
                                                   width="stretch")
                                if st.session_state.get(f"dispute-sent-{o.id}"):
                                    st.success(st.session_state[f"dispute-sent-{o.id}"])


# ================================================================== 4. history + Excel
def demo_history_on() -> bool:
    return bool(control.demo_modes().get("demo_history", True))


def report_df(start: date, end: date) -> pd.DataFrame:
    return reports.report(control.all_purchases(), start, end, demo_history_on())


def money(x: float) -> str:
    return f"{x:,.2f} ₾".replace(",", " ")


TABLE_CFG = {
    "ბმული": st.column_config.LinkColumn("ბმული", display_text="🔗 გახსნა"),
    "ერთეულის ფასი ₾": st.column_config.NumberColumn(format="%.2f ₾"),
    "ჯამი ₾": st.column_config.NumberColumn(format="%.2f ₾"),
    "მიტანა ₾": st.column_config.NumberColumn(format="%.2f ₾"),
    "მიტანის CO₂ ≈ კგ": st.column_config.NumberColumn(format="%.1f"),
}


def demo_switch(key: str) -> None:
    on = demo_history_on()
    st.session_state[key] = on
    st.toggle("🧪 სადემო ისტორია (ბოლო 6 თვე)", key=key, help="აშკარად მონიშნული სადემო შესყიდვები (DEMO-…), "
              "ცალკე ფაილში. ნამდვილ შესყიდვებს, ჟურნალს და Solana-ს არ ეხება.",
              on_change=lambda: control.set_demo_mode("demo_history", bool(st.session_state[key])))


def page_home() -> None:
    import altair as alt
    hero("🏠 მთავარი: შესყიდვების ანალიტიკა",
         "რამდენი დაიხარჯა, რაზე და სად, თვეების მიხედვით. თამარა ყველა შესყიდვას იმახსოვრებს.")
    c1, c2, c3 = st.columns([2, 2, 3])
    period = c1.selectbox("პერიოდი", ["ბოლო 6 თვე", "ბოლო 3 თვე", "ეს წელი", "ყველა"], key="home-period")
    today = date.today()
    def months_back(n: int) -> date:
        y, m = divmod(today.year * 12 + today.month - 1 - n, 12)
        return date(y, m + 1, 1)
    start = {"ბოლო 6 თვე": months_back(6), "ბოლო 3 თვე": months_back(3),
             "ეს წელი": today.replace(month=1, day=1), "ყველა": date(2000, 1, 1)}[period]
    with c3:
        demo_switch("demo-home")
    df = report_df(start, today)
    if df.empty:
        st.info("ამ პერიოდში შესყიდვა ჯერ არ არის. დაიწყეთ 💬 ახალი მოთხოვნით.")
        return
    if demo_history_on():
        st.caption("🧪 გრაფიკებში ჩართულია **სადემო ისტორია** (DEMO-…), აშკარად მონიშნული. "
                   "ნამდვილი შესყიდვები ცხრილში მონიშნულია როგორც „ნამდვილი“.")
    k = reports.kpis(df)
    month = today.strftime("%Y-%m")
    b = reports.spent(df)
    this = float((b[b["თვე"] == month]["ჯამი ₾"] + b[b["თვე"] == month]["მიტანა ₾"]).sum()) if not b.empty else 0
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("💰 დახარჯული (შესყიდული)", money(k["spent"]), f"ამ თვეში {money(this)}", delta_color="off")
    m2.metric("🛒 შესყიდვები", k["purchases"], f"სულ მოთხოვნა: {k['all_requests']}", delta_color="off")
    m3.metric("🧾 საშუალო ჩეკი", money(k["avg"]))
    m4.metric("🏪 მაღაზიები", k["shops"], f"🌱 ეკო {k['eco_share']:.0f}%", delta_color="off")

    pv = reports.monthly_by_category(df)
    with st.container(border=True):
        st.markdown("#### 📅 ხარჯი თვეების მიხედვით (კატეგორიებად)")
        if pv.empty:
            st.caption("შესყიდული პროდუქცია ჯერ არ არის.")
        else:
            long = pv.reset_index().melt(id_vars="თვე", var_name="კატეგორია", value_name="₾")
            cats = list(pv.columns)
            bars = alt.Chart(long).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
                x=alt.X("თვე:N", title=None, axis=alt.Axis(labelAngle=0)),
                y=alt.Y("sum(₾):Q", title="₾", stack=True),
                color=alt.Color("კატეგორია:N", scale=alt.Scale(domain=cats, range=reports.CATEGORY_COLORS[:len(cats)]),
                                legend=alt.Legend(orient="bottom", title=None)),
                tooltip=["თვე", "კატეგორია", alt.Tooltip("₾:Q", format=",.2f")])
            totals = alt.Chart(long).transform_aggregate(სულ="sum(₾)", groupby=["თვე"]).mark_text(
                dy=-8, color="#3a1450", fontWeight="bold").encode(x="თვე:N", y="სულ:Q", text=alt.Text("სულ:Q", format=",.0f"))
            st.altair_chart((bars + totals).properties(height=330), width="stretch")

    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("#### 📌 სტატუსები")
        stt = df.groupby("სტატუსი")["შესყიდვა"].nunique().reindex(reports.STATUS_ORDER).dropna().reset_index()
        stt.columns = ["სტატუსი", "რაოდენობა"]
        donut = alt.Chart(stt).mark_arc(innerRadius=62, outerRadius=105).encode(
            theta="რაოდენობა:Q",
            color=alt.Color("სტატუსი:N", scale=alt.Scale(domain=reports.STATUS_ORDER, range=reports.STATUS_COLORS),
                            legend=alt.Legend(orient="right", title=None)),
            tooltip=["სტატუსი", "რაოდენობა"])
        st.altair_chart(donut.properties(height=250), width="stretch")
    with right, st.container(border=True):
        st.markdown("#### 🏪 ტოპ მაღაზიები")
        if not b.empty:
            shops = (b.assign(სულ=b["ჯამი ₾"] + b["მიტანა ₾"]).groupby("მაღაზია")["სულ"].sum()
                     .sort_values(ascending=False).head(6).reset_index())
            st.altair_chart(alt.Chart(shops).mark_bar(cornerRadiusEnd=4, color="#6b2a6e").encode(
                x=alt.X("სულ:Q", title="₾"), y=alt.Y("მაღაზია:N", sort="-x", title=None),
                tooltip=["მაღაზია", alt.Tooltip("სულ:Q", format=",.2f")]).properties(height=250),
                width="stretch")

    with st.container(border=True):
        st.markdown("#### 🏆 ყველაზე ხშირად შესყიდული პროდუქცია")
        if not b.empty:
            top = (b.groupby(["პროდუქტი", "კატეგორია"]).agg(**{"რაოდენობა": ("რაოდენობა", "sum"),
                                                              "შესყიდვები": ("შესყიდვა", "nunique"),
                                                              "დახარჯული ₾": ("ჯამი ₾", "sum")})
                   .sort_values("დახარჯული ₾", ascending=False).head(8).reset_index())
            st.dataframe(top, hide_index=True, width="stretch", column_config={
                "დახარჯული ₾": st.column_config.ProgressColumn(format="%.2f ₾", min_value=0,
                                                              max_value=float(top["დახარჯული ₾"].max()))})
    c1, c2 = st.columns(2)
    c1.download_button("⬇️ Excel ანგარიში (4 ფურცელი)", reports.to_excel(df), width="stretch",
                       file_name=f"tamara_report_{start}_{today}.xlsx", type="primary",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    c2.button("💬 ახალი მოთხოვნა", width="stretch", on_click=lambda: st.session_state.update(nav=PAGES[1]))


def page_history() -> None:
    hero("📊 ისტორია / ანგარიში", "ყველა შესყიდვა ცხრილად და სტატუსებით: ნებისმიერი პერიოდი, ფილტრები და Excel.")
    today = date.today()
    c1, c2, c3 = st.columns([2, 2, 3])
    start = c1.date_input("დან", today.replace(day=1) - timedelta(days=150))
    end = c2.date_input("მდე", today)
    with c3:
        demo_switch("demo-hist")
    df = report_df(start, end)
    if df.empty:
        st.info("ამ პერიოდში შესყიდვა არ ყოფილა.")
        return
    f1, f2, f3 = st.columns(3)
    stat = f1.multiselect("სტატუსი", [x for x in reports.STATUS_ORDER if x in set(df["სტატუსი"])])
    cat = f2.multiselect("კატეგორია", sorted(df["კატეგორია"].unique()))
    shop = f3.multiselect("მაღაზია", sorted(df["მაღაზია"].unique()))
    if stat:
        df = df[df["სტატუსი"].isin(stat)]
    if cat:
        df = df[df["კატეგორია"].isin(cat)]
    if shop:
        df = df[df["მაღაზია"].isin(shop)]
    k = reports.kpis(df)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("💰 დახარჯული", money(k["spent"]))
    m2.metric("🛒 შესყიდული", k["purchases"])
    m3.metric("📋 სულ მოთხოვნა", k["all_requests"])
    m4.metric("🧾 საშუალო ჩეკი", money(k["avg"]))
    st.dataframe(df, column_config=TABLE_CFG, hide_index=True, width="stretch", height=430)
    st.download_button("⬇️ Excel-ში ჩამოტვირთვა (4 ფურცელი: შესყიდვები, თვეები, სტატუსები, მაღაზიები)",
                       reports.to_excel(df), width="content", type="primary",
                       file_name=f"tamara_purchases_{start}_{end}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.markdown("#### 🌱 მდგრადობა (UN Global Compact, გარემო)")
    b = reports.spent(df)
    e1, e2, e3 = st.columns(3)
    e1.metric("ეკო-ნიშნიანი პროდუქტები", f"{int((b['🌱 ეკო-ნიშანი'] != '').sum())} / {len(b)}")
    e2.metric("მიტანები (შეკვეთები)", int((b["მიტანის CO₂ ≈ კგ"] > 0).sum()))
    e3.metric("მიტანის CO₂ (შეფასება)", f"≈ {b['მიტანის CO₂ ≈ კგ'].sum():g} კგ")
    st.caption(f"CO₂ შეფასებაა: ~{sus.CO2_PER_DELIVERY_KG:g} კგ ერთ მიტანაზე (≈10 კმ ქალაქში × 0.25 კგ/კმ). "
               "ეკო-ნიშანი იწერება მხოლოდ მაშინ, თუ პროდუქტის სახელში ან მახასიათებლებში ჩანს.")


# ================================================================== 5. settings
def save_company(data: dict) -> None:
    path = DATA_DIR / "companies" / "demo.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    audit.log(who(), "company.settings_changed", {"keys": sorted(data)})


def page_settings() -> None:
    hero("⚙️ პარამეტრები", "სანდო მაღაზიები, დასტურის წესები, ლიმიტები და კომპანიის მონაცემები.")
    tabs = st.tabs(["🏪 სანდო მაღაზიები", "🧭 დასტურის წესები", "🏢 კომპანია", "💳 გადახდა", "🧪 დემო"])
    raw = yaml.safe_load((DATA_DIR / "companies" / "demo.yaml").read_text(encoding="utf-8"))

    with tabs[0]:
        sups = catalog.get_suppliers(trusted_only=True)
        st.caption(f"სულ {len(sups)} სანდო მაღაზია. თამარა ფასებს მხოლოდ აქედან იღებს.")
        st.dataframe(pd.DataFrame([{
            "ID": s.id, "მაღაზია": s.name, "საიტი": s.website,
            "კატეგორიები": ", ".join(CATEGORY_KA.get(c, c) for c in s.categories),
            "მიტანა ₾": s.delivery_fee_gel, "უფასო მიტანა ₾-დან": s.free_delivery_from_gel, "დღე": s.delivery_days,
            "წყარო": "➕ ღია ძებნიდან" if s.source.value == "open_search" else "კომპანიის სია",
            "დაამატა": s.added_by, "როდის": s.added_at.astimezone().strftime("%Y-%m-%d %H:%M")} for s in sups]),
            column_config={"საიტი": st.column_config.LinkColumn("საიტი")}, hide_index=True, width="stretch")
        r1, r2 = st.columns([4, 1])
        gone = r1.selectbox("🗑 მაღაზიის ამოღება სანდო სიიდან", [None] + sups, key="rm-sup",
                            format_func=lambda x: "აირჩიეთ მაღაზია…" if x is None else f"{x.name} ({x.website})")
        r2.markdown("<div style='height:1.8rem'></div>", unsafe_allow_html=True)
        if r2.button("🗑 ამოღება", disabled=gone is None, width="stretch"):
            catalog.remove_trusted(gone.id, removed_by=who())
            st.session_state.pop("rm-sup", None)
            st.toast(f"🗑 {gone.name} ამოღებულია სანდო სიიდან (ჟურნალში ჩაიწერა).")
            st.rerun()
        st.subheader("🔎 კანდიდატები (ღია ძებნა: ჯერ არ არის სანდო, მათგან ყიდვა არ შეიძლება)")
        cands = [c for c in list_candidates() if c.get("saving_pct") is None or c["saving_pct"] <= 70]
        if not cands:
            st.caption("ახალი კანდიდატი არ არის.")
        for c in cands[:20]:
            col1, col2 = st.columns([5, 1])
            col1.markdown(f"**{c['domain']}**: [{c['title'][:90]}]({c['url']}) · {c['price_gel']:.2f} ₾"
                          + (f" · ~{c['saving_pct']:.0f}% იაფი" if c.get("saving_pct") else ""))
            if col2.button("➕ სანდო სიაში", key=f"cand-{c['id']}"):
                sup = catalog.add_trusted_from_candidate(c["id"], approved_by=who())
                st.success(f"✅ {sup.name} დაემატა სანდო სიაში (ჟურნალში ჩაიწერა).")
                st.rerun()
        st.subheader("📥 სანდო სიის იმპორტი (CSV)")
        up = st.file_uploader("suppliers.csv (სვეტები: docs/data_format.md)", type=["csv"])
        if up and st.button("ჩატვირთვა"):
            tmp = DATA_DIR / "suppliers_upload.csv"
            tmp.write_bytes(up.getvalue())
            try:
                n, _ = catalog.import_csv(tmp)
                tmp.replace(DATA_DIR / "suppliers.csv")
                audit.log(who(), "suppliers.imported", {"count": n})
                st.success(f"✅ ჩაიტვირთა {n} მაღაზია")
            except catalog.ImportError_ as e:
                st.error("❌ ფაილში შეცდომებია, არაფერი შეცვლილა:\n" + str(e))

    with tabs[1]:
        st.markdown("#### 👥 დამდასტურებლები")
        st.caption("აქ ჩამოწერეთ ადამიანები, ვისაც შეუძლია შესყიდვის დადასტურება. ერთი ხაზი = ერთი ადამიანი. "
                   "**კოდი**: შიდა მოკლე სახელი ლათინურად (მაგ. finance), ხელით შეცვლა არ სჭირდება. "
                   "**თანამდებობა / სახელი**: ის, რაც ღილაკზე და დასტურის ბარათზე ჩანს. "
                   "**Telegram chat id**: სად მივიდეს დასტურის მოთხოვნა. ადამიანი ბოტს წერს /myid, ბოტი ნომერს "
                   "უბრუნებს და ის აქ ჩაწერეთ. თუ ცარიელია, მოთხოვნა კომპანიის საერთო ჩატში მიდის. "
                   "ახალი ადამიანის დასამატებლად ცხრილის ბოლო ცარიელ ხაზზე დააჭირეთ.")
        apdf = pd.DataFrame(raw.get("approvers") or [], columns=["role", "name", "telegram_chat_id"]).fillna("")
        apdf = st.data_editor(apdf.rename(columns={"role": "კოდი (ლათინურად)", "name": "თანამდებობა / სახელი",
                                                   "telegram_chat_id": "Telegram chat id"}),
                              num_rows="dynamic", hide_index=True, width="stretch", key="approvers-ed")
        approvers = [{"role": str(r.iloc[0]).strip(), "name": str(r.iloc[1]).strip(),
                      "telegram_chat_id": str(r.iloc[2]).strip()} for _, r in apdf.iterrows()
                     if str(r.iloc[0]).strip() and str(r.iloc[1]).strip()]
        names = {x["role"]: x["name"] for x in approvers}
        roles = list(names)

        st.markdown("#### 💰 თანხის წესი")
        c1, c2 = st.columns([1, 2])
        cap_on = c1.toggle("თანხის ზღვარი ჩართულია", value=raw.get("auto_buy_max_gel") is not None,
                           help="გამორთეთ, თუ კომპანიას თანხის შეზღუდვა არ სურს")
        cap = c1.number_input("ამ თანხაზე მეტს დასტურის გარეშე არ იყიდის, ₾", 1.0, 1e6,
                              float(raw.get("auto_buy_max_gel") or 500), 50.0, disabled=not cap_on)
        over = c2.multiselect("ზღვარს ზემოთ ადასტურებენ (არჩევის რიგითობით)", roles,
                              default=[r for r in (raw.get("over_limit_chain") or []) if r in roles],
                              format_func=lambda r: names.get(r, r))
        if over:
            c2.caption("რიგი: " + " → ".join(f"{i + 1}. {names[r]}" for i, r in enumerate(over)))
        elif cap_on:
            c2.warning("აირჩიეთ, ვინ ადასტურებს ზღვარს ზემოთ (თორემ მენეჯერს გაეგზავნება).")

        st.markdown("#### 🧭 კატეგორიების დასტურის ჯაჭვი")
        st.caption("თითო კატეგორიისთვის აირჩიეთ დამდასტურებლები იმ რიგით, რომლითაც უნდა დაადასტურონ "
                   "(1 → 2 → 3 …). ცარიელი ჯაჭვი + ავტო-ლიმიტი = თამარა თვითონ ყიდულობს ამ თანხამდე.")
        chains, auto = raw.get("approval_chains", {}), raw.get("auto_buy_limit_gel", {}) or {}
        new_chains, new_auto = {}, {}
        for cat in Category:
            with st.container(border=True):
                c1, c2, c3 = st.columns([2, 5, 2])
                c1.markdown(f"**{CATEGORY_KA[cat]}**")
                cur = [x["role"] for x in chains.get(cat.value, []) if x["role"] in roles]
                sel = c2.multiselect("დამდასტურებლები (რიგით)", roles, default=cur, format_func=lambda r: names.get(r, r),
                                     key=f"ch-{cat.value}", label_visibility="collapsed",
                                     placeholder="დასტური არ სჭირდება")
                c2.caption(" → ".join(f"{i + 1}. {names[r]}" for i, r in enumerate(sel)) or "🤖 ავტომატური შესყიდვა ლიმიტამდე")
                new_chains[cat.value] = [{"step": i + 1, "role": r, "approver_name": names[r],
                                          "telegram_chat_id": next((x["telegram_chat_id"] for x in approvers
                                                                    if x["role"] == r), "")}
                                         for i, r in enumerate(sel)]
                val = c3.number_input("ავტო-ყიდვა ₾-მდე", 0.0, 100000.0, float(auto.get(cat.value, 0) or 0), 50.0,
                                      key=f"au-{cat.value}", disabled=bool(sel))
                if val and not sel:
                    new_auto[cat.value] = val
        st.markdown("#### 🚧 მკაცრი ლიმიტები (ამის გადაჭარბება დასტურითაც შეუძლებელია)")
        lim = raw.get("limits", {}) or {}
        l1, l2, l3, l4 = st.columns(4)
        mpp = l1.number_input("მაქს. ერთ შესყიდვაზე ₾", 0.0, 1e6, float(lim.get("max_per_purchase_gel") or 0), 100.0)
        mpd = l2.number_input("მაქს. დღეში ₾", 0.0, 1e6, float(lim.get("max_per_day_gel") or 0), 100.0)
        mcount = l3.number_input("მაქს. შესყიდვა დღეში", 0, 1000, int(lim.get("max_purchases_per_day") or 0))
        thr = l4.number_input("„მცირე სხვაობის“ ზღვარი %", 0.0, 50.0, float(raw.get("small_difference_pct", 5)))
        st.caption("0 = ლიმიტი გამორთულია. თაღლითობის კატეგორიები (სასაჩუქრე ბარათები, კრიპტო, გადარიცხვები, "
                   "აზარტი) ყოველთვის დაბლოკილია და ამის გამორთვა შეუძლებელია.")
        if st.button("💾 წესების შენახვა", type="primary"):
            raw["approvers"] = approvers
            raw["approval_chains"] = new_chains
            raw["auto_buy_limit_gel"] = new_auto
            raw["auto_buy_max_gel"] = cap if cap_on else None
            raw["over_limit_chain"] = over
            raw["limits"] = {k: v for k, v in {"max_per_purchase_gel": mpp, "max_per_day_gel": mpd,
                                               "max_purchases_per_day": mcount}.items() if v}
            raw["small_difference_pct"] = thr
            save_company(raw)
            st.success("✅ შენახულია (ჟურნალში ჩაიწერა). ახალი წესები მომდევნო შესყიდვიდან მოქმედებს. "
                       "პლატფორმაზეც და Telegram-შიც.")

    with tabs[2]:
        lg = raw.get("legal", {})
        st.caption("ეს მონაცემები ყველა შეკვეთას მიჰყვება: მაღაზია ანგარიშ-ფაქტურას და ზედნადებს ამ ს/კ-ზე წერს.")
        fields = {"legal_name": "იურიდიული სახელი", "identification_code": "საიდენტიფიკაციო კოდი (ს/კ)",
                  "legal_address": "იურიდიული მისამართი", "delivery_address": "მიტანის მისამართი",
                  "contact_person": "საკონტაქტო პირი", "phone": "ტელეფონი", "email": "ელფოსტა"}
        new = {k: st.text_input(lbl, str(lg.get(k, ""))) for k, lbl in fields.items()}
        new["vat_payer"] = st.checkbox("დღგ-ს გადამხდელი", bool(lg.get("vat_payer", True)))
        st.markdown("**კომპანიის სტანდარტები** („✨ სტანდარტით“ ღილაკისთვის)")
        st.caption("როცა თანამშრომელი „✨ სტანდარტით“ აჭერს, თამარა ამ სიიდან იღებს სახეობას. "
                   "დაამატეთ ან წაშალეთ ნებისმიერი ნივთი; ცვლილება მაშინვე ინახება.")
        defaults = dict(raw.get("defaults") or {})
        for k, v in list(defaults.items()):
            d1, d2, d3 = st.columns([2, 4, 1])
            d1.markdown(f"**{k}**")
            d2.markdown(v)
            if d3.button("🗑", key=f"std-del-{k}", help="წაშლა"):
                defaults.pop(k)
                raw["defaults"] = defaults
                save_company(raw)
                st.rerun()
        a1, a2, a3 = st.columns([2, 4, 1])
        new_item = a1.text_input("ნივთი", key="std-new-item", placeholder="მაგ.: კალამი")
        new_std = a2.text_input("სტანდარტი", key="std-new-val", placeholder="მაგ.: ლურჯი, ბურთულიანი, 0.7 მმ")
        a3.markdown("<div style='height:1.8rem'></div>", unsafe_allow_html=True)
        if a3.button("➕ დამატება", disabled=not (new_item.strip() and new_std.strip()), width="stretch"):
            defaults[new_item.strip()] = new_std.strip()
            raw["defaults"] = defaults
            save_company(raw)
            for k in ("std-new-item", "std-new-val"):
                st.session_state.pop(k, None)
            st.rerun()
        st.markdown("**🌱 მდგრადობა (UN Global Compact, გარემოსდაცვითი პრინციპები 7–9)**")
        green = st.toggle("თანაბარ ფასზე უპირატესობა მიეცეს ეკო-ნიშნიან პროდუქტს და ნაკლებ მიტანას",
                          value=bool(raw.get("prefer_sustainable")), key="prefer-sus")
        st.caption("ფასი ყოველთვის მთავარია: თამარა მდგრადობისთვის ძვირს არ აირჩევს. თუ მდგრადი ვარიანტი ცოტათი "
                   "ძვირია (კომპანიის ზღვრის ფარგლებში), ის შენიშვნად ჩანს 🌱. ყოველ ვარიანტს აქვს მიტანების რაოდენობა "
                   "და CO₂-ის შეფასება; ისტორიაში კი ESG ანგარიში.")
        if st.button("💾 შენახვა", key="save-legal", type="primary"):
            raw["prefer_sustainable"] = bool(green)
            raw["legal"] = new
            raw["defaults"] = defaults
            save_company(raw)
            st.success("✅ შენახულია")

    with tabs[3]:
        v = flitt.vault()
        st.markdown("**Flitt (TBC-ის შვილობილი): რეალური sandbox, სატესტო მერჩანტი 1549901.** "
                    "კომპანიის ადმინი ერთხელ ინახავს სატესტო ბარათს Flitt-ის გვერდზე; ბარათის ტოკენი ინახება მხოლოდ "
                    "გადახდის სერვისში და თამარა მას ვერასოდეს ხედავს. შემდეგ თამარა იხდის თვითონ, მხოლოდ ხელმოწერილი "
                    "Cart Mandate-ით.")
        if v.get("rectoken"):
            st.success(f"✅ ბარათი მიბმულია: {v.get('masked_card')}")
        else:
            st.warning("ბარათი ჯერ არ არის მიბმული, ამიტომ ახლა გადახდა MOCK TBC რეჟიმშია.")
        c1, c2 = st.columns(2)
        if c1.button("1️⃣ ბარათის მიბმის ბმული"):
            try:
                st.session_state["onb_url"] = flitt.start_card_onboarding()
            except Exception as e:
                st.error(f"Flitt-მა არ უპასუხა: {type(e).__name__}")
        if st.session_state.get("onb_url"):
            st.link_button("💳 გახსენი Flitt-ის გვერდი", st.session_state["onb_url"])
            st.caption("სატესტო ბარათი: 4444 5555 1111 6666, ნებისმიერი ვადა და CVV. 1 ₾ სატესტო გადახდა (sandbox).")
        if c2.button("2️⃣ შევამოწმო მიბმა"):
            r = flitt.finish_card_onboarding()
            st.success(f"✅ მიბმულია: {r.get('masked_card')}") if r.get("ok") else st.info(
                f"ჯერ არ დასრულებულა ({r.get('order_status') or '—'})")

    with tabs[4]:
        st.caption("შეცდომის სცენარები დემოსთვის. ერთჯერადია (მომდევნო შესყიდვაზე მოქმედებს).")
        modes = control.demo_modes()
        for name, label in (("decline_next", "❌ მომდევნო გადახდა უარყოფილი იყოს (ბარათი გაუქმებულია)"),
                            ("price_change_next", "🔄 მომდევნო შესყიდვამდე ფასი შეიცვალოს")):
            st.session_state[f"dm-{name}"] = bool(modes.get(name))
            st.toggle(label, key=f"dm-{name}",
                      on_change=lambda n=name: control.set_demo_mode(n, bool(st.session_state[f"dm-{n}"])))
        st.caption(f"მიწოდების დადასტურების ვადა: {raw.get('delivery_confirm_timeout')} წამი (დემოსთვის მოკლე).")


# ================================================================== 6. security
def page_security() -> None:
    hero("🛡️ უსაფრთხოება", "ფაიერვოლი, ხელმოწერილი მანდატები და ლიმიტები: აგენტი ვერასოდეს გადავა ნებადართულს.")
    stats = firewall.stats()
    c1, c2, c3 = st.columns(3)
    c1.metric("დაბლოკილი შეთავაზებები", stats["blocked"])
    c2.metric("დაბლოკილი გადახდები (მანდატი არასწორი)",
              sum(1 for e in audit.events() if e["action"] == "payment.rejected"))
    c3.metric("შეჩერებული შესყიდვები (წესი/ლიმიტი)",
              sum(1 for p in control.all_purchases() if p.status == "BLOCKED"))
    st.markdown("""
**როგორ იცავს თამარა კომპანიას**
- 🧱 **აგენტის ფაიერვოლი:** მაღაზიის ყველა ტექსტი „არასანდო მონაცემია“. წესები (ქართ./ინგლ. ბრძანებები, ფარული
  სიმბოლოები, base64, უცნაური ფასი) + მსუბუქი LLM-კლასიფიკატორი. საეჭვო პროდუქტი კარანტინშია და მისი ყიდვა შეუძლებელია.
- 🔏 **ციფრული ნებართვა (მანდატი):** თამარას ბარათი ხელში არ უჭირავს. გადახდა სრულდება მხოლოდ მაშინ, როცა დამოუკიდებელი კონტროლის სერვისი შესყიდვას ციფრულად ხელს მოაწერს (Ed25519), ყველა წესისა და დასტურის შემოწმების შემდეგ.
- 🧮 **აგენტის მოქმედებების შემოწმება:** კატეგორია, თანხა, მაღაზია და რაოდენობა მოწმდება მანდატთან და ლიმიტებთან.
- 🔄 **ფასის ხელახალი შემოწმება** გადახდამდე; ცვლილება → გადახდა ჩერდება, ახალი დასტური.
- ♻️ **ორმაგი ჩამოჭრისგან დაცვა:** ერთი შეკვეთა ორჯერ ვერ გადაიხდება; შეცდომისას მაქსიმუმ 1 განმეორებითი ცდა.
- ⛓️ **ჟურნალი** ჰეშ-ჯაჭვითაა დაცული და Solana Devnet-ზე „ფიქსირდება“.""")
    if stats["events"]:
        st.subheader("დაბლოკილი შეთავაზებები")
        st.dataframe(pd.DataFrame([{"დრო": e["ts"], "პროდუქტი": e["product_id"], "მაღაზია": e["supplier_id"],
                                    "ვერდიქტი": e["verdict"], "მიზეზი": e["note"], "ორიგინალი ტექსტი": e["original"]}
                                   for e in stats["events"]]), hide_index=True, width="stretch")


# ================================================================== 7. audit log
def page_audit() -> None:
    hero("📜 ჟურნალი", "ყოველი ქმედება ჰეშ-ჯაჭვში და Solana Devnet-ზე ინახება, ამიტომ გაყალბება მაშინვე ჩანს.")
    c1, c2 = st.columns(2)
    if c1.button("🔍 ჯაჭვის შემოწმება"):
        v = audit.verify()
        if v.get("ok"):
            st.success(f"✅ ჟურნალი ხელუხლებელია: {v['count']} ჩანაწერი, ბოლო ჰეში {str(v.get('head'))[:16]}…")
        else:
            st.error(f"❌ ჟურნალი შეცვლილია! ჯაჭვი გაწყდა ჩანაწერზე №{v.get('broken_at')}")
    if c2.button("⛓️ ჟურნალის ჰეშის დაფიქსირება Solana Devnet-ზე"):
        with st.spinner("ვაგზავნი Devnet-ზე…"):
            try:
                sig = __import__("control.solana_anchor", fromlist=["x"]).anchor_audit_head()
            except Exception as e:
                sig, err = None, type(e).__name__
            else:
                err = "ჟურნალი ცარიელია ან დაზიანებულია"
        if sig:
            audit.log("control", "audit.anchored", {"solana_signature": sig})
            st.success("✅ დაფიქსირდა")
            st.markdown(f"[Solana Explorer-ში ნახვა](https://explorer.solana.com/tx/{sig}?cluster=devnet)")
        else:
            st.error(f"ვერ მოხერხდა: {err}")
    anchors = [(p.id, p.solana_signature) for p in control.all_purchases() if p.solana_signature]
    anchors += [(f"ჟურნალი #{e['seq']}", json.loads(e["payload_json"]).get("solana_signature"))
                for e in audit.events() if e["action"] == "audit.anchored"]
    if anchors:
        st.subheader("⛓️ Solana Devnet დადასტურებები")
        for name, sig in anchors[:20]:
            if sig:
                st.markdown(f"- {name}: [explorer](https://explorer.solana.com/tx/{sig}?cluster=devnet) `{sig[:20]}…`")
    ev = audit.events(limit=500)
    order_to_purchase = {o.id: p.id for p in control.all_purchases() for o in p.orders}
    actions = sorted({e["action"] for e in ev}, key=lambda a: ACTION_KA.get(a, a))
    pick = st.multiselect("ფილტრი", actions, format_func=lambda a: ACTION_KA.get(a, a))
    rows = []
    for e in ev:
        if pick and e["action"] not in pick:
            continue
        d = json.loads(e["payload_json"] or "{}")
        pid = d.get("purchase_id") or order_to_purchase.get(d.get("order_id", ""), "")
        sig = d.get("signature") or d.get("solana_signature")
        rows.append({"№": e["seq"], "დრო": pd.to_datetime(e["ts"]).tz_convert("Asia/Tbilisi").strftime("%d.%m %H:%M:%S"),
                     "ვინ": ACTOR_KA.get(e["actor"], e["actor"]), "რა მოხდა": ACTION_KA.get(e["action"], e["action"]),
                     "დეტალები": describe_event(e["action"], d), "შესყიდვა": pid,
                     "ბმული": f"https://explorer.solana.com/tx/{sig}?cluster=devnet" if sig else None,
                     "ჰეში": e["hash"][:12] + "…"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=520, column_config={
        "დეტალები": st.column_config.TextColumn(width="large"),
        "ბმული": st.column_config.LinkColumn("ბმული", display_text="⛓️ Solana")})
    ids = sorted({r["შესყიდვა"] for r in rows if r["შესყიდვა"]}, reverse=True)
    if ids:
        g1, g2 = st.columns([4, 1])
        target = g1.selectbox("📦 შესყიდვის გახსნა (ყველა დეტალი, დოკუმენტები, ბმულები)", ids)
        g2.markdown("<div style='height:1.8rem'></div>", unsafe_allow_html=True)
        g2.button("გახსნა →", width="stretch",
                  on_click=lambda: st.session_state.update(nav=PAGES[3], open_purchase=target))


ACTOR_KA = {"tamara": "🤖 თამარა", "control": "🧭 კონტროლი", "payments": "💳 გადახდა", "flitt": "🏦 Flitt (TBC)",
            "dashboard": "🖥 პლატფორმა", "firewall": "🛡️ ფაიერვოლი", "gateway": "🛡️ ფაიერვოლი"}
ACTION_KA = {
    "basket.chosen": "🛒 ვარიანტი აირჩიეს", "purchase.auto_approved": "🤖 თამარამ თვითონ დაადასტურა (ლიმიტის ფარგლებში)",
    "approval.requested": "⏳ დასტური მოითხოვა", "approval.approved": "✅ დაადასტურა", "approval.rejected": "❌ უარყო",
    "revalidation.ok": "🔄 ფასი ხელახლა შემოწმდა", "revalidation.failed": "⚠️ ფასი შეიცვალა",
    "cart_mandate.issued": "🔏 გადახდის ნებართვა (მანდატი) ხელმოწერილია", "solana.anchored": "⛓️ Solana-ზე დაფიქსირდა",
    "payment.paid": "💳 გადახდილია", "payment.declined": "❌ გადახდა უარყოფილია", "payment.failed": "⚠️ გადახდის შეცდომა",
    "payment.callback": "🔔 ბანკის შეტყობინება მიღებულია", "payment.callback_rejected": "🚫 ყალბი ბანკის შეტყობინება უარყოფილია",
    "invoice.issued": "🧾 ანგარიშ-ფაქტურა და ზედნადები", "delivery.confirmed": "📦 მიღება დადასტურდა",
    "delivery.overdue": "⏰ მიწოდება დაგვიანდა", "refund.ok": "↩️ თანხა დაბრუნდა", "refund.failed": "⚠️ დაბრუნება ვერ მოხერხდა",
    "product.quarantined": "🛡️ საეჭვო პროდუქტი დაიბლოკა", "dispute.package_created": "⚖️ დავის პაკეტი შეიქმნა",
    "dispute.sent": "📨 დავის პაკეტი გაეგზავნა მაღაზიას",
    "supplier.trusted_added": "➕ მაღაზია დაემატა სანდო სიაში", "supplier.trusted_removed": "🗑 მაღაზია ამოიღეს სანდო სიიდან",
    "suppliers.imported": "📥 სანდო სია ჩაიტვირთა", "company.settings_changed": "⚙️ პარამეტრები შეიცვალა",
    "audit.anchored": "⛓️ ჟურნალი დაფიქსირდა Solana-ზე", "agent.error": "⚠️ ტექნიკური შეფერხება",
}
ROLE_KA = {"office_manager": "ოფის-მენეჯერი", "manager": "მენეჯერი", "finance": "ფინანსური დირექტორი",
           "accountant": "ბუღალტერი", "director": "დირექტორი", "procurement": "შესყიდვების მენეჯერი"}


def describe_event(action: str, d: dict) -> str:
    """Audit payload -> one plain Georgian sentence (the raw JSON stays hash-protected in the database)."""
    where = {"telegram": "Telegram-იდან", "dashboard": "პლატფორმიდან"}
    parts = []
    if d.get("role"):
        parts.append(ROLE_KA.get(d["role"], d["role"]))
    if d.get("channel"):
        parts.append(where.get(d["channel"], d["channel"]))
    if d.get("steps"):
        parts.append("ვინ: " + " → ".join(ROLE_KA.get(x, x) for x in d["steps"]))
    for k, label in (("total", "ჯამი"), ("amount_gel", "თანხა")):
        if d.get(k) is not None:
            parts.append(f"{label} {float(d[k]):.2f} ₾")
    if d.get("provider"):
        parts.append(d["provider"])
    if d.get("invoice"):
        parts.append(f"ფაქტურა {d['invoice']}, ზედნადები {d.get('waybill', '')}")
    elif d.get("waybill"):
        parts.append(f"ზედნადები {d['waybill']}")
    if d.get("order_id"):
        parts.append(f"შეკვეთა {d['order_id']}")
    if d.get("mandate_id"):
        parts.append(f"მანდატი {d['mandate_id']}")
    if d.get("reason"):
        parts.append(str(d["reason"])[:120])
    if d.get("domain") or d.get("name"):
        parts.append(d.get("name") or d["domain"])
    if d.get("dispute_id"):
        parts.append(f"{d['dispute_id']}, ფოტო: {d.get('photos', 0)}")
    if d.get("keys"):
        parts.append("შეიცვალა: " + ", ".join(d["keys"][:6]) + ("…" if len(d["keys"]) > 6 else ""))
    if action == "payment.callback_rejected":
        parts.append("ხელმოწერა არასწორია")
    return " · ".join(parts)


{PAGES[0]: page_home, PAGES[1]: page_request, PAGES[2]: page_approvals, PAGES[3]: page_orders,
 PAGES[4]: page_history, PAGES[5]: page_settings, PAGES[6]: page_security, PAGES[7]: page_audit}[page]()
