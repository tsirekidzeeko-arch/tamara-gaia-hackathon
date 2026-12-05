"""Telegram channel for Tamara (@tamara_gaia1_bot).

- Only allowed chats can talk to Tamara (TELEGRAM_CHAT_ID + TELEGRAM_ALLOWED_CHAT_IDS in .env);
  anyone else gets their chat id so the admin can allow them. Protects the Gemini budget.
- One active request (session) per chat; /new starts a fresh one.
- Tamara's work (search ~2 min) runs in a worker thread; progress messages arrive immediately.
- Buttons (clarification answers, choosing an alternative, adding a candidate) are inline keyboards.
Run: uv run python -m control.telegram_bot
"""
from __future__ import annotations

import asyncio
import re
import logging
from collections import defaultdict

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, Update
from telegram.constants import ChatAction
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from agent import session as store
from agent.session import Reply, Session
from agent.tamara import Tamara
from control import purchase as control
from shared import audit, config

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tamara.telegram")

MAX_TEXT = 3900
LOGO = config.ROOT / "dashboard" / "assets" / "logo.png"
SLOGAN = "👑 Tamara — Buys smart. Pays safe."
WELCOME = ("გამარჯობა! მე ვარ თამარა 🙋‍♀️ — თქვენი კომპანიის შესყიდვების ასისტენტი.\n"
           "მომწერეთ, რა გჭირდებათ, მაგალითად: საკანცელარიო, საკვები და სასმელი, ტექნიკა და ა.შ.\n"
           "მოვძებნი ყველა სანდო მაღაზიაში, შევადარებ ფასებს მიტანის ჩათვლით და 3 ვარიანტს შემოგთავაზებთ.\n"
           "ახალი მოთხოვნისთვის: /new")


def allowed_chats() -> set[str]:
    ids = {config.get("TELEGRAM_CHAT_ID") or ""}
    try:                                                # every configured approver may use the bot
        from gateway.catalog import load_company
        ids |= {a.telegram_chat_id or "" for a in load_company().approvers}
    except Exception:
        pass
    ids |= {x.strip() for x in (config.get("TELEGRAM_ALLOWED_CHAT_IDS") or "").split(",")}
    return {x for x in ids if x}


def chunks(text: str, size: int = MAX_TEXT) -> list[str]:
    """Split long text on line breaks (Telegram limit 4096)."""
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > size:
            out.append(line[:size])
            line = line[size:]
        if len(cur) + len(line) + 1 > size:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out or [""]


def platform_url() -> str:
    """Public platform link: PLATFORM_URL in .env, else the current Cloudflare tunnel (run.sh)."""
    url = config.get("PLATFORM_URL") or ""
    if not url:
        try:
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", (config.ROOT / "logs" / "tunnel.log").read_text())
            url = m.group(0) if m else ""
        except OSError:
            url = ""
    return url if url.startswith("https://") else ""


def messages_for(reply: Reply) -> list[str]:
    """Every message to send, in order. Results come as separate messages (summary, each option, decision);
    each is split on line breaks under Telegram's 4096 limit — nothing is cut."""
    out = []
    for part in (reply.parts or [reply.text]):
        out.extend(c for c in chunks(part) if c.strip())
    return out or [reply.text or "…"]


def keyboard(reply: Reply, link: str = "") -> InlineKeyboardMarkup | None:
    rows = []
    for row in reply.buttons:
        for i in range(0, len(row), 2):                 # max 2 buttons per row: readable on phones
            rows.append([InlineKeyboardButton(b.label, callback_data=b.data[:64]) for b in row[i:i + 2]])
    if link and reply.kind == "alternatives":
        rows.append([InlineKeyboardButton("🖥 პლატფორმაზე გახსნა", url=link)])
    return InlineKeyboardMarkup(rows) if rows else None


