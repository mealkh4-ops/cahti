"""SQLite persistence for Hamyar. Connections are short-lived and thread-safe."""
import json, os, sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
TEHRAN = ZoneInfo("Asia/Tehran")
def now_tehran(): return datetime.now(TEHRAN)

DB_NAME = os.getenv("DATABASE_PATH", os.path.join(os.path.dirname(__file__), "fileyar.db"))
GRADES = ["هفتم", "هشتم", "نهم", "دهم", "یازدهم", "دوازدهم"]
FIELDS = ["ریاضی فیزیک", "علوم تجربی", "علوم انسانی", "معارف اسلامی"]
SECOND_GRADES = ["دهم", "یازدهم", "دوازدهم"]


@contextmanager
def connect():
    conn = sqlite3.connect(DB_NAME, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    os.makedirs(os.path.dirname(DB_NAME) or ".", exist_ok=True)
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(
          chat_id INTEGER PRIMARY KEY, first_name TEXT, username TEXT,
          phone TEXT, grade TEXT, field TEXT, referrer_id INTEGER,
          is_blocked INTEGER DEFAULT 0, is_approved INTEGER DEFAULT 1,
          created_at TEXT, user_type TEXT DEFAULT 'student');
        CREATE TABLE IF NOT EXISTS subscriptions(
          chat_id INTEGER PRIMARY KEY, expires_at TEXT, is_active INTEGER DEFAULT 0,
          reminded_3d INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS user_state(
          chat_id INTEGER PRIMARY KEY, action TEXT, payload TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS payments(
          id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, amount INTEGER,
          receipt_file_id TEXT, status TEXT, created_at TEXT, reviewed_at TEXT, receipt_type TEXT DEFAULT 'photo');
        CREATE TABLE IF NOT EXISTS notes(
          id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, kind TEXT,
          grade TEXT, field TEXT, file_id TEXT, file_type TEXT,
          uploaded_by INTEGER, created_at TEXT, subject TEXT DEFAULT '', chapter TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS motivations(
          id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS motivation_cursor(id INTEGER PRIMARY KEY CHECK(id=1), position INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS daily_sends(chat_id INTEGER, send_date TEXT, kind TEXT, PRIMARY KEY(chat_id,send_date,kind));
        CREATE TABLE IF NOT EXISTS daily_motivation_content(send_date TEXT PRIMARY KEY, text TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS referrals(
          id INTEGER PRIMARY KEY AUTOINCREMENT, inviter_id INTEGER, invitee_id INTEGER UNIQUE,
          purchased INTEGER DEFAULT 0, created_at TEXT);
        CREATE TABLE IF NOT EXISTS withdrawals(
          id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, amount INTEGER,
          card_number TEXT, status TEXT, created_at TEXT, reviewed_at TEXT);
        ''')
        # Migrate existing databases without dropping user data.
        cols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
        if "user_type" not in cols: c.execute("ALTER TABLE users ADD COLUMN user_type TEXT DEFAULT 'student'")
        cols = {r[1] for r in c.execute("PRAGMA table_info(payments)")}
        if "receipt_type" not in cols: c.execute("ALTER TABLE payments ADD COLUMN receipt_type TEXT DEFAULT 'photo'")
        cols = {r[1] for r in c.execute("PRAGMA table_info(notes)")}
        if "subject" not in cols: c.execute("ALTER TABLE notes ADD COLUMN subject TEXT DEFAULT ''")
        if "chapter" not in cols: c.execute("ALTER TABLE notes ADD COLUMN chapter TEXT DEFAULT ''")
        cols = {r[1] for r in c.execute("PRAGMA table_info(subscriptions)")}
        if "reminded_3d" not in cols: c.execute("ALTER TABLE subscriptions ADD COLUMN reminded_3d INTEGER DEFAULT 0")
        c.execute("INSERT OR IGNORE INTO motivation_cursor(id,position) VALUES(1,0)")


def save_user(chat_id, first_name="", username=""):
    with connect() as c:
        c.execute('''INSERT INTO users(chat_id,first_name,username,created_at) VALUES(?,?,?,?)
          ON CONFLICT(chat_id) DO UPDATE SET first_name=excluded.first_name,username=excluded.username''',
          (chat_id, first_name, username, now_tehran().isoformat()))


def get_user(chat_id):
    with connect() as c: return c.execute("SELECT * FROM users WHERE chat_id=?", (chat_id,)).fetchone()


def update_user(chat_id, **fields):
    allowed = {"first_name", "username", "phone", "grade", "field", "referrer_id", "is_blocked", "is_approved", "user_type"}
    fields = {k:v for k,v in fields.items() if k in allowed}
    if not fields: return
    sql = ",".join(f"{k}=?" for k in fields)
    with connect() as c: c.execute(f"UPDATE users SET {sql} WHERE chat_id=?", (*fields.values(), chat_id))


def get_all_users():
    with connect() as c:
        return c.execute('''SELECT u.chat_id,u.first_name,u.phone,u.grade,u.field,u.is_blocked,
          u.is_approved,s.is_active,s.expires_at FROM users u LEFT JOIN subscriptions s USING(chat_id)''').fetchall()


def check_subscription(chat_id):
    with connect() as c: row=c.execute("SELECT is_active,expires_at FROM subscriptions WHERE chat_id=?",(chat_id,)).fetchone()
    if not row or not row["is_active"] or not row["expires_at"]: return False
    try:
        expiry=datetime.fromisoformat(row["expires_at"])
        if expiry.tzinfo is None: expiry=expiry.replace(tzinfo=TEHRAN)  # legacy database migration
        return expiry > now_tehran()
    except (ValueError, TypeError): return False


def activate_subscription(chat_id, days=30):
    now=now_tehran()
    with connect() as c:
        old=c.execute("SELECT expires_at FROM subscriptions WHERE chat_id=? AND is_active=1",(chat_id,)).fetchone()
        start=now
        if old and old["expires_at"]:
            try:
                previous=datetime.fromisoformat(old["expires_at"])
                if previous.tzinfo is None: previous=previous.replace(tzinfo=TEHRAN)
                if previous>now: start=previous
            except (ValueError,TypeError): pass
        expiry=(start+timedelta(days=int(days))).isoformat(timespec="seconds")
        c.execute("""INSERT INTO subscriptions(chat_id,expires_at,is_active,reminded_3d) VALUES(?,?,1,0)
          ON CONFLICT(chat_id) DO UPDATE SET expires_at=excluded.expires_at,is_active=1,reminded_3d=0""",(chat_id,expiry))
    return expiry


def get_subscription_expiry(chat_id):
    with connect() as c: r=c.execute("SELECT expires_at FROM subscriptions WHERE chat_id=? AND is_active=1",(chat_id,)).fetchone()
    return r[0] if r else None


def users_due_reminder():
    now=now_tehran()
    due=[]
    with connect() as c:
        rows=c.execute("SELECT chat_id,expires_at FROM subscriptions WHERE is_active=1 AND reminded_3d=0").fetchall()
    for row in rows:
        try:
            expiry=datetime.fromisoformat(row["expires_at"])
            if expiry.tzinfo is None: expiry=expiry.replace(tzinfo=TEHRAN)
            if expiry.date()-now.date() == timedelta(days=3): due.append(row)
        except (ValueError,TypeError): continue
    return due


def mark_reminded(chat_id):
    with connect() as c: c.execute("UPDATE subscriptions SET reminded_3d=1 WHERE chat_id=?",(chat_id,))


def set_state(chat_id, action, payload=None):
    with connect() as c:
        c.execute('''INSERT INTO user_state(chat_id,action,payload,updated_at) VALUES(?,?,?,?)
          ON CONFLICT(chat_id) DO UPDATE SET action=excluded.action,payload=excluded.payload,updated_at=excluded.updated_at''',
          (chat_id,action,json.dumps(payload or {},ensure_ascii=False),now_tehran().isoformat()))


def get_state(chat_id):
    with connect() as c: r=c.execute("SELECT action,payload FROM user_state WHERE chat_id=?",(chat_id,)).fetchone()
    if not r: return None, {}
    try:
        payload=json.loads(r["payload"] or "{}")
        if isinstance(payload,list):
            payload={"files":payload} if r["action"] in ("img2pdf","merge") else {}
        if not isinstance(payload,dict): payload={}
        return r["action"],payload
    except Exception: return r["action"],{}


def clear_state(chat_id):
    with connect() as c: c.execute("DELETE FROM user_state WHERE chat_id=?",(chat_id,))


def add_payment(chat_id, amount, receipt_file_id=None, receipt_type="photo"):
    with connect() as c:
        cur=c.execute("INSERT INTO payments(chat_id,amount,receipt_file_id,status,created_at,receipt_type) VALUES(?,?,?,'pending',?,?)",
          (chat_id,amount,receipt_file_id,now_tehran().isoformat(),receipt_type))
        return cur.lastrowid


def get_pending_payments():
    with connect() as c: return c.execute("SELECT p.id,p.chat_id,p.amount,p.receipt_file_id,u.first_name,p.receipt_type FROM payments p LEFT JOIN users u ON p.chat_id=u.chat_id WHERE p.status='pending' ORDER BY p.id").fetchall()


def get_payment(pid):
    with connect() as c: return c.execute("SELECT * FROM payments WHERE id=?",(pid,)).fetchone()


def set_payment_status(pid,status):
    with connect() as c: c.execute("UPDATE payments SET status=?,reviewed_at=? WHERE id=?",(status,now_tehran().isoformat(),pid))


def add_note(title,kind,grade,field,file_id,file_type,uploaded_by,subject="",chapter=""):
    with connect() as c:
        cur=c.execute('''INSERT INTO notes(title,kind,grade,field,file_id,file_type,uploaded_by,created_at,subject,chapter)
          VALUES(?,?,?,?,?,?,?,?,?,?)''',(title,kind,grade,field,file_id,file_type,uploaded_by,now_tehran().isoformat(),subject,chapter))
        return cur.lastrowid


def get_notes(kind,grade,field="",subject=None,chapter=None):
    sql="SELECT id,title,file_id,file_type,subject,chapter FROM notes WHERE kind=? AND grade=?"
    args=[kind,grade]
    if field is not None: sql+=" AND COALESCE(field,'') IN (?, '')"; args.append(field)
    if subject is not None: sql+=" AND COALESCE(subject,'')=?"; args.append(subject)
    if chapter is not None: sql+=" AND COALESCE(chapter,'')=?"; args.append(chapter)
    sql += " ORDER BY subject,chapter,id DESC"
    with connect() as c: return c.execute(sql,args).fetchall()


def get_note(nid):
    with connect() as c: return c.execute("SELECT * FROM notes WHERE id=?",(nid,)).fetchone()


def delete_note(nid):
    with connect() as c: c.execute("DELETE FROM notes WHERE id=?",(nid,))


def rename_note(nid,title):
    with connect() as c: c.execute("UPDATE notes SET title=? WHERE id=?",(title,nid))


def list_subjects(kind,grade,field=""):
    with connect() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT subject FROM notes WHERE kind=? AND grade=? AND COALESCE(field,'') IN (?, '') AND COALESCE(subject,'')<>'' ORDER BY subject",(kind,grade,field))]


def list_chapters(kind,grade,field,subject):
    with connect() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT chapter FROM notes WHERE kind=? AND grade=? AND COALESCE(field,'') IN (?, '') AND subject=? AND COALESCE(chapter,'')<>'' ORDER BY chapter",(kind,grade,field,subject))]


def add_motivation(text):
    with connect() as c: c.execute("INSERT INTO motivations(text,created_at) VALUES(?,?)",(text,now_tehran().isoformat()))


def list_motivations():
    with connect() as c: return c.execute("SELECT id,text FROM motivations ORDER BY id").fetchall()


def delete_motivation(mid):
    with connect() as c: c.execute("DELETE FROM motivations WHERE id=?",(mid,))


def clear_motivations():
    with connect() as c:
        c.execute("DELETE FROM motivations")
        c.execute("UPDATE motivation_cursor SET position=0 WHERE id=1")


def next_motivation():
    with connect() as c:
        rows=c.execute("SELECT id,text FROM motivations ORDER BY id").fetchall()
        if not rows: return None
        pos=c.execute("SELECT position FROM motivation_cursor WHERE id=1").fetchone()[0]
        item=rows[pos % len(rows)]
        c.execute("UPDATE motivation_cursor SET position=? WHERE id=1",((pos+1)%len(rows),))
        return item["text"]



def get_daily_motivation(send_date):
    with connect() as c:
        row=c.execute("SELECT text FROM daily_motivation_content WHERE send_date=?",(send_date,)).fetchone()
        if row: return row["text"]
        rows=c.execute("SELECT id,text FROM motivations ORDER BY id").fetchall()
        if not rows: return None
        pos=c.execute("SELECT position FROM motivation_cursor WHERE id=1").fetchone()[0]
        message=rows[pos % len(rows)]["text"]
        c.execute("UPDATE motivation_cursor SET position=? WHERE id=1",((pos+1)%len(rows),))
        c.execute("INSERT INTO daily_motivation_content(send_date,text) VALUES(?,?)",(send_date,message))
        return message

def was_sent_today(chat_id,kind):
    today=now_tehran().date().isoformat()
    with connect() as c: return c.execute("SELECT 1 FROM daily_sends WHERE chat_id=? AND send_date=? AND kind=?",(chat_id,today,kind)).fetchone() is not None


def mark_sent_today(chat_id,kind):
    with connect() as c: c.execute("INSERT OR IGNORE INTO daily_sends(chat_id,send_date,kind) VALUES(?,?,?)",(chat_id,now_tehran().date().isoformat(),kind))


def get_approved_users():
    with connect() as c: return c.execute("SELECT chat_id,grade,field,user_type FROM users WHERE is_blocked=0").fetchall()


def add_referral(inviter_id,invitee_id):
    if inviter_id==invitee_id: return
    with connect() as c: c.execute("INSERT OR IGNORE INTO referrals(inviter_id,invitee_id,purchased,created_at) VALUES(?,?,0,?)",(inviter_id,invitee_id,now_tehran().isoformat()))


def mark_referral_purchased(invitee_id):
    with connect() as c: c.execute("UPDATE referrals SET purchased=1 WHERE invitee_id=?",(invitee_id,))


def get_referral_stats(inviter_id):
    with connect() as c: r=c.execute("SELECT COUNT(*),COALESCE(SUM(purchased),0) FROM referrals WHERE inviter_id=?",(inviter_id,)).fetchone()
    from config import REFERRAL_BONUS
    return r[0],r[1],r[1]*REFERRAL_BONUS


def add_withdrawal(chat_id,amount,card):
    with connect() as c: c.execute("INSERT INTO withdrawals(chat_id,amount,card_number,status,created_at) VALUES(?,?,?,'pending',?)",(chat_id,amount,card,now_tehran().isoformat()))


def get_pending_withdrawals():
    with connect() as c: return c.execute("SELECT w.id,w.chat_id,w.amount,w.card_number,u.first_name FROM withdrawals w LEFT JOIN users u ON u.chat_id=w.chat_id WHERE w.status='pending'").fetchall()


def set_withdrawal_status(wid,status):
    with connect() as c: c.execute("UPDATE withdrawals SET status=?,reviewed_at=? WHERE id=?",(status,now_tehran().isoformat(),wid))


def get_withdrawn_total(chat_id):
    with connect() as c: return c.execute("SELECT COALESCE(SUM(amount),0) FROM withdrawals WHERE chat_id=? AND status='approved'",(chat_id,)).fetchone()[0]


def get_pending_withdrawal_total(chat_id):
    with connect() as c: return c.execute("SELECT COALESCE(SUM(amount),0) FROM withdrawals WHERE chat_id=? AND status='pending'",(chat_id,)).fetchone()[0]
