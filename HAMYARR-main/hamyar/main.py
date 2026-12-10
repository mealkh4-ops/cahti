import os, re, time, json, shutil, tempfile, threading, traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
TEHRAN=ZoneInfo("Asia/Tehran")
from pathlib import Path
from flask import Flask
import requests
import jdatetime
import config
import database as db
from services.image_tools import images_to_pdf
from services.pdf_tools import merge_pdfs, split_pdf, pdf_to_images
from services.translate_tool import translate_text

API_BASE=f"https://api.splus.ir/bot{config.BOT_TOKEN}"
app=Flask(__name__)
UPDATE_POOL=ThreadPoolExecutor(max_workers=max(8,config.UPDATE_WORKERS),thread_name_prefix="updates")
USER_QUEUES={}
USER_RUNNING=set()
USER_POOLS_LOCK=threading.Lock()
FILE_POOL=ThreadPoolExecutor(max_workers=max(4,config.FILE_WORKERS),thread_name_prefix="filejob")
ACTIVE={}; ACTIVE_LOCK=threading.RLock()
BASE=Path(__file__).resolve().parent
MOTIVATION_FILE=BASE.parent/"angiz.txt"
VIDEO_DIR=BASE/"motivational_videos"

@app.get("/")
@app.get("/health")
def health(): return {"status":"ok","service":"hamyar"},200


def api(method, **params):
    try:
        r=requests.post(f"{API_BASE}/{method}",json=params,timeout=(10,60))
        r.raise_for_status(); data=r.json()
        if not data.get("ok"): print(f"[API {method}] {data}",flush=True)
        return data
    except Exception as e:
        print(f"[API ERROR] {method}: {e}",flush=True); return {"ok":False,"description":str(e)}


def bottom_keyboard():
    return {"keyboard":[[{"text":"🏠 منوی اصلی"}]],"resize_keyboard":True}


def send(chat_id,text,reply_to=None,keyboard=True):
    p={"chat_id":chat_id,"text":str(text)}
    if reply_to: p["reply_to_message_id"]=reply_to
    if keyboard: p["reply_markup"]=bottom_keyboard()
    return api("sendMessage",**p)


def send_inline(chat_id,text,buttons,reply_to=None):
    p={"chat_id":chat_id,"text":str(text),"reply_markup":{"inline_keyboard":buttons}}
    if reply_to: p["reply_to_message_id"]=reply_to
    return api("sendMessage",**p)


def edit_message(chat_id,message_id,text,buttons=None):
    p={"chat_id":chat_id,"message_id":message_id,"text":str(text)}
    if buttons is not None: p["reply_markup"]={"inline_keyboard":buttons}
    return api("editMessageText",**p)


def send_doc(chat_id,path,caption=None,reply_to=None):
    try:
        with open(path,"rb") as f:
            data={"chat_id":chat_id}
            if caption: data["caption"]=caption
            if reply_to: data["reply_to_message_id"]=reply_to
            r=requests.post(f"{API_BASE}/sendDocument",data=data,files={"document":f},timeout=(15,180))
            r.raise_for_status(); return r.json()
    except Exception as e: print(f"[SEND DOCUMENT] {e}",flush=True); return {"ok":False}


def send_photo(chat_id,path,caption=None,reply_to=None):
    try:
        with open(path,"rb") as f:
            data={"chat_id":chat_id}
            if caption: data["caption"]=caption
            if reply_to: data["reply_to_message_id"]=reply_to
            r=requests.post(f"{API_BASE}/sendPhoto",data=data,files={"photo":f},timeout=(15,120))
            r.raise_for_status(); return r.json()
    except Exception as e: print(f"[SEND PHOTO] {e}",flush=True); return {"ok":False}


def send_video(chat_id,path,caption=None):
    try:
        with open(path,"rb") as f:
            data={"chat_id":chat_id}
            if caption: data["caption"]=caption
            r=requests.post(f"{API_BASE}/sendVideo",data=data,files={"video":f},timeout=(15,180))
            r.raise_for_status(); return r.json()
    except Exception as e: print(f"[SEND VIDEO] {e}",flush=True); return {"ok":False}


def get_file_url(file_id):
    r=api("getFile",file_id=file_id)
    if not r.get("ok"): return None
    fp=(r.get("result") or {}).get("file_path")
    return f"https://api.splus.ir/file/bot{config.BOT_TOKEN}/{fp}" if fp else None


def download_file(file_id,dest):
    url=get_file_url(file_id)
    if not url: return False
    try:
        with requests.get(url,stream=True,timeout=(15,180)) as r:
            r.raise_for_status(); total=0
            with open(dest,"wb") as f:
                for chunk in r.iter_content(1024*64):
                    if chunk:
                        total+=len(chunk)
                        if total>config.MAX_UPLOAD_MB*1024*1024: raise ValueError("حجم فایل بیش از حد مجاز است.")
                        f.write(chunk)
        return True
    except Exception as e:
        print(f"[DOWNLOAD] {e}",flush=True)
        try: os.remove(dest)
        except OSError: pass
        return False


def set_job(chat_id):
    ev=threading.Event()
    with ACTIVE_LOCK:
        old=ACTIVE.get(chat_id)
        if old: old.set()
        ACTIVE[chat_id]=ev
    return ev