class Bot:
    def __init__(self, tamara: Tamara | None = None):
        self.tamara = tamara or Tamara()
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.active: dict[str, str] = {}               # chat id -> session id

    # ------------------------------------------------------------ sessions
    def session_for(self, chat: str, name: str, new: bool = False) -> Session:
        sid = self.active.get(chat)
        s = None if new or not sid else store.load(sid)
        if s is None or s.state == "chosen":
            s = Session(channel="telegram", requester=name, chat=chat)
            self.active[chat] = s.id
        return s

    # ------------------------------------------------------------ sending
    async def send(self, ctx: ContextTypes.DEFAULT_TYPE, chat: str, reply: Reply) -> None:
        chat = reply.to or chat
        if chat == "dashboard":                         # a purchase started on the platform -> company chat
            chat = config.get("TELEGRAM_CHAT_ID") or ""
            if not chat:
                return
        msgs = messages_for(reply)
        if reply.parts and len(reply.parts) > 1:         # summary first, then the photos, then each option
            first = [c for c in chunks(reply.parts[0]) if c.strip()]
            for c in first:
                await ctx.bot.send_message(chat, c, disable_web_page_preview=True)
            msgs = msgs[len(first):]
        if reply.photos:
            media = [InputMediaPhoto(url, caption=cap[:1000]) for url, cap in reply.photos[:10]]
            try:
                await ctx.bot.send_media_group(chat, media)
            except Exception as e:                      # a shop image that Telegram can't fetch
                log.warning("photos failed: %s", e)
                for url, cap in reply.photos[:10]:
                    try:
                        await ctx.bot.send_photo(chat, url, caption=cap[:1000])
                    except Exception:
                        pass
        link = platform_url()
        for i, part in enumerate(msgs):
            last = i == len(msgs) - 1
            await ctx.bot.send_message(chat, part, reply_markup=keyboard(reply, link) if last else None,
                                       disable_web_page_preview=True)
        if reply.document:
            try:
                with open(reply.document, "rb") as f:
                    await ctx.bot.send_document(chat, f, caption="📄 ანგარიშ-ფაქტურა + ზედნადები (rs.ge ფორმატი, MOCK)")
            except Exception as e:
                log.warning("document failed: %s", e)

    def notifier(self, ctx, chat: str, loop: asyncio.AbstractEventLoop):
        def notify(r: Reply) -> None:                   # called from the worker thread
            asyncio.run_coroutine_threadsafe(self.send(ctx, chat, r), loop).result(timeout=30)
        return notify

    async def keep_typing(self, ctx, chat: str, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await ctx.bot.send_chat_action(chat, ChatAction.TYPING)
            except Exception:
                pass
            try:
                await asyncio.wait_for(stop.wait(), timeout=4.5)
            except asyncio.TimeoutError:
                pass

    async def work(self, ctx, chat: str, fn, *args) -> None:
        loop = asyncio.get_running_loop()
        stop = asyncio.Event()
        typing = asyncio.create_task(self.keep_typing(ctx, chat, stop))
        try:
            replies = await asyncio.to_thread(fn, *args, self.notifier(ctx, chat, loop))
        except Exception as e:
            log.exception("agent error")
            audit.log("tamara", "agent.error", {"chat": chat, "error": f"{type(e).__name__}"})
            replies = [Reply("ბოდიში, ტექნიკური შეფერხებაა 🙏 გთხოვთ, ცოტა ხანში სცადოთ ან /new დააჭიროთ.")]
        finally:
            stop.set()
            await typing
        for r in replies:
            await self.send(ctx, chat, r)

    # ------------------------------------------------------------ handlers
    async def guard(self, update: Update, ctx) -> str | None:
        chat = str(update.effective_chat.id)
        if chat in allowed_chats():
            return chat
        await ctx.bot.send_message(chat, "გამარჯობა! ამ ბოტზე წვდომა მხოლოდ კომპანიის თანამშრომლებს აქვთ.\n"
                                         f"თქვენი ნომერი (chat id): {chat}\nგადაუგზავნეთ ადმინისტრატორს, რომ დაგამატოთ 🙏")
        return None

    async def on_start(self, update: Update, ctx) -> None:
        chat = await self.guard(update, ctx)
        if chat:
            self.active.pop(chat, None)
            try:
                with open(LOGO, "rb") as f:
                    await ctx.bot.send_photo(chat, f, caption=SLOGAN)
            except Exception:
                pass
            await ctx.bot.send_message(chat, WELCOME)

    async def on_myid(self, update: Update, ctx) -> None:
        chat = str(update.effective_chat.id)
        await ctx.bot.send_message(chat, f"თქვენი Telegram chat id: {chat}\nგადაუგზავნეთ ადმინისტრატორს — "
                                         f"პლატფორმაზე (⚙️ პარამეტრები → 🧭 დასტურის წესები) დაგამატებთ დამდასტურებლად.")

    async def on_rules(self, update: Update, ctx) -> None:
        chat = await self.guard(update, ctx)
        if not chat:
            return
        from gateway.catalog import load_company
        from shared.schemas import CATEGORY_KA
        c = load_company()
        lines = ["🧭 კომპანიის დასტურის წესები:"]
        for cat in c.categories_enabled:
            chain = c.chain_for(cat)
            auto = c.auto_buy_limit_gel.get(cat)
            lines.append(f"• {CATEGORY_KA[cat]}: " + (" → ".join(f"{i + 1}. {c.approver(s.role).name if c.approver(s.role) else s.approver_name}"
                                                             for i, s in enumerate(chain)) if chain else
                                                    (f"🤖 თამარა თვითონ ყიდულობს {auto:.0f} ₾-მდე" if auto else "დასტური სჭირდება")))
        if c.auto_buy_max_gel:
            over = " → ".join((c.approver(r).name if c.approver(r) else r) for r in c.over_limit_chain)
            lines.append(f"\n💰 {c.auto_buy_max_gel:.0f} ₾-ზე მეტი → დასტური: {over}")
        lines.append("\nწესებს ცვლის ადმინისტრატორი პლატფორმაზე.")
        await ctx.bot.send_message(chat, "\n".join(lines))

    async def on_new(self, update: Update, ctx) -> None:
        chat = await self.guard(update, ctx)
        if chat:
            self.active.pop(chat, None)
            await ctx.bot.send_message(chat, "კარგი, ახალი მოთხოვნა 🙂 მომწერეთ, რა გჭირდებათ.")

    async def on_text(self, update: Update, ctx) -> None:
        chat = await self.guard(update, ctx)
        if not chat:
            return
        name = update.effective_user.full_name if update.effective_user else "თანამშრომელი"
        text = update.message.text or ""
        async with self.locks[chat]:
            s = self.session_for(chat, name)
            await self.work(ctx, chat, self.tamara.handle_text, s, text)

    async def on_button(self, update: Update, ctx) -> None:
        q = update.callback_query
        chat = str(q.message.chat.id)
        if chat not in allowed_chats():
            await q.answer("წვდომა არ გაქვთ")
            return
        await q.answer("✔︎")
        if q.data == "noop":
            return
        if q.data.startswith(("ans:", "man:")):         # the card shows the chosen answer, buttons disappear
            try:
                label = next(b.text for row in q.message.reply_markup.inline_keyboard for b in row
                             if b.callback_data == q.data)
                mark = "✍️ ველოდები თქვენს პასუხს…" if q.data.startswith("man:") else f"✅ {label}"
                await q.edit_message_text(f"{q.message.text}\n{mark}", reply_markup=None)
            except Exception:
                pass
        kind, _, rest = q.data.partition(":")
        if kind in ("appr", "dlv", "wait", "refund"):     # control-service actions (not the agent)
            who = update.effective_user.full_name if update.effective_user else "user"
            try:
                await q.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass
            parts = rest.split(":")
            if kind == "appr":
                pur = control.load(parts[0])
                step = pur.steps[int(parts[1])] if pur and int(parts[1]) < len(pur.steps) else None
                if step and step.telegram_chat_id and step.telegram_chat_id != chat:
                    await ctx.bot.send_message(chat, f"🔒 ეს დასტური ეკუთვნის: {step.approver_name}. "
                                                     f"თქვენ ამ ნაბიჯის დადასტურება არ შეგიძლიათ.")
                    return
                fn, args = control.decide, (parts[0], int(parts[1]), parts[2] == "y", who, "telegram")
            elif kind == "dlv":
                fn, args = control.confirm_delivery, (parts[0], parts[1], who)
            elif kind == "wait":
                fn, args = control.wait_more, (parts[0], parts[1], who)
            else:
                fn, args = control.refund, (parts[0], parts[1], who)
            async with self.locks[chat]:
                if kind == "appr":
                    await self.work(ctx, chat, fn, *args)
                else:
                    for r in await asyncio.to_thread(fn, *args):
                        await self.send(ctx, chat, r)
            return
        async with self.locks[chat]:
            sid = self.active.get(chat)
            s = store.load(sid) if sid else None
            if s is None:
                await ctx.bot.send_message(chat, "ეს ღილაკი ძველ მოთხოვნას ეკუთვნის. მომწერეთ ახალი მოთხოვნა 🙏")
                return
            await self.work(ctx, chat, self.tamara.handle_button, s, q.data)


def main() -> None:
    token = config.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN არ არის .env-ში")
    bot = Bot()
    app = Application.builder().token(token).concurrent_updates(True).build()
    app.add_handler(CommandHandler("start", bot.on_start))
    app.add_handler(CommandHandler("new", bot.on_new))
    app.add_handler(CommandHandler("myid", bot.on_myid))
    app.add_handler(CommandHandler("rules", bot.on_rules))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.on_text))
    app.add_handler(CallbackQueryHandler(bot.on_button))
    async def watch_deliveries(app_: Application) -> None:
        async def loop() -> None:
            while True:
                await asyncio.sleep(15)
                try:
                    for r in await asyncio.to_thread(control.overdue):
                        target = r.to if r.to and r.to != "dashboard" else config.get("TELEGRAM_CHAT_ID")
                        if target:
                            await app_.bot.send_message(target, r.text, reply_markup=keyboard(r))
                except Exception:
                    log.exception("overdue check failed")
        try:                                         # bot profile texts (the avatar is set in @BotFather)
            await app_.bot.set_my_short_description("👑 Tamara — Buys smart. Pays safe. შესყიდვების AI აგენტი.")
            await app_.bot.set_my_description(
                "👑 Tamara — Buys smart. Pays safe.\n\n"
                "მომწერეთ, რა სჭირდება ოფისს — მოვძებნი სანდო ქართულ მაღაზიებში, შევადარებ ფასებს მიტანის ჩათვლით "
                "და კომპანიის წესების მიხედვით თვითონ ვიყიდი (sandbox).")
        except Exception:
            log.warning("could not set bot description")
        app_.create_task(loop())

    app.post_init = watch_deliveries
    print("✅ თამარა Telegram-ში ჩართულია (@tamara_gaia1_bot). გაჩერება: Ctrl+C")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
