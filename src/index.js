const API = "https://api.splus.ir/bot";
const FASTSAVER = "https://api.fastsaver.io/v1/fetch";
const MAX_YOUTUBE_DURATION = 20 * 60;
const FREE_LIMIT = 20;
// Process-local memory only: data is temporary and may reset between Worker isolates.
const USERS = new Map();
const QUOTAS = new Map();
const ACTIVITY = new Map();
const MESSAGE_LOGS = new Map();
const MAX_VIDEO = 50 * 1024 * 1024;
const MAX_PHOTO = 10 * 1024 * 1024;

const BTN_PRICES = "💰 نرخ دلار و طلا";
const BTN_CREATOR = "👨‍💻 اطلاعات سازنده";
const BTN_BACK = "🔙 بازگشت به منو";
const MAIN_MENU = {
  keyboard: [[{text: BTN_PRICES}], [{text: BTN_CREATOR}]],
  resize_keyboard: true,
  one_time_keyboard: false
};

function json(data, status=200) {
  return new Response(JSON.stringify(data), {
    status, headers: {"content-type":"application/json; charset=utf-8"}
  });
}
function text(data, status=200) {
  return new Response(data, {status, headers: {"content-type":"text/plain; charset=utf-8"}});
}
function tehranDate() {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone:"Asia/Tehran", year:"numeric", month:"2-digit", day:"2-digit"
  }).format(new Date());
}
function tehranDateTime() {
  return new Intl.DateTimeFormat("fa-IR", {
    timeZone:"Asia/Tehran", dateStyle:"full", timeStyle:"medium"
  }).format(new Date());
}
function greeting() {
  const h = Number(new Intl.DateTimeFormat("en-US", {
    timeZone:"Asia/Tehran", hour:"2-digit", hourCycle:"h23"
  }).format(new Date()));
  if (h >= 5 && h < 12) return "صبح بخیر";
  if (h >= 12 && h < 17) return "ظهر بخیر";
  if (h >= 17 && h < 21) return "عصر بخیر";
  return "شب بخیر";
}
function normalizeInstagram(link) {
  return link.trim().replace(/[.,!?،؛)\]}>\"']+$/g, "").split("?")[0].split("#")[0]
    .replace(/^(?!https?:\/\/)/i, "https://");
}
function extractInstagramLinks(value) {
  const re = /(?:https?:\/\/)?(?:www\.)?instagram\.com\/(?:reel|reels|p|tv|stories)\/[^\s<>"']+/ig;
  return [...new Set([...(value || "").matchAll(re)].map(m => normalizeInstagram(m[0])))];
}
function isInstagram(value) {
  return /(?:https?:\/\/)?(?:www\.)?instagram\.com\/(?:reel|reels|p|tv|stories)\//i.test(value || "");
}
function extractYouTubeUrl(value) {
  const match = String(value || "").match(/https?:\/\/(?:www\.|m\.)?(?:youtube\.com\/(?:watch\?v=[\w-]+|shorts\/[\w-]+|live\/[\w-]+)|youtu\.be\/[\w-]+)/i);
  return match ? match[0].replace(/[.,!?،؛)\]}>\"']+$/g, "") : null;
}
async function splus(env, method, params={}) {
  const res = await fetch(`${API}${env.BOT_TOKEN}/${method}`, {
    method:"POST",
    headers:{"content-type":"application/json"},
    body:JSON.stringify(params)
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) return {ok:false, description:`HTTP ${res.status}`, ...body};
  return body;
}
async function send(env, chat_id, message, reply_to_message_id=null, reply_markup=null) {
  const p = {chat_id, text:message};
  if (reply_to_message_id) p.reply_to_message_id = reply_to_message_id;
  if (reply_markup) p.reply_markup = reply_markup;
  return splus(env, "sendMessage", p);
}
async function deleteMessage(env, chat_id, message_id) {
  return splus(env, "deleteMessage", {chat_id, message_id});
}
async function ensureUser(env, chat) {
  const id = String(chat.id);
  const old = USERS.get(id);
  USERS.set(id, {
    chat_id:id, first_name:chat.first_name || old?.first_name || "",
    username:chat.username || old?.username || "", is_blocked:old?.is_blocked || false,
    created_at:old?.created_at || new Date().toISOString()
  });
  return !old;
}
async function userBlocked(env, id) { return !!USERS.get(String(id))?.is_blocked; }
function quotaKey(id) { return `${String(id)}:${tehranDate()}`; }
async function quotaUsed(env, id) { return QUOTAS.get(quotaKey(id)) || 0; }
async function consumeQuota(env, id) {
  const key = quotaKey(id), used = QUOTAS.get(key) || 0;
  if (used >= FREE_LIMIT) return false;
  QUOTAS.set(key, used + 1);
  return true;
}
async function refundQuota(env, id) {
  const key = quotaKey(id);
  QUOTAS.set(key, Math.max(0, (QUOTAS.get(key) || 0) - 1));
}
async function remaining(env, id) { return Math.max(0, FREE_LIMIT - await quotaUsed(env,id)); }
async function logMessage(env, id, value) {
  const key=String(id), list=MESSAGE_LOGS.get(key) || [];
  list.unshift({message_text:String(value || "").slice(0,500),created_at:new Date().toISOString()});
  MESSAGE_LOGS.set(key,list.slice(0,100));
}
function logActivity(id, url) {
  const key=String(id), list=ACTIVITY.get(key) || [];
  list.unshift({url,created_at:new Date().toISOString()});
  ACTIVITY.set(key,list.slice(0,100));
}
async function prices() {
  try {
    const r = await fetch("https://call1.tgju.org/ajax.json", {
      headers:{"user-agent":"Mozilla/5.0"}
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const c = (await r.json()).current || {};
    const find = (...keys) => {
      for (const k of keys) if (c[k]?.p && c[k].p !== "0") return c[k].p;
      return "—";
    };
    return `💰 قیمت‌های لحظه‌ای
───────────────
💵 دلار: ${find("price_dollar_rl","dollar_rl")} ریال
───────────────
🥇 گرم طلا: ${find("geram18")} ریال
🪙 سکه: ${find("sekke_emami","sekee")} ریال
🪙 نیم: ${find("sekke_nim","nim")} ریال
🪙 ربع: ${find("sekke_rob","rob")} ریال
───────────────
🕐 ${tehranDateTime()}`;
  } catch (e) {
    console.log("PRICE_ERROR", String(e));
    return "⚠️ دریافت قیمت‌ها در حال حاضر امکان‌پذیر نیست.";
  }
}
async function fetchFastSaver(env, url) {
  const r = await fetch(`${FASTSAVER}?url=${encodeURIComponent(url)}`, {
    headers:{"X-Api-Key":env.FASTSAVER_API_KEY}
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok || !body.ok) {
    throw new Error(body.detail || body.error || body.message || `FastSaver HTTP ${r.status}`);
  }
  return body;
}
function classify(data) {
  const general = data.caption || data.title || "";
  if (data.type === "album") {
    return (data.items || []).filter(x => x.download_url).map((x,i) => ({
      url:x.download_url, type:x.type || "video", caption:x.caption || (i===0 ? general : "")
    }));
  }
  if (data.download_url) {
    return [{url:data.download_url, type:(data.type==="image" || data.type==="photo")?"image":"video", caption:general}];
  }
  return [];
}
async function sendMedia(env, chatId, item, replyId) {
  const video = item.type === "video";
  const limit = video ? MAX_VIDEO : MAX_PHOTO;
  const kind = video ? "ویدیو" : "تصویر";
  const media = await fetch(item.url, {headers:{"user-agent":"Mozilla/5.0"}});
  if (!media.ok) throw new Error(`خطای دریافت فایل: HTTP ${media.status}`);
  const contentType = (media.headers.get("content-type") || "").toLowerCase();
  if (contentType && !(video ? contentType.startsWith("video/") || contentType.includes("octet-stream")
                                  : contentType.startsWith("image/") || contentType.includes("octet-stream"))) {
    throw new Error(`نوع فایل دریافتی با ${kind} هم‌خوانی ندارد.`);
  }
  const declared = Number(media.headers.get("content-length") || 0);
  if (declared > limit) throw new Error(`حجم ${kind} بیش از ${limit/1024/1024} مگابایت است.`);
  const bytes = await media.arrayBuffer();
  if (!bytes.byteLength) throw new Error(`فایل ${kind} خالی است.`);
  if (bytes.byteLength > limit) throw new Error(`حجم ${kind} بیش از ${limit/1024/1024} مگابایت است.`);
  const form = new FormData();
  form.set("chat_id", String(chatId));
  if (item.caption) form.set("caption", String(item.caption).slice(0,1000));
  if (replyId) form.set("reply_to_message_id", String(replyId));
  const mime = contentType.startsWith(video ? "video/" : "image/")
    ? contentType.split(";")[0] : (video ? "video/mp4" : "image/jpeg");
  form.set(video ? "video" : "photo", new File([bytes], video ? "video.mp4" : "photo.jpg", {type:mime}));
  const r = await fetch(`${API}${env.BOT_TOKEN}/${video ? "sendVideo" : "sendPhoto"}`, {
    method:"POST", body:form
  });
  const result = await r.json().catch(() => ({}));
  if (!r.ok || !result.ok) throw new Error(result.description || `ارسال ${kind} ناموفق بود.`);
  return result;
}
async function processInstagram(env, chatId, url, messageId) {
  if (!(await consumeQuota(env, chatId))) {
    await send(env, chatId,
      `⛔ سهمیه دانلود امروز شما تمام شده است.\n\n🔋 محدودیت روزانه: ${FREE_LIMIT} دانلود\n🕛 سهمیه در ساعت ۰۰:۰۰ به وقت تهران شارژ می‌شود.`,
      messageId, MAIN_MENU);
    return;
  }
  let success = false;
  try {
    const progress = await send(env, chatId, "📥 در حال دریافت و ارسال محتوا...", messageId);
    const progressId = progress?.result?.message_id;
    const data = await fetchFastSaver(env, url);
    const items = classify(data);
    if (!items.length) throw new Error("محتوایی برای این لینک پیدا نشد.");
    for (const item of items) await sendMedia(env, chatId, item, messageId);
    success = true;
    logActivity(chatId, url);
    await send(env, chatId,
      `✅ دریافت و ارسال محتوا با موفقیت انجام شد.\n\n🔋 سهمیه باقی‌مانده امروز: ${await remaining(env,chatId)} از ${FREE_LIMIT}`,
      messageId, MAIN_MENU);
    if (progressId) await deleteMessage(env, chatId, progressId);
  } catch (e) {
    await refundQuota(env, chatId);
    console.log("INSTAGRAM_ERROR", String(e));
    await send(env, chatId,
      `⚠️ دریافت یا ارسال محتوا ناموفق بود.\n${String(e.message || e).slice(0,500)}\nسهمیه دانلود شما کسر نشد.\n\n🔁 لطفاً دوباره تلاش کنید.`,
      messageId, MAIN_MENU);
  }
}

// YouTube flow via FastSaver API. Use only videos the requester owns or is authorized to download.
async function fastSaverYouTubeInfo(env, url) {
  const endpoint = `https://api.fastsaver.io/v1/youtube/info?url=${encodeURIComponent(url)}`;
  const response = await fetch(endpoint, {headers:{"X-Api-Key":env.FASTSAVER_API_KEY}});
  const body = await response.json().catch(() => ({}));
  if (!response.ok || !body.ok) {
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
    throw new Error(detail || `FastSaver info HTTP ${response.status}`);
  }
  return body;
}
async function fastSaverYouTubeDownload(env, url, format) {
  const response = await fetch("https://api.fastsaver.io/v1/youtube/download", {
    method:"POST",
    headers:{"X-Api-Key":env.FASTSAVER_API_KEY,"content-type":"application/json"},
    body:JSON.stringify({url, format})
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || !body.ok) {
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body);
    throw new Error(detail || `FastSaver download HTTP ${response.status}`);
  }
  return body;
}
async function processYouTube(env, chatId, url, messageId) {
  if (!env.FASTSAVER_API_KEY) {
    await send(env, chatId, "⚠️ کلید FASTSAVER_API_KEY در تنظیمات Worker ثبت نشده است.", messageId, MAIN_MENU);
    return;
  }
  if (!(await consumeQuota(env, chatId))) {
    await send(env, chatId,
      `⛔ سهمیه دانلود امروز شما تمام شده است.\n\n🔋 محدودیت روزانه: ${FREE_LIMIT} دانلود\n🕛 سهمیه در ساعت ۰۰:۰۰ به وقت تهران شارژ می‌شود.`,
      messageId, MAIN_MENU);
    return;
  }
  let progressId = null;
  try {
    const progress = await send(env, chatId, "🔎 در حال بررسی مدت و حجم ویدئو...", messageId);
    progressId = progress?.result?.message_id || null;

    const info = await fastSaverYouTubeInfo(env, url);
    if (info.is_post) throw new Error("این لینک پست انجمن یوتیوب است، نه ویدئوی معمولی؛ فعلاً فقط ویدئوهای معمولی پشتیبانی می‌شوند.");
    const duration = Number(info.duration);
    if (!Number.isFinite(duration) || duration < 0) throw new Error("مدت‌زمان ویدئو از FastSaver دریافت نشد.");
    if (duration > MAX_YOUTUBE_DURATION) throw new Error("⛔ مدت ویدئو بیشتر از ۲۰ دقیقه است؛ دانلود و ارسال انجام نمی‌شود.");

    const formats = Array.isArray(info.formats) ? info.formats : [];
    const findFormat = (name) => formats.find(x => String(x.format || "").toLowerCase() === name && (x.type === "video" || !x.type));
    const f720 = findFormat("720p");
    const f480 = findFormat("480p");
    const size720 = Number(f720?.filesize || 0);
    const size480 = Number(f480?.filesize || 0);
    let selected = null;
    if (f720 && (!size720 || size720 <= MAX_VIDEO)) selected = "720p";
    else if (f480 && (!size480 || size480 <= MAX_VIDEO)) selected = "480p";

    if (!selected) {
      const biggestKnown = Math.max(size720, size480);
      const sizeText = biggestKnown ? `${(biggestKnown / 1024 / 1024).toFixed(1)} مگابایت` : "بیش از ۵۰ مگابایت یا نامشخص";
      await refundQuota(env, chatId);
      await send(env, chatId,
        `⚠️ حجم ویدئو در کیفیت‌های ۷۲۰ و ۴۸۰ مناسب ارسال نیست.\nحجم گزارش‌شده: ${sizeText}\n\nبه همین دلیل هیچ فایلی آپلود نشد و سهمیه شما کسر نشد.`,
        messageId, MAIN_MENU);
      return;
    }

    const downloaded = await fastSaverYouTubeDownload(env, url, selected);
    const actualDuration = Number(downloaded.duration || duration);
    if (actualDuration > MAX_YOUTUBE_DURATION) throw new Error("⛔ مدت ویدئو بیشتر از ۲۰ دقیقه است؛ ارسال انجام نمی‌شود.");
    if (!downloaded.download_url) throw new Error("FastSaver لینک مستقیم فایل را برنگرداند.");

    const selectedFormat = selected;
    await sendMedia(env, chatId, {
      url:downloaded.download_url, type:"video",
      caption:String(info.title || downloaded.filename || `ویدئوی یوتیوب (${selectedFormat})`).slice(0,900)
    }, messageId);
    logActivity(chatId, url);
    await send(env, chatId,
      `✅ ویدئو با کیفیت ${selectedFormat} ارسال شد.\n\n🔋 سهمیه باقی‌مانده امروز: ${await remaining(env,chatId)} از ${FREE_LIMIT}`,
      messageId, MAIN_MENU);
  } catch (e) {
    await refundQuota(env, chatId);
    console.log("YOUTUBE_ERROR", String(e));
    const message = String(e.message || e);
    const friendly = /بیش از 50|بیش از ۵۰|حجم .*بیش/i.test(message)
      ? `⚠️ حجم فایل از سقف ۵۰ مگابایت بیشتر است؛ آپلود انجام نشد.\n${message}`
      : `⚠️ دریافت یا ارسال ویدئو ناموفق بود.\n${message.slice(0,400)}`;
    await send(env, chatId, `${friendly}\nسهمیه دانلود شما کسر نشد.`, messageId, MAIN_MENU);
  } finally {
    if (progressId) await deleteMessage(env, chatId, progressId);
  }
}

async function adminCommand(env, chatId, value, messageId) {
  if (value === "/users") {
    const users=[...USERS.values()].slice(-50);
    const lines=["👥 کاربران حاضر در حافظه Worker","───────────────",`تعداد فعلی: ${USERS.size}`];
    for (const u of users) lines.push(`${u.is_blocked ? "🚫":"✅"} ${u.first_name || "بدون نام"} | ID: ${u.chat_id} | باقی‌مانده: ${await remaining(env,u.chat_id)}`);
    await send(env,chatId,lines.join("\n"),messageId); return true;
  }
  if (value.startsWith("/block ") || value.startsWith("/unblock ")) {
    const [cmd,id]=value.split(/\s+/,2), user=USERS.get(id);
    if (!/^\d+$/.test(id || "")) await send(env,chatId,"شناسه کاربر معتبر نیست.",messageId);
    else if (!user) await send(env,chatId,"⚠️ کاربر در حافظه فعلی پیدا نشد.",messageId);
    else { user.is_blocked=cmd==="/block"; await send(env,chatId,"✅ انجام شد.",messageId); }
    return true;
  }
  if (value.startsWith("/send ")) {
    const p=value.match(/^\/send\s+(\d+)\s+([\s\S]+)$/);
    if (!p) await send(env,chatId,"فرمت: /send chatid متن پیام",messageId);
    else { const r=await send(env,p[1],p[2]); await send(env,chatId,r.ok?"✅ پیام ارسال شد.":"⚠️ ارسال ناموفق بود.",messageId); }
    return true;
  }
  if (value.startsWith("/all ")) {
    const body=value.slice(5).trim();
    if (!body) { await send(env,chatId,"فرمت: /all متن پیام",messageId); return true; }
    const users=[...USERS.values()].filter(u=>!u.is_blocked).slice(0,80);
    let ok=0,fail=0;
    for (const u of users) { const r=await send(env,u.chat_id,body); if(r.ok)ok++;else fail++; }
    await send(env,chatId,`📤 ارسال همگانی (کاربران شناخته‌شده در حافظه فعلی)\n✅ موفق: ${ok}\n⚠️ ناموفق: ${fail}`,messageId);
    return true;
  }
  if (value.startsWith("/factor ")) {
    const id=value.split(/\s+/)[1];
    if (!/^\d+$/.test(id || "")) await send(env,chatId,"فرمت: /factor chatid",messageId);
    else {
      const a=(ACTIVITY.get(id)||[]).slice(0,30), m=(MESSAGE_LOGS.get(id)||[]).slice(0,30);
      const lines=[`📊 فعالیت ثبت‌شده در حافظه فعلی کاربر ${id}`,"───────────────",`📥 دانلودها (${a.length}):`,...(a.length?a.map(x=>`• ${x.created_at} — ${x.url.slice(0,60)}`):["• بدون دانلود"]),"───────────────",`✍️ پیام‌ها (${m.length}):`,...(m.length?m.map(x=>`• ${x.created_at} — ${x.message_text.slice(0,60)}`):["• بدون پیام"])];
      await send(env,chatId,lines.join("\n").slice(0,3500),messageId);
    }
    return true;
  }
  return false;
}
async function handleMessage(env, message) {
  const chat = message.chat || {};
  const chatId = chat.id;
  const messageId = message.message_id;
  const value = (message.text || "").trim();
  if (chatId == null || messageId == null || !value) return;
  const isNew = await ensureUser(env,chat);
  if (await userBlocked(env,chatId) && String(chatId)!==String(env.ADMIN_ID)) {
    await send(env,chatId,"⛔ دسترسی شما به ربات مسدود شده است.",messageId); return;
  }
  if (!value.startsWith("/")) await logMessage(env,chatId,value);
  if (String(chatId)===String(env.ADMIN_ID) && env.ADMIN_ID) {
    if (await adminCommand(env,chatId,value,messageId)) return;
  }
  const youtubeUrl = extractYouTubeUrl(value);
  if (youtubeUrl) { await processYouTube(env, chatId, youtubeUrl, messageId); return; }
  if (isInstagram(value)) {
    const links = extractInstagramLinks(value);
    if (!links.length) { await send(env,chatId,"⚠️ لینک اینستاگرام معتبر تشخیص داده نشد.",messageId,MAIN_MENU); return; }
    for (const link of links) await processInstagram(env,chatId,link,messageId);
    return;
  }
  if (value.startsWith("/start")) {
    const rem = await remaining(env,chatId);
    const name = chat.first_name || "دوست عزیز";
    const welcome = isNew
      ? `${greeting()} ${name} عزیز 🌟\nبه ربات خوش آمدید!\n🕐 ${tehranDateTime()}\n───────────────\n🆓 سهمیه امروز: ${rem} از ${FREE_LIMIT} دانلود\n\n💡 لینک محتوای عمومی اینستاگرام یا لینک ویدئوی یوتیوبِ متعلق به خودتان/دارای مجوز را ارسال کنید تا بررسی شود.\n\nاز منوی زیر هم می‌توانید استفاده کنید:`
      : `سلام دوباره ${name} 👋\n🆓 سهمیه امروز: ${rem} از ${FREE_LIMIT} دانلود\n\n💡 لینک اینستاگرام یا ویدئوی یوتیوبِ مجاز را ارسال کنید تا بررسی شود.`;
    await send(env,chatId,welcome,messageId,MAIN_MENU); return;
  }
  if (value===BTN_BACK) { await send(env,chatId,"🏠 به منوی اصلی بازگشتید.",messageId,MAIN_MENU); return; }
  if (value===BTN_PRICES) { await send(env,chatId,await prices(),messageId,MAIN_MENU); return; }
  if (value===BTN_CREATOR) {
    await send(env,chatId,"👨‍💻 اطلاعات سازنده\n───────────────\nتوسعه‌دهنده: @akh_133\n📩 ارتباط و پشتیبانی: @akh_133\n───────────────",messageId,MAIN_MENU); return;
  }
  await send(env,chatId,"⚠️ لطفاً یکی از گزینه‌های منو را انتخاب کنید.\n\n💡 برای دریافت محتوا، لینک اینستاگرام یا ویدئوی یوتیوبِ مجاز را ارسال کنید.",messageId,MAIN_MENU);
}
export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/" || url.pathname === "/health") {
      return json({ok:true,service:"soroush-cloudflare-worker",time:new Date().toISOString()});
    }
    if (url.pathname === "/setup" && request.method === "GET") {
      const key = url.searchParams.get("key");
      if (!env.SETUP_SECRET || key !== env.SETUP_SECRET) return text("Forbidden",403);
      if (!env.BOT_TOKEN || !env.WEBHOOK_SECRET) return text("Missing BOT_TOKEN or WEBHOOK_SECRET",500);
      const webhookUrl = `${url.origin}/webhook/${env.WEBHOOK_SECRET}`;
      const result = await splus(env,"setWebhook",{url:webhookUrl});
      return json({webhook_url:webhookUrl,api_result:result},result.ok?200:502);
    }
    if (url.pathname === `/webhook/${env.WEBHOOK_SECRET}` && request.method === "POST") {
      let update;
      try { update = await request.json(); } catch { return text("Invalid JSON",400); }
      const message = update.message || update.edited_message;
      if (message) {
        try { await handleMessage(env,message); }
        catch (e) {
          console.log("HANDLE_ERROR",String(e));
          const chatId = message.chat?.id;
          if (chatId != null) await send(env,chatId,"⚠️ خطای داخلی رخ داد. لطفاً دوباره تلاش کنید.",message.message_id,MAIN_MENU);
        }
      }
      return json({ok:true});
    }
    return text("Not found",404);
  }
};
