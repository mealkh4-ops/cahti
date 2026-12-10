import re
import translators as ts

# Conservative multilingual profanity screen; blocks rather than forwarding abusive text.
BAD_WORDS={
 "fa":["کیر","کسکش","کصکش","جنده","مادرجنده","حرومزاده","fuck","shit","bitch","asshole","motherfucker"],
}

def contains_profanity(text):
    text=text.lower().replace("ك","ک").replace("ي","ی").replace("ۀ","ه")
    normalized=re.sub(r"[\W_ـ]+","",text,flags=re.UNICODE)
    for word in BAD_WORDS["fa"]:
        w=re.sub(r"[\u200c\sـ]+","",word.lower())
        if w and w in normalized: return True
    return False


def translate_text(text,target="fa"):
    if contains_profanity(text):
        raise ValueError("متن شامل واژه نامناسب است؛ لطفاً متن را ویرایش و دوباره ارسال کنید.")
    if len(text)>4500: raise ValueError("متن بیش از حد طولانی است. حداکثر ۴۵۰۰ نویسه ارسال کنید.")
    errors=[]
    for service in ("google","bing"):
        try:
            result=ts.translate_text(text,translator=service,from_language="auto",to_language=target)
            if result and result.strip():
                if contains_profanity(result):
                    raise ValueError("خروجی ترجمه شامل واژه نامناسب تشخیص داده شد و ارسال نشد.")
                return result
        except ValueError:
            raise
        except Exception as exc:
            errors.append(str(exc))
    raise RuntimeError("سرویس ترجمه فعلاً پاسخ‌گو نیست؛ کمی بعد دوباره تلاش کنید.")