def cancel_job(chat_id):
    with ACTIVE_LOCK:
        ev=ACTIVE.pop(chat_id,None)
        if ev: ev.set()
    action,payload=db.get_state(chat_id)
    for p in (payload.get("files",[]) if isinstance(payload,dict) else []):
        try: os.remove(p)
        except OSError: pass
    db.clear_state(chat_id)


def finish_job(chat_id,event):
    # An old cancelled worker must never clear a newer operation's state.
    with ACTIVE_LOCK:
        if ACTIVE.get(chat_id) is event:
            ACTIVE.pop(chat_id,None)
            db.clear_state(chat_id)


def main_menu(chat_id,msg_id=None):
    user=db.get_user(chat_id)
    if not user: return start_flow(chat_id,msg_id)
    student=user["user_type"]!="free"
    rows=[]
    if student:
        rows += [[{"text":"📚 درسنامه","callback_data":"m:lessons"}],
                 [{"text":"📝 نمونه سوالات","callback_data":"m:samples"}]]
    else:
        rows += [[{"text":"🛠 ابزارها","callback_data":"m:tools"}]]
    rows += [[{"text":"🌱 انگیزشی","callback_data":"m:motivation"}],
             [{"text":"⏳ روزشمار کنکور","callback_data":"m:countdown"}],
             [{"text":"👥 دعوت از دوستان","callback_data":"m:invite"}],
             [{"text":"💳 پرداخت اشتراک","callback_data":"m:payment"}],
             [{"text":"👤 پروفایل","callback_data":"m:profile"}]]
    # Restore the permanent bottom key separately; inline menus cannot coexist in one reply_markup.
    send(chat_id,"منوی اصلی همیار آماده است.",keyboard=True)
    text="🏠 منوی اصلی همیار\n\n"
    text += "حساب دانش‌آموزی" if student else "حساب کاربر آزاد؛ ابزارهای کاربردی در دسترس شماست."
    if student and not db.check_subscription(chat_id): text+="\n\n🔒 برای استفاده از درسنامه و نمونه‌سؤالات، اشتراک یک‌ماهه تهیه کنید."
    if msg_id:
        res=edit_message(chat_id,msg_id,text,rows)
        if not res.get("ok"): send_inline(chat_id,text,rows)
    else: send_inline(chat_id,text,rows)


def start_flow(chat_id,msg_id=None):
    buttons=[[{"text":"🎓 دانش‌آموز هستم","callback_data":"reg:type:student"}],
             [{"text":"🧰 کاربر آزاد هستم","callback_data":"reg:type:free"}]]
    text=("سلام! به همیار خوش آمدید 🌟\n\n"
          "امکانات همیار: درسنامه و نمونه‌سؤال پایه‌های تحصیلی، ابزارهای PDF و ترجمه برای کاربران آزاد، "
          "پیام و فیلم انگیزشی، روزشمار کنکور و تیزهوشان، دعوت از دوستان، پروفایل و تهیه اشتراک یک‌ماهه.\n\n"
          "برای شروع نوع حساب خود را انتخاب کنید. احراز هویت با شناسه پیام‌رسان انجام می‌شود و نیازی به ارسال شماره همراه نیست.")
    send(chat_id,"برای بازگشت به منو، از دکمه ثابت پایین صفحه استفاده کنید.")
    if msg_id: edit_message(chat_id,msg_id,text,buttons)
    else: send_inline(chat_id,text,buttons)


def show_grade(chat_id,msg_id=None):
    buttons=[[{"text":g,"callback_data":f"reg:grade:{g}"} for g in db.GRADES[i:i+3]] for i in range(0,len(db.GRADES),3)]
    text="پایه تحصیلی خود را انتخاب کنید:"
    if msg_id: edit_message(chat_id,msg_id,text,buttons)
    else: send_inline(chat_id,text,buttons)


def show_field(chat_id,msg_id=None):
    buttons=[[{"text":f,"callback_data":f"reg:field:{f}"}] for f in db.FIELDS]
    if msg_id: edit_message(chat_id,msg_id,"رشته تحصیلی را انتخاب کنید:",buttons)
    else: send_inline(chat_id,"رشته تحصیلی را انتخاب کنید:",buttons)


def require_sub(chat_id,msg_id=None):
    text=f"🔒 این بخش ویژه کاربران دارای اشتراک است.\n\nهزینه اشتراک ۳۰ روزه: {config.SUBSCRIPTION_PRICE:,} تومان\nاز گزینه «پرداخت اشتراک» اقدام کنید."
    b=[[{"text":"💳 تهیه اشتراک","callback_data":"m:payment"}],[{"text":"🏠 منوی اصلی","callback_data":"m:home"}]]
    if msg_id: edit_message(chat_id,msg_id,text,b)
    else: send_inline(chat_id,text,b)


def payment_menu(chat_id,msg_id=None):
    text=f"💳 اشتراک یک‌ماهه همیار\n\nمبلغ: {config.SUBSCRIPTION_PRICE:,} تومان\nشماره کارت: {config.CARD_NUMBER or 'در انتظار تنظیم ادمین'}\nبه نام: {config.CARD_HOLDER or '—'}\n\nپس از پرداخت، فیش را فقط از دکمه زیر ارسال کنید. در شروع کار نیازی به فیش نیست و منو در دسترس شماست."
    b=[[{"text":"📤 ارسال فیش پرداخت","callback_data":"p:receipt"}],[{"text":"🏠 منوی اصلی","callback_data":"m:home"}]]
    if msg_id: edit_message(chat_id,msg_id,text,b)
    else: send_inline(chat_id,text,b)


