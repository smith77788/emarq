"""Durable administration roles and a one-time owner enrollment secret."""
import hashlib
import hmac
import time
from pathlib import Path

import aiosqlite

from aiogram.filters import Filter
from bot.config import settings
from bot.editor.store import connection
from bot.db.database import _db_file


async def init():
    async with connection() as db:
        version = (await (await db.execute('PRAGMA user_version')).fetchone())[0]
        if version < 1:
            target = Path(_db_file()).parent / 'backups' / 'mint-before-admin-v1.db'
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if not target.exists():
                async with aiosqlite.connect(target) as backup:
                    await db.backup(backup)
                    check = (await (await backup.execute('PRAGMA integrity_check')).fetchone())[0]
                    if check != 'ok':
                        raise RuntimeError('Administration migration backup failed')
                target.chmod(0o600)
        await db.executescript('''
        CREATE TABLE IF NOT EXISTS admin_role(tg_id INTEGER PRIMARY KEY, role TEXT NOT NULL, granted_by INTEGER NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS admin_enrollment(digest TEXT PRIMARY KEY, tg_id INTEGER NOT NULL, created_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS admin_audit(id INTEGER PRIMARY KEY AUTOINCREMENT, actor INTEGER NOT NULL, action TEXT NOT NULL, target INTEGER, created_at INTEGER NOT NULL);
        ''')
        if version < 1:
            await db.execute('PRAGMA user_version=1')
        await db.commit()


async def role(uid):
    if uid in settings.admin_ids:
        return 'owner'
    async with connection() as db:
        row = await (await db.execute('SELECT role FROM admin_role WHERE tg_id=?', (uid,))).fetchone()
        return row['role'] if row else None


async def allowed(uid, scope='editor'):
    value = await role(uid)
    return value == 'owner' or (scope == 'editor' and value == 'editor')


class Staff(Filter):
    def __init__(self, scope='editor'):
        self.scope = scope

    async def __call__(self, event):
        return bool(event.from_user and await allowed(event.from_user.id, self.scope))


async def audit(uid, action, target=None):
    async with connection() as db:
        await db.execute('INSERT INTO admin_audit(actor,action,target,created_at) VALUES(?,?,?,?)', (uid, action, target, int(time.time())))
        await db.commit()


async def enroll(uid, code):
    digest = hashlib.sha256(code.encode()).hexdigest()
    expected = settings.admin_setup_hash
    if not expected or settings.admin_setup_expires_at <= int(time.time()) or not hmac.compare_digest(digest, expected):
        return False
    async with connection() as db:
        await db.execute('BEGIN IMMEDIATE')
        claim = await db.execute('INSERT OR IGNORE INTO admin_enrollment VALUES(?,?,?)', (digest, uid, int(time.time())))
        if not claim.rowcount:
            return False
        await db.execute("INSERT INTO admin_role VALUES(?,'owner',?,?) ON CONFLICT(tg_id) DO UPDATE SET role='owner',granted_by=excluded.granted_by", (uid, uid, int(time.time())))
        await db.execute("INSERT INTO admin_audit(actor,action,target,created_at) VALUES(?,'owner_enrolled',?,?)", (uid, uid, int(time.time())))
        await db.commit()
        return True


async def change_role(actor, target, value):
    if not await allowed(actor, 'owner') or target in settings.admin_ids or actor == target:
        return False
    if value not in {'editor', 'revoke'}:
        return False
    async with connection() as db:
        old = await (await db.execute('SELECT role FROM admin_role WHERE tg_id=?', (target,))).fetchone()
        if old and old['role'] == 'owner':
            return False
        if value == 'editor':
            await db.execute("INSERT INTO admin_role VALUES(?,'editor',?,?) ON CONFLICT(tg_id) DO UPDATE SET role='editor',granted_by=excluded.granted_by", (target, actor, int(time.time())))
        else:
            await db.execute('DELETE FROM admin_role WHERE tg_id=?', (target,))
        await db.commit()
    await audit(actor, 'role_' + value, target)
    return True
