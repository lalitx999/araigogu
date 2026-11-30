"""Import the old PHP site's data from its phpMyAdmin dump (MariaDB, `SET time_zone = "+00:00"`).

Run once with `manage.py import_legacy <dump.sql>` (see the command for options). Everything happens in one
transaction: either the whole import lands or nothing does. A LegacyImport row records the run, and a second
run refuses to start, so nothing is imported twice.

Users whose e-mail already exists here keep their new account; their old chats and posts are attached to it.
Imported accounts count as verified (they used the old site) and keep their old passwords (accounts/hashers.py).
Nobody is notified or e-mailed.
"""
import ipaddress
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime

from django.contrib.auth.hashers import make_password
from django.db import transaction

from chat.languages import DIFFICULTIES, JP_LEVELS, LANGUAGE_NAMES
from chat.models import ChatSession, Message
from community.models import Bookmark, Comment, Follow, Like, Post, Repost

from .archetypes import ARCHETYPE_CHOICES
from .models import ConsentLog, LegacyImport, User

BATCH = 500
DIFFICULTY_MAP = {"elementary": "beginner", "intermedia": "intermediate", "intermediate": "intermediate"}
ARCHETYPE_CODES = {code for code, _ in ARCHETYPE_CHOICES}
_ESCAPES = {"0": "\0", "b": "\b", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a"}


# --- reading the dump ---------------------------------------------------------------------------------

def _parse_values(text: str, i: int):
    """Parse `(v, v, ...), (...);` starting at text[i]; yields tuples, returns the index after the ';'."""
    n = len(text)
    rows = []
    while i < n:
        c = text[i]
        if c == ";":
            return rows, i + 1
        if c != "(":
            i += 1
            continue
        i += 1
        row, token, quoted, was_quoted = [], [], False, False
        while i < n:
            c = text[i]
            if quoted:
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    token.append(_ESCAPES.get(nxt, nxt))
                    i += 2
                    continue
                if c == "'":
                    if i + 1 < n and text[i + 1] == "'":  # '' inside a string
                        token.append("'")
                        i += 2
                        continue
                    quoted = False
                else:
                    token.append(c)
            elif c == "'":
                quoted = was_quoted = True
            elif c in ",)":
                raw = "".join(token)
                if not was_quoted:
                    raw = raw.strip()
                    raw = None if raw.upper() == "NULL" else raw
                row.append(raw)
                token, was_quoted = [], False
                if c == ")":
                    i += 1
                    break
            elif not c.isspace() or token:
                token.append(c)
            i += 1
        rows.append(row)
    return rows, i


def read_dump(path) -> dict[str, list[dict]]:
    """{table: [row dict, ...]} for every INSERT in the dump."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    tables: dict[str, list[dict]] = {}
    marker = "INSERT INTO `"
    i = text.find(marker)
    while i != -1:
        name_end = text.index("`", i + len(marker))
        table = text[i + len(marker):name_end]
        cols_start = text.index("(", name_end)
        cols_end = text.index(")", cols_start)
        cols = [c.strip().strip("`") for c in text[cols_start + 1:cols_end].split(",")]
        values_at = text.index("VALUES", cols_end) + len("VALUES")
        rows, i = _parse_values(text, values_at)
        out = tables.setdefault(table, [])
        for row in rows:
            if len(row) != len(cols):
                raise ValueError(f"{table}: a row has {len(row)} values for {len(cols)} columns")
            out.append(dict(zip(cols, row, strict=True)))
        i = text.find(marker, i)
    return tables


# --- small conversions --------------------------------------------------------------------------------

def _ts(value) -> datetime | None:
    if not value or value.startswith("0000"):
        return None
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def _text(value) -> str:
    return (value or "").replace("\0", "").strip()


def _language(code) -> str:
    code = (code or "").strip().lower()
    return code if code in LANGUAGE_NAMES else "ja"


def _difficulty(level, language) -> str:
    level = (level or "").strip().lower()
    level = DIFFICULTY_MAP.get(level, level)
    allowed = JP_LEVELS + DIFFICULTIES if language == "ja" else DIFFICULTIES
    return level if level in allowed else ("n5" if language == "ja" else "beginner")


def _ip(value):
    try:
        return str(ipaddress.ip_address((value or "").strip()))
    except ValueError:
        return None


def _password(value) -> str:
    value = (value or "").strip()
    if value.startswith(("$2y$", "$2a$", "$2b$")) and len(value) == 60:
        return "php_bcrypt$" + value
    return make_password(None)  # unusable: they reset it with "forgot password"


@contextmanager
def _keep_timestamps(*models):
    """Let the import set created_at/updated_at itself instead of auto_now(_add) stamping today."""
    fields = [f for m in models for f in m._meta.fields if getattr(f, "auto_now", False) or getattr(f, "auto_now_add", False)]
    saved = [(f, f.auto_now, f.auto_now_add) for f in fields]
    for f in fields:
        f.auto_now = f.auto_now_add = False
    try:
        yield
    finally:
        for f, now, now_add in saved:
            f.auto_now, f.auto_now_add = now, now_add


# --- the import ---------------------------------------------------------------------------------------

def _save_each(objs) -> None:
    """Rows that others point to are saved one by one: MySQL doesn't hand back ids from bulk_create."""
    for obj in objs:
        obj.save(force_insert=True)


class AlreadyImported(Exception):
    pass


def run(path, *, dry_run: bool = False) -> Counter:
    if LegacyImport.objects.exists():
        raise AlreadyImported("the old site's data was already imported (see admin > Legacy imports)")
    data = read_dump(path)
    stats = Counter()
    with transaction.atomic(), _keep_timestamps(User, ChatSession, Message, Post, Comment, Like, Bookmark,
                                                Repost, Follow, ConsentLog):
        users = _users(data.get("users", []), stats)
        sessions = _sessions(data.get("chat_sessions", []), users, stats)
        _messages(data.get("messages", []), sessions, stats)
        posts = _posts(data.get("posts", []), users, stats)
        _comments(data.get("post_comments", []), posts, users, stats)
        for table, model in (("post_likes", Like), ("bookmarks", Bookmark), ("reposts", Repost)):
            _user_post(data.get(table, []), model, posts, users, stats, table)
        _follows(data.get("follow_requests", []), users, stats)
        _consents(data.get("consent_logs", []), users, stats)
        LegacyImport.objects.create(source=str(path)[-255:], stats=dict(stats))
        if dry_run:
            transaction.set_rollback(True)
    return stats


def _users(rows, stats) -> dict[str, User]:
    existing = {u.email.lower(): u for u in User.objects.all()}
    by_old_id, new = {}, []
    for r in rows:
        email = _text(r.get("email")).lower()
        if not email or "@" not in email:
            stats["users_skipped_no_email"] += 1
            continue
        if email in existing:
            by_old_id[r["id"]] = existing[email]
            stats["users_matched_existing"] += 1
            continue
        joined = _ts(r.get("created_at")) or datetime.now(UTC)
        archetype = _text(r.get("avatar_archetype")).upper()
        user = User(
            email=email, full_name=(_text(r.get("fullname")) or email.split("@")[0])[:150],
            bio=_text(r.get("bio"))[:300], archetype=archetype if archetype in ARCHETYPE_CODES else "",
            email_verified=True, password=_password(r.get("password")), date_joined=joined, is_active=True,
        )
        existing[email] = user  # the same e-mail twice in the dump becomes one account
        by_old_id[r["id"]] = user
        new.append(user)
        if r.get("role") == "admin":
            stats["users_admin_in_old_site_not_made_admin"] += 1
        if user.password.startswith("php_bcrypt$"):
            stats["users_password_kept"] += 1
        else:
            stats["users_must_reset_password"] += 1
    _save_each(new)
    stats["users_created"] += len(new)
    return by_old_id


def _sessions(rows, users, stats) -> dict[str, ChatSession]:
    out, new = {}, []
    for r in rows:
        user = users.get(r.get("user_id"))
        if user is None:
            stats["chat_sessions_skipped_no_user"] += 1
            continue
        language = _language(r.get("language"))
        created = _ts(r.get("created_at")) or datetime.now(UTC)
        s = ChatSession(user=user, title=(_text(r.get("title")) or "แชทกับพี่ริว")[:255], language=language,
                        difficulty=_difficulty(r.get("difficulty"), language),
                        learning_goal=_text(r.get("learning_goal"))[:1000],
                        created_at=created, updated_at=_ts(r.get("updated_at")) or created)
        out[r["id"]] = s
        new.append(s)
    _save_each(new)
    stats["chat_sessions"] += len(new)
    return out


def _messages(rows, sessions, stats) -> None:
    new = []
    for r in sorted(rows, key=lambda r: int(r["id"])):
        session = sessions.get(r.get("session_id"))
        if session is None:
            stats["messages_skipped_no_session"] += 1
            continue
        if r.get("sender") == "ai":  # `message` holds the full answer; ai_response is a shorter copy
            role, content = "assistant", _text(r.get("message")) or _text(r.get("ai_response"))
        else:
            role, content = "user", _text(r.get("message"))
        if not content:
            stats["messages_skipped_empty"] += 1
            continue
        new.append(Message(session=session, role=role, content=content, topic=_text(r.get("topic"))[:40],
                           created_at=_ts(r.get("created_at")) or session.created_at))
    Message.objects.bulk_create(new, batch_size=BATCH)
    stats["messages"] += len(new)


def _posts(rows, users, stats) -> dict[str, Post]:
    out, new = {}, []
    for r in rows:
        user = users.get(r.get("user_id"))
        content = _text(r.get("content"))
        if user is None or not content:
            stats["posts_skipped"] += 1
            continue
        p = Post(author=user, content=content, original_content=_text(r.get("original_content")),
                 ai_moderated=r.get("ai_moderated") == "1", created_at=_ts(r.get("created_at")) or datetime.now(UTC))
        out[r["id"]] = p
        new.append(p)
    _save_each(new)
    stats["posts"] += len(new)
    return out


def _comments(rows, posts, users, stats) -> None:
    new = []
    for r in rows:
        post, body, is_ai = posts.get(r.get("post_id")), _text(r.get("comment")), r.get("is_ai") == "1"
        author = None if is_ai else users.get(r.get("user_id"))
        if post is None or not body or (author is None and not is_ai):
            stats["comments_skipped"] += 1
            continue
        new.append(Comment(post=post, author=author, body=body[:500], is_ai=is_ai,
                           created_at=_ts(r.get("created_at")) or post.created_at))
    Comment.objects.bulk_create(new, batch_size=BATCH)
    stats["comments"] += len(new)


def _user_post(rows, model, posts, users, stats, name) -> None:
    seen, new = set(), []
    for r in rows:
        post, user = posts.get(r.get("post_id")), users.get(r.get("user_id"))
        if post is None or user is None or (user, post) in seen:
            stats[f"{name}_skipped"] += 1
            continue
        seen.add((user, post))
        new.append(model(user=user, post=post, created_at=_ts(r.get("created_at")) or post.created_at))
    model.objects.bulk_create(new, batch_size=BATCH, ignore_conflicts=True)
    stats[name] += len(new)


def _follows(rows, users, stats) -> None:
    seen, new = set(), []
    for r in rows:
        a, b = users.get(r.get("follower_id")), users.get(r.get("following_id"))
        if r.get("status") != "accepted" or a is None or b is None or a == b or (a, b) in seen:
            stats["follows_skipped"] += 1
            continue
        seen.add((a, b))
        new.append(Follow(follower=a, following=b, created_at=_ts(r.get("created_at")) or datetime.now(UTC)))
    Follow.objects.bulk_create(new, batch_size=BATCH, ignore_conflicts=True)
    stats["follows"] += len(new)


def _consents(rows, users, stats) -> None:
    new = []
    for r in rows:
        user = users.get(r.get("user_id"))
        if user is None:
            stats["consents_skipped"] += 1
            continue
        new.append(ConsentLog(user=user, policy_version=(_text(r.get("policy_version")) or "1.0")[:10],
                              consented_at=_ts(r.get("consented_at")) or user.date_joined,
                              ip_address=_ip(r.get("ip_address")), platform=(_text(r.get("platform")) or "web")[:50]))
    ConsentLog.objects.bulk_create(new, batch_size=BATCH)
    stats["consents"] += len(new)