def countdown_text(user):
    grade=user["grade"] or ""
    field=user["field"] or ""
    if grade in db.SECOND_GRADES:
        mapping={"علوم تجربی":config.KONKUR_EXPERIMENTAL_DATE,"ریاضی فیزیک":config.KONKUR_MATH_DATE,
                 "علوم انسانی":config.KONKUR_HUMANITIES_DATE,"معارف اسلامی":config.KONKUR_ISLAMIC_DATE}
        label="کنکور"
        target=mapping.get(field)
        if not target: return "برای رشته انتخاب‌شده تاریخ کنکور در تنظیمات ربات ثبت نشده است."
    else:
        label="آزمون تیزهوشان"; target=config.TIZHOOSHAN_DATE
    if not target: return f"تاریخ {label} هنوز توسط مدیر ربات تنظیم نشده است."
    try:
        y,m,d=map(int,target.split("-")); target_date=jdatetime.date(y,m,d).togregorian()
        days=(target_date.date() if isinstance(target_date,datetime) else target_date)-datetime.now(TEHRAN).date()
        n=days.days
        return f"⏳ {abs(n)} روز {'تا' if n>=0 else 'از'} {label} {'باقی مانده' if n>=0 else 'گذشته است'}."
    except Exception: return "تاریخ شمارش معکوس نامعتبر است؛ مدیر باید تنظیمات تاریخ را بررسی کند."


def motivation_text():
    text=db.next_motivation()
    if text: return "🌱 پیام امروز همیار\n\n"+text
    return "🌱 برای بخش انگیزشی هنوز متنی در فایل angiz.txt ثبت نشده است."


def send_motivation(chat_id):
    send(chat_id,motivation_text())
    videos=sorted([p for p in VIDEO_DIR.glob("*") if p.suffix.lower()==".mp4"]) if VIDEO_DIR.exists() else []
    if videos:
        # Rotate deterministically per day and user without storing a local process cursor.
        idx=(datetime.now(TEHRAN).date().toordinal()+int(chat_id))%len(videos)
        send_video(chat_id,str(videos[idx]),"🎬 ویدئوی انگیزشی روز")


def show_tools(chat_id,msg_id=None):
    buttons=[[{"text":"📎 ادغام PDF","callback_data":"t:merge"},{"text":"✂️ تقطیع PDF","callback_data":"t:split"}],
             [{"text":"🖼 عکس به PDF","callback_data":"t:img2pdf"},{"text":"📄 PDF به عکس","callback_data":"t:pdf2img"}],
             [{"text":"🌐 ترجمه متن","callback_data":"t:translate"}],
             [{"text":"🏠 منوی اصلی","callback_data":"m:home"}]]
    if msg_id: edit_message(chat_id,msg_id,"🛠 ابزارهای کاربر آزاد:",buttons)
    else: send_inline(chat_id,"🛠 ابزارهای کاربر آزاد:",buttons)


def show_content(chat_id,msg_id,kind):
    user=db.get_user(chat_id)
    if not user or user["user_type"]=="free": return require_sub(chat_id,msg_id)
    if not db.check_subscription(chat_id): return require_sub(chat_id,msg_id)
    grade=user["grade"] or ""; field=user["field"] or ""
    subjects=db.list_subjects(kind,grade,field)
    legacy_notes=db.get_notes(kind,grade,field,subject="")
    if legacy_notes and "" not in subjects: subjects.append("")
    if not subjects:
        return send(chat_id,"هنوز محتوایی برای پایه و رشته شما ثبت نشده است.")
    db.set_state(chat_id,"nav_subject",{"kind":kind,"subjects":subjects})
    buttons=[[{"text":"📘 "+(s or "مطالب قبلی بدون دسته‌بندی"),"callback_data":f"c:s:{i}"}] for i,s in enumerate(subjects)]
    buttons.append([{"text":"🏠 منوی اصلی","callback_data":"m:home"}])
    edit_message(chat_id,msg_id,f"{('درسنامه' if kind=='note' else 'نمونه‌سؤالات')}؛ درس موردنظر را انتخاب کنید:",buttons)


def send_content_files(chat_id,notes):
    for n in notes:
        api("sendDocument",chat_id=chat_id,document=n["file_id"],caption=n["title"])


def admin_menu(chat_id,msg_id=None):
    b=[[{"text":"📚 افزودن درسنامه","callback_data":"a:add:note"}],
       [{"text":"📝 افزودن نمونه‌سؤال","callback_data":"a:add:sample"}],
       [{"text":"🗂 مدیریت محتوا","callback_data":"a:manage"}],
       [{"text":"💳 فیش‌های پرداخت","callback_data":"a:payments"}],
       [{"text":"📊 آمار","callback_data":"a:stats"}],
       [{"text":"🏠 منوی اصلی","callback_data":"m:home"}]]
    if msg_id: edit_message(chat_id,msg_id,"پنل مدیریت همیار:",b)
    else: send_inline(chat_id,"پنل مدیریت همیار:",b)


def is_admin(cid): return cid==config.ADMIN_ID and config.ADMIN_ID!=0


def handle_callback(cb):
    data=cb.get("data",""); msg=cb.get("message") or {}; chat_id=(msg.get("chat") or {}).get("id")
    msg_id=msg.get("message_id")
    if not chat_id: return
    api("answerCallbackQuery",callback_query_id=cb.get("id"))
    user=db.get_user(chat_id); admin=is_admin(chat_id)
    if data=="m:home": cancel_job(chat_id); main_menu(chat_id,msg_id); return
    if data.startswith("reg:type:"):
        kind=data.split(":",2)[2]
        if kind=="free":
            db.update_user(chat_id,user_type="free",grade="",field="",is_approved=1)
            main_menu(chat_id,msg_id)
        elif kind=="student":
            db.update_user(chat_id,user_type="student",is_approved=1)
            show_grade(chat_id,msg_id)
        return
    if data.startswith("reg:grade:"):
        grade=data.split(":",2)[2]
        if grade not in db.GRADES: return
        db.update_user(chat_id,grade=grade)
        if grade in db.SECOND_GRADES: show_field(chat_id,msg_id)
        else:
            db.update_user(chat_id,field="")
            main_menu(chat_id,msg_id)
        return
    if data.startswith("reg:field:"):
        field=data.split(":",2)[2]
        if field not in db.FIELDS: return
        db.update_user(chat_id,field=field); main_menu(chat_id,msg_id); return
    if data=="p:receipt":
        db.set_state(chat_id,"receipt_wait",{})
        send(chat_id,"تصویر فیش پرداخت را ارسال کنید. برای لغو، منوی اصلی را بزنید.")
        return
    if data=="m:payment": payment_menu(chat_id,msg_id); return
    if data=="m:profile":
        if not user: return start_flow(chat_id,msg_id)
        exp=db.get_subscription_expiry(chat_id)
        status=("فعال تا "+exp[:10]) if exp and db.check_subscription(chat_id) else "غیرفعال"
        text=f"👤 پروفایل\nنام: {user['first_name'] or '—'}\nنوع حساب: {'دانش‌آموزی' if user['user_type']=='student' else 'کاربر آزاد'}\nپایه: {user['grade'] or '—'}\nرشته: {user['field'] or '—'}\nاشتراک: {status}"
        edit_message(chat_id,msg_id,text,[[{"text":"🏠 منوی اصلی","callback_data":"m:home"}]])
        return
    if data=="m:countdown":
        edit_message(chat_id,msg_id,countdown_text(user),[[{"text":"🏠 منوی اصلی","callback_data":"m:home"}]]) if user else start_flow(chat_id,msg_id)
        return
    if data=="m:motivation": send_motivation(chat_id); return
    if data=="m:tools":
        if not user or user["user_type"]!="free":
            send(chat_id,"ابزارها فقط برای حساب کاربر آزاد فعال هستند."); return
        show_tools(chat_id,msg_id); return
    if data in ("m:lessons","m:samples"):
        show_content(chat_id,msg_id,"note" if data=="m:lessons" else "sample"); return
    if data=="m:invite":
        link=f"https://splus.ir/{config.BOT_USERNAME}?start=ref_{chat_id}"
        total,purchased,credit=db.get_referral_stats(chat_id)
        send(chat_id,f"👥 لینک دعوت شما:\n{link}\n\nدعوت‌شده: {total}\nخریدار: {purchased}\nاعتبار: {credit:,} تومان")
        return
    if data.startswith("c:s:"):
        if not user or user["user_type"]!="student" or not db.check_subscription(chat_id): return require_sub(chat_id,msg_id)
        _,_,index=data.split(":",2); action,nav=db.get_state(chat_id)
        if action!="nav_subject": return send(chat_id,"این فهرست منقضی شده است؛ دوباره از منو انتخاب کنید.")
        try: subject=nav["subjects"][int(index)]
        except (ValueError,IndexError,KeyError): return send(chat_id,"گزینه معتبر نیست؛ دوباره از منو انتخاب کنید.")
        kind=nav["kind"]
        chapters=db.list_chapters(kind,user["grade"],user["field"] or "",subject)
        if not chapters:
            send_content_files(chat_id,db.get_notes(kind,user["grade"],user["field"] or "",subject=subject))
            db.clear_state(chat_id); return
        db.set_state(chat_id,"nav_chapter",{"kind":kind,"subject":subject,"chapters":chapters})
        b=[[{"text":"📖 "+ch,"callback_data":f"c:c:{i}"}] for i,ch in enumerate(chapters)]
        b.append([{"text":"🏠 منوی اصلی","callback_data":"m:home"}])
        edit_message(chat_id,msg_id,"فصل موردنظر را انتخاب کنید:",b); return
    if data.startswith("c:c:"):
        if not user or user["user_type"]!="student" or not db.check_subscription(chat_id): return require_sub(chat_id,msg_id)
        _,_,index=data.split(":",2); action,nav=db.get_state(chat_id)
        if action!="nav_chapter": return send(chat_id,"این فهرست منقضی شده است؛ دوباره از منو انتخاب کنید.")
        try: chapter=nav["chapters"][int(index)]
        except (ValueError,IndexError,KeyError): return send(chat_id,"گزینه معتبر نیست؛ دوباره از منو انتخاب کنید.")
        notes=db.get_notes(nav["kind"],user["grade"],user["field"] or "",nav["subject"],chapter)
        db.clear_state(chat_id); send_content_files(chat_id,notes); return
    if data.startswith("c:subject:"):
        if not user or user["user_type"]!="student" or not db.check_subscription(chat_id): return require_sub(chat_id,msg_id)
        _,_,kind,subject=data.split(":",3)
        chapters=db.list_chapters(kind,user["grade"],user["field"] or "",subject)
        if not chapters:
            send_content_files(chat_id,db.get_notes(kind,user["grade"],user["field"] or "",subject=subject)); return
        b=[[{"text":"📖 "+ch,"callback_data":f"c:chapter:{kind}:{subject}:{ch}"}] for ch in chapters]
        b.append([{"text":"🏠 منوی اصلی","callback_data":"m:home"}])
        edit_message(chat_id,msg_id,"فصل موردنظر را انتخاب کنید:",b); return
    if data.startswith("c:chapter:"):
        if not user or user["user_type"]!="student" or not db.check_subscription(chat_id): return require_sub(chat_id,msg_id)
        _,_,kind,subject,chapter=data.split(":",4)
        send_content_files(chat_id,db.get_notes(kind,user["grade"],user["field"] or "",subject,chapter)); return
    if data=="t:done":
        action,payload=db.get_state(chat_id)
        if action not in ("merge","img2pdf") or not payload.get("files"):
            send(chat_id,"فایلی دریافت نشده است."); return
        db.set_state(chat_id,"processing",{"source_action":action,"files":payload["files"]})
        send(chat_id,"⏳ در حال پردازش…")
        ev=set_job(chat_id); FILE_POOL.submit(process_batch,chat_id,action,payload["files"],ev)
        return
    if data.startswith("t:"):
        if not user or user["user_type"]!="free": send(chat_id,"این ابزار فقط برای حساب کاربر آزاد است."); return
        action=data.split(":",1)[1]
        if action in ("merge","img2pdf"):
            db.set_state(chat_id,action,{"files":[]})
            send(chat_id,"فایل‌ها را ارسال کنید؛ پس از پایان، دکمه «اتمام و پردازش» را بزنید.",keyboard=True)
            send_inline(chat_id,"مرحله دریافت فایل",[[{"text":"✅ اتمام و پردازش","callback_data":"t:done"}],[{"text":"❌ لغو","callback_data":"m:home"}]])
        elif action=="split":
            db.set_state(chat_id,"split_wait",{})
            send(chat_id,"فایل PDF را ارسال کنید.")
        elif action=="pdf2img":
            db.set_state(chat_id,"pdf2img_wait",{}); send(chat_id,f"فایل PDF را ارسال کنید؛ سقف پردازش {config.MAX_PDF_PAGES} صفحه است.")
        elif action=="translate":
            db.set_state(chat_id,"translate_wait",{}); send(chat_id,"متن موردنظر برای ترجمه را ارسال کنید. متن دارای واژه رکیک ترجمه نخواهد شد.")
        return
    if admin:
        if data=="a:home": admin_menu(chat_id,msg_id); return
        if data.startswith("a:add:"):
            kind=data.split(":")[2]
            if kind not in ("note","sample"): return
            db.set_state(chat_id,"admin_grade",{"kind":kind})
            b=[[{"text":g,"callback_data":f"a:grade:{g}"} for g in db.GRADES[i:i+3]] for i in range(0,len(db.GRADES),3)]
            edit_message(chat_id,msg_id,"پایه را انتخاب کنید:",b); return
        if data.startswith("a:grade:"):
            grade=data.split(":",2)[2]; act,p=db.get_state(chat_id)
            if grade not in db.GRADES: return
            p.update(grade=grade); db.set_state(chat_id,"admin_field",p)
            if grade in db.SECOND_GRADES:
                b=[[{"text":f,"callback_data":f"a:field:{f}"}] for f in db.FIELDS]
                edit_message(chat_id,msg_id,"رشته را انتخاب کنید:",b)
            else:
                p["field"]=""; db.set_state(chat_id,"admin_subject",p); send(chat_id,"نام درس را ارسال کنید:")
            return
        if data.startswith("a:field:"):
            field=data.split(":",2)[2]; act,p=db.get_state(chat_id)
            if field not in db.FIELDS: return
            p["field"]=field; db.set_state(chat_id,"admin_subject",p); send(chat_id,"نام درس را ارسال کنید:"); return
        if data=="a:manage":
            b=[[{"text":"درسنامه","callback_data":"a:manage:note"}],[{"text":"نمونه‌سؤال","callback_data":"a:manage:sample"}]]
            edit_message(chat_id,msg_id,"نوع محتوا:",b); return
        if data.startswith("a:manage:"):
            kind=data.split(":")[2]; db.set_state(chat_id,"admin_manage_grade",{"kind":kind})
            b=[[{"text":g,"callback_data":f"a:managegrade:{g}"} for g in db.GRADES[i:i+3]] for i in range(0,len(db.GRADES),3)]
            edit_message(chat_id,msg_id,"پایه:",b); return
        if data.startswith("a:managegrade:"):
            grade=data.split(":",2)[2]; act,p=db.get_state(chat_id); p["grade"]=grade
            notes=db.get_notes(p["kind"],grade,None)
            b=[[{"text":f"{n['title']} | {n['subject']} / {n['chapter']}","callback_data":f"a:del:{n['id']}"}] for n in notes[:40]]
            b.append([{"text":"🏠 پنل مدیریت","callback_data":"a:home"}]); edit_message(chat_id,msg_id,"برای حذف، مورد را انتخاب کنید:",b); return
        if data.startswith("a:del:"):
            db.delete_note(int(data.split(":")[2])); send(chat_id,"محتوا حذف شد."); return
        if data=="a:payments":
            rows=db.get_pending_payments()
            if not rows: send(chat_id,"فیش در انتظاری وجود ندارد."); return
            for p in rows:
                send_inline(chat_id,f"فیش #{p['id']} | {p['first_name']} ({p['chat_id']}) | {p['amount']:,}",[[{"text":"تأیید","callback_data":f"a:payok:{p['id']}"},{"text":"رد","callback_data":f"a:payno:{p['id']}"}]])
                if p["receipt_file_id"]:
                    method="sendDocument" if p["receipt_type"]=="document" else "sendPhoto"
                    media_key="document" if method=="sendDocument" else "photo"
                    api(method,chat_id=chat_id,**{media_key:p["receipt_file_id"]})
            return
        if data.startswith("a:payok:") or data.startswith("a:payno:"):
            pid=int(data.split(":")[2]); pay=db.get_payment(pid)
            if not pay or pay["status"]!="pending": send(chat_id,"این پرداخت قبلاً بررسی شده است."); return
            ok=data.startswith("a:payok:"); db.set_payment_status(pid,"approved" if ok else "rejected")
            if ok:
                db.activate_subscription(pay["chat_id"],30); db.mark_referral_purchased(pay["chat_id"])
                send(pay["chat_id"],"✅ پرداخت تأیید شد؛ اشتراک ۳۰روزه شما فعال شد."); main_menu(pay["chat_id"])
            else: send(pay["chat_id"],"پرداخت تأیید نشد. در صورت نیاز با پشتیبانی تماس بگیرید.")
            send(chat_id,"عملیات پرداخت ثبت شد."); return
        if data=="a:stats":
            users=db.get_all_users(); send(chat_id,f"کاربران: {len(users)}\nاشتراک فعال: {sum(1 for u in users if db.check_subscription(u['chat_id']))}"); return


def process_batch(chat_id,action,paths,event):
    tempdir=None
    try:
        if event.is_set(): return
        tempdir=tempfile.mkdtemp(prefix="hamyar_job_")
        out=os.path.join(tempdir,"result.pdf")
        if action=="merge": merge_pdfs(paths,out)
        else: images_to_pdf(paths,out)
        if event.is_set(): return
        send_doc(chat_id,out,"✅ پردازش با موفقیت انجام شد؛ متن PDF قابل انتخاب و کپی باقی می‌ماند.")
    except Exception as e:
        if not event.is_set(): send(chat_id,f"⚠️ پردازش ناموفق بود: {str(e)[:250]}")
    finally:
        for p in paths:
            try: os.remove(p)
            except OSError: pass
        if tempdir: shutil.rmtree(tempdir,ignore_errors=True)
        finish_job(chat_id,event)


def process_split(chat_id,path,start,end,event):
    tempdir=None
    try:
        tempdir=tempfile.mkdtemp(prefix="hamyar_split_"); out=os.path.join(tempdir,"split.pdf")
        split_pdf(path,out,start,end)
        if not event.is_set(): send_doc(chat_id,out,f"✅ صفحات {start} تا {end} جدا شدند؛ متن قابل کپی حفظ شده است.")
    except Exception as e:
        if not event.is_set(): send(chat_id,f"⚠️ {str(e)[:200]}")
    finally:
        try: os.remove(path)
        except OSError: pass
        if tempdir: shutil.rmtree(tempdir,ignore_errors=True)
        finish_job(chat_id,event)


def process_pdf_images(chat_id,path,event):
    tempdir=None
    try:
        tempdir=tempfile.mkdtemp(prefix="hamyar_pdfimg_"); images=pdf_to_images(path,tempdir)
        if not event.is_set():
            for p in images:
                if event.is_set(): break
                send_photo(chat_id,p)
    except Exception as e:
        if not event.is_set(): send(chat_id,f"⚠️ تبدیل PDF ناموفق بود: {str(e)[:200]}")
    finally:
        try: os.remove(path)
        except OSError: pass
        if tempdir: shutil.rmtree(tempdir,ignore_errors=True)
        finish_job(chat_id,event)


def save_incoming_file(chat_id,file_id,suffix):
    path=os.path.join(tempfile.gettempdir(),f"hamyar_{chat_id}_{time.time_ns()}{suffix}")
    if download_file(file_id,path): return path
    return None


def handle_message(m):
    chat=m.get("chat") or {}; cid=chat.get("id"); mid=m.get("message_id")
    if not cid: return
    db.save_user(cid,chat.get("first_name", ""),chat.get("username", ""))
    user=db.get_user(cid)
    if user and user["is_blocked"]: return
    txt=(m.get("text") or "").strip()
    if txt.startswith("/start"):
        parts=txt.split(maxsplit=1)
        if len(parts)>1 and parts[1].startswith("ref_"):
            try: db.add_referral(int(parts[1][4:]),cid)
            except ValueError: pass
        if user["user_type"] not in ("student","free") or (not user["grade"] and user["user_type"]=="student"):
            start_flow(cid); return
        main_menu(cid); return
    if txt in ("🏠 منوی اصلی","منوی اصلی","/menu","/cancel"):
        cancel_job(cid); main_menu(cid); return
    if is_admin(cid) and txt=="/admin": admin_menu(cid); return
    action,payload=db.get_state(cid)
    if action=="receipt_wait":
        doc=m.get("document"); photos=m.get("photo")
        file_id=(doc or {}).get("file_id") or (photos[-1].get("file_id") if photos else None)
        if not file_id: send(cid,"لطفاً تصویر یا فایل فیش را ارسال کنید."); return
        receipt_type="document" if doc else "photo"
        pid=db.add_payment(cid,config.SUBSCRIPTION_PRICE,file_id,receipt_type); db.clear_state(cid)
        send(cid,f"فیش شما ثبت شد (#{pid}) و پس از بررسی مدیر نتیجه اعلام می‌شود.")
        if config.ADMIN_ID:
            send_inline(config.ADMIN_ID,f"پرداخت #{pid} از سوی {user['first_name']} ({cid})",[[{"text":"تأیید","callback_data":f"a:payok:{pid}"},{"text":"رد","callback_data":f"a:payno:{pid}"}]])
        else:
            print(f"[PAYMENT] Admin is not configured; pending payment #{pid}",flush=True)
        return
    if action in ("merge","img2pdf"):
        if m.get("photo") and action=="img2pdf":
            file_id=m["photo"][-1]["file_id"]; suffix=".jpg"
        elif m.get("document") and action=="merge":
            doc=m["document"]
            if "pdf" not in (doc.get("mime_type") or "").lower(): send(cid,"برای ادغام فقط فایل PDF ارسال کنید."); return
            file_id=doc["file_id"]; suffix=".pdf"
        else: send(cid,"فایل عکس یا PDF ارسال کنید."); return
        path=save_incoming_file(cid,file_id,suffix)
        if not path: send(cid,"دریافت فایل ناموفق بود."); return
        payload.setdefault("files",[])
        if action=="img2pdf" and len(payload["files"])>=config.MAX_PDF_PAGES:
            try: os.remove(path)
            except OSError: pass
            send(cid,f"حداکثر {config.MAX_PDF_PAGES} عکس در هر PDF مجاز است."); return
        payload["files"].append(path); db.set_state(cid,action,payload)
        send(cid,f"📥 فایل {len(payload['files'])} دریافت شد. برای شروع پردازش، «اتمام و پردازش» را بزنید.")
        return
    if action=="split_wait" and m.get("document"):
        doc=m["document"]
        if "pdf" not in (doc.get("mime_type") or "").lower(): send(cid,"فقط PDF ارسال کنید."); return
        path=save_incoming_file(cid,doc["file_id"],".pdf")
        if not path: send(cid,"دریافت PDF ناموفق بود."); return
        db.set_state(cid,"split_range",{"path":path})
        send(cid,"بازه صفحات را به شکل «از-تا» ارسال کنید؛ مثال: 2-5")
        return
    if action=="split_range" and txt:
        match=re.fullmatch(r"\s*(\d+)\s*[-–]\s*(\d+)\s*",txt)
        if not match: send(cid,"قالب نامعتبر است. مانند 2-5 ارسال کنید."); return
        start,end=map(int,match.groups()); path=payload["path"]
        db.set_state(cid,"processing",{})
        send(cid,"⏳ در حال پردازش…")
        ev=set_job(cid); FILE_POOL.submit(process_split,cid,path,start,end,ev); return
    if action=="pdf2img_wait" and m.get("document"):
        doc=m["document"]
        if "pdf" not in (doc.get("mime_type") or "").lower(): send(cid,"فقط PDF ارسال کنید."); return
        path=save_incoming_file(cid,doc["file_id"],".pdf")
        if not path: send(cid,"دریافت فایل ناموفق بود."); return
        db.clear_state(cid); send(cid,"⏳ در حال پردازش PDF…")
        ev=set_job(cid); FILE_POOL.submit(process_pdf_images,cid,path,ev); return
    if action=="translate_wait" and txt:
        db.clear_state(cid); send(cid,"⏳ در حال پردازش ترجمه…")
        ev=set_job(cid)
        def translate_job():
            try:
                result=translate_text(txt)
                if not ev.is_set(): send(cid,"🌐 ترجمه:\n\n"+result)
            except Exception as e:
                if not ev.is_set(): send(cid,f"⚠️ {str(e)[:300]}")
            finally:
                finish_job(cid,ev)
        FILE_POOL.submit(translate_job); return
    if action=="admin_subject" and is_admin(cid) and txt:
        payload["subject"]=txt; db.set_state(cid,"admin_chapter",payload); send(cid,"نام فصل را ارسال کنید:"); return
    if action=="admin_chapter" and is_admin(cid) and txt:
        payload["chapter"]=txt; db.set_state(cid,"admin_file",payload); send(cid,"فایل PDF درسنامه/نمونه‌سؤال را ارسال کنید:"); return
    if action=="admin_file" and is_admin(cid) and m.get("document"):
        doc=m["document"]
        if "pdf" not in (doc.get("mime_type") or "").lower(): send(cid,"فقط فایل PDF ارسال کنید."); return
        payload["file_id"]=doc["file_id"]; db.set_state(cid,"admin_title",payload); send(cid,"عنوان محتوا را ارسال کنید:"); return
    if action=="admin_title" and is_admin(cid) and txt:
        db.add_note(txt,payload["kind"],payload["grade"],payload.get("field",""),payload["file_id"],"document",cid,payload.get("subject",""),payload.get("chapter",""))
        db.clear_state(cid); send(cid,"✅ محتوا ثبت شد."); admin_menu(cid); return
    if txt:
        send(cid,"برای استفاده از همیار، از دکمه‌های منو استفاده کنید. پیام‌های خارج از منو پردازش نمی‌شوند.")
        return
    if m.get("photo") or m.get("document"):
        send(cid,"برای دریافت فایل ابتدا ابزار مربوط را از منو انتخاب کنید.")


def daily_scheduler():
    last_day=None
    while True:
        try:
            now=datetime.now(TEHRAN)
            for row in db.users_due_reminder():
                cid=row["chat_id"]
                result=send(cid,"⏰ فقط ۳ روز تا پایان اشتراک همیار باقی مانده است. برای تمدید از منوی پرداخت اشتراک اقدام کنید.")
                if result.get("ok"): db.mark_reminded(cid)
            today=now.date().isoformat()
            if now.hour==8 and last_day!=today:
                daily_text=db.get_daily_motivation(today) or "🌱 هر روز فرصتی تازه برای پیشرفت است."
                videos=sorted([p for p in VIDEO_DIR.glob("*") if p.suffix.lower()==".mp4"]) if VIDEO_DIR.exists() else []
                daily_video=videos[now.date().toordinal()%len(videos)] if videos else None
                for u in db.get_approved_users():
                    cid=u["chat_id"]
                    if db.was_sent_today(cid,"morning"): continue
                    try:
                        result=send(cid,"🌱 پیام انگیزشی امروز\n\n"+daily_text+"\n\n"+countdown_text(u))
                        if result.get("ok"):
                            if daily_video: send_video(cid,str(daily_video),"🎬 انگیزشی روز")
                            db.mark_sent_today(cid,"morning")
                    except Exception: traceback.print_exc()
                last_day=today
        except Exception: traceback.print_exc()
        time.sleep(30)


def _drain_user_updates(chat_id):
    while True:
        with USER_POOLS_LOCK:
            pending=USER_QUEUES.get(chat_id)
            if not pending:
                USER_QUEUES.pop(chat_id,None)
                USER_RUNNING.discard(chat_id)
                return
            fn,payload=pending.popleft()
        fn(payload)


def submit_user_update(chat_id,fn,payload):
    # Per-chat ordering, with a shared worker pool so distinct chats run concurrently.
    with USER_POOLS_LOCK:
        pending=USER_QUEUES.setdefault(chat_id,deque())
        pending.append((fn,payload))
        if chat_id not in USER_RUNNING:
            USER_RUNNING.add(chat_id)
            UPDATE_POOL.submit(_drain_user_updates,chat_id)


def poll_loop():
    offset=0
    print("Hamyar polling started",flush=True)
    try:
        api("deleteWebhook",drop_pending_updates=False)
    except Exception: pass
    while True:
        try:
            result=api("getUpdates",offset=offset,timeout=config.POLL_TIMEOUT,limit=100,allowed_updates=["message","callback_query"])
            if not result.get("ok"):
                time.sleep(2); continue
            for update in result.get("result",[]):
                offset=max(offset,int(update["update_id"])+1)
                if update.get("callback_query"):
                    q=update["callback_query"]
                    cid=((q.get("message") or {}).get("chat") or {}).get("id")
                    if cid: submit_user_update(cid,safe_callback,q)
                elif update.get("message"):
                    m=update["message"]; cid=(m.get("chat") or {}).get("id")
                    if cid: submit_user_update(cid,safe_message,m)
        except Exception:
            traceback.print_exc(); time.sleep(2)


def safe_message(m):
    try: handle_message(m)
    except Exception: print("[MESSAGE ERROR]",flush=True); traceback.print_exc()


def safe_callback(c):
    try: handle_callback(c)
    except Exception: print("[CALLBACK ERROR]",flush=True); traceback.print_exc()


def load_motivations():
    if not MOTIVATION_FILE.exists():
        print("[MOTIVATION] angiz.txt missing; create it beside main.py",flush=True); return
    db.clear_motivations()
    with MOTIVATION_FILE.open("r",encoding="utf-8-sig") as f:
        for line in f:
            line=line.strip()
            if line and not line.startswith("#"): db.add_motivation(line)
    print(f"[MOTIVATION] loaded {len(db.list_motivations())} entries",flush=True)


if __name__=="__main__":
    if not config.BOT_TOKEN: raise RuntimeError("BOT_TOKEN environment variable is required")
    db.init_db(); load_motivations()
    threading.Thread(target=poll_loop,daemon=True,name="polling").start()
    threading.Thread(target=daily_scheduler,daemon=True,name="scheduler").start()
    app.run(host="0.0.0.0",port=int(os.getenv("PORT","10000")),threaded=True)
