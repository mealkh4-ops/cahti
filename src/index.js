import { Jimp, BlendMode, intToRGBA, rgbaToInt } from 'jimp';

const API_ROOT = 'https://api.splus.ir/bot';
const FILE_ROOT = 'https://api.splus.ir/file/bot';
const MENU = 'لطفاً حالت پردازش را انتخاب کنید:\n\n1️⃣ فقط واترمارک (بدون تغییر رنگ و نور)\n2️⃣ واترمارک + فیلتر (کنتراست +۱۰٪، اشباع +۱۵٪، روشنایی +۱۰٪)\n\nعدد ۱ یا ۲ را بفرستید.';

function api(env, method) { return `${API_ROOT}${env.SOROUSH_BOT_TOKEN}/${method}`; }
async function callApi(env, method, body) {
  const r = await fetch(api(env, method), { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  const data = await r.json();
  if (!r.ok || data.ok === false) throw new Error(`${method}: ${JSON.stringify(data)}`);
  return data.result;
}
async function sendText(env, chatId, text) { return callApi(env, 'sendMessage', { chat_id: chatId, text }); }
async function getSession(env, id) { return await env.SESSIONS.get(`u:${id}`, 'json'); }
async function putSession(env, id, value) { await env.SESSIONS.put(`u:${id}`, JSON.stringify(value), { expirationTtl: 86400 }); }
async function clearSession(env, id) { await env.SESSIONS.delete(`u:${id}`); }

async function getFileBytes(env, fileId) {
  const meta = await callApi(env, 'getFile', { file_id: fileId });
  if (!meta?.file_path) throw new Error('getFile did not return file_path');
  const r = await fetch(`${FILE_ROOT}${env.SOROUSH_BOT_TOKEN}/${meta.file_path}`);
  if (!r.ok) throw new Error(`file download HTTP ${r.status}`);
  return new Uint8Array(await r.arrayBuffer());
}

function adjustSaturation(image, factor) {
  image.scan((x, y, idx) => {
    const d = image.bitmap.data;
    const r = d[idx], g = d[idx + 1], b = d[idx + 2];
    const gray = 0.299 * r + 0.587 * g + 0.114 * b;
    d[idx] = Math.max(0, Math.min(255, gray + (r - gray) * factor));
    d[idx + 1] = Math.max(0, Math.min(255, gray + (g - gray) * factor));
    d[idx + 2] = Math.max(0, Math.min(255, gray + (b - gray) * factor));
  });
  return image;
}
function adjustContrast(image, factor) {
  const d = image.bitmap.data;
  for (let i = 0; i < d.length; i += 4) {
    for (let c = 0; c < 3; c++) d[i + c] = Math.max(0, Math.min(255, (d[i + c] - 128) * factor + 128));
  }
  return image;
}
function adjustBrightness(image, factor) {
  const d = image.bitmap.data;
  for (let i = 0; i < d.length; i += 4) for (let c = 0; c < 3; c++) d[i + c] = Math.max(0, Math.min(255, d[i + c] * factor));
  return image;
}

async function makeImage(env, photoId, watermarkBytes, filtered) {
  const photoBytes = await getFileBytes(env, photoId);
  const base = await Jimp.read(photoBytes);
  const wm = await Jimp.read(watermarkBytes);
  if (filtered) {
    adjustContrast(base, 1.10);
    adjustSaturation(base, 1.16);
    adjustBrightness(base, 1.10);
  }
  const targetW = Math.max(1, Math.round(base.bitmap.width * 0.12));
  const targetH = Math.max(1, Math.round(wm.bitmap.height * targetW / wm.bitmap.width));
  wm.resize({ w: targetW, h: targetH });
  const x = Math.round((base.bitmap.width - wm.bitmap.width) / 2);
  const y = Math.max(0, base.bitmap.height - wm.bitmap.height - Math.round(base.bitmap.height * 0.03));
  base.composite(wm, x, y, { mode: BlendMode.SRC_OVER, opacitySource: 1, opacityDest: 1 });
  return await base.getBuffer('image/jpeg', { quality: 92 });
}

async function sendPhoto(env, chatId, bytes, index) {
  const form = new FormData();
  form.set('chat_id', String(chatId));
  form.set('photo', new File([bytes], `watermarked-${index}.jpg`, { type: 'image/jpeg' }));
  const r = await fetch(api(env, 'sendPhoto'), { method: 'POST', body: form });
  const data = await r.json();
  if (!r.ok || data.ok === false) throw new Error(`sendPhoto: ${JSON.stringify(data)}`);
}

async function processBatch(env, chatId, session) {
  await sendText(env, chatId, `⏳ پردازش ${session.photos.length} تصویر شروع شد...`);
  let sent = 0;
  try {
    const wm = await getFileBytes(env, session.watermark);
    for (let i = 0; i < session.photos.length; i++) {
      try {
        const output = await makeImage(env, session.photos[i], wm, session.mode === 'wm_filter');
        await sendPhoto(env, chatId, output, i + 1);
        sent++;
      } catch (e) { console.error('IMAGE_ERROR', i, e?.stack || e); }
    }
    await sendText(env, chatId, sent ? `✅ پردازش کامل شد؛ ${sent} تصویر ارسال شد.` : '❌ هیچ تصویری پردازش نشد. لطفاً فرمت یا حجم تصاویر را بررسی کنید.');
  } finally { await clearSession(env, chatId); }
}

function extractFileId(msg) {
  if (Array.isArray(msg.photo) && msg.photo.length) return msg.photo[msg.photo.length - 1].file_id;
  if (msg.document?.mime_type?.startsWith('image/')) return msg.document.file_id;
  return null;
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === '/' || url.pathname === '/health') return new Response('Soroush watermark bot is running', { status: 200 });
    if (url.pathname !== '/webhook' || request.method !== 'POST') return new Response('Not found', { status: 404 });
    if (!env.SOROUSH_BOT_TOKEN || !env.WEBHOOK_SECRET || !env.SESSIONS) return new Response('Worker is not configured', { status: 500 });
    if (request.headers.get('x-webhook-secret') !== env.WEBHOOK_SECRET) return new Response('Unauthorized', { status: 401 });

    let update;
    try { update = await request.json(); } catch { return new Response('Bad JSON', { status: 400 }); }
    const msg = update.message;
    if (!msg?.chat?.id) return new Response('ok');
    const chatId = msg.chat.id;
    const text = (msg.text || '').trim();

    try {
      if (text === '/start') {
        await putSession(env, chatId, { photos: [], watermark: null, step: 'choose_mode', mode: null });
        await sendText(env, chatId, `سلام! 👋\n\n${MENU}`);
        return new Response('ok');
      }
      const s = await getSession(env, chatId);
      if (!s) { await sendText(env, chatId, 'لطفاً ابتدا /start را بفرستید.'); return new Response('ok'); }

      if (s.step === 'choose_mode') {
        if (text === '1' || text === '۱') {
          s.mode = 'wm_only'; s.step = 'collecting'; await putSession(env, chatId, s);
          await sendText(env, chatId, '✅ حالت «فقط واترمارک» انتخاب شد.\n\n📸 تصاویر را ارسال کنید. پس از اتمام، ✅ را بفرستید.');
        } else if (text === '2' || text === '۲') {
          s.mode = 'wm_filter'; s.step = 'collecting'; await putSession(env, chatId, s);
          await sendText(env, chatId, '✅ حالت «واترمارک + فیلتر» انتخاب شد.\n\n📸 تصاویر را ارسال کنید. پس از اتمام، ✅ را بفرستید.');
        } else await sendText(env, chatId, `⚠️ فقط عدد ۱ یا ۲ را بفرستید.\n\n${MENU}`);
        return new Response('ok');
      }
      if (s.step === 'collecting' && text === '✅') {
        if (!s.photos.length) await sendText(env, chatId, 'هنوز تصویری ارسال نکرده‌اید.');
        else { s.step = 'waiting_wm'; await putSession(env, chatId, s); await sendText(env, chatId, '✅ دریافت شد. لطفاً فایل PNG واترمارک را به‌صورت فایل ارسال کنید.'); }
        return new Response('ok');
      }
      if (s.step === 'waiting_wm' && msg.document) {
        const mime = msg.document.mime_type || '';
        if (mime !== 'image/png') { await sendText(env, chatId, '⚠️ لطفاً فایل PNG ارسال کنید.'); return new Response('ok'); }
        s.watermark = msg.document.file_id; s.step = 'processing'; await putSession(env, chatId, s);
        ctx.waitUntil(processBatch(env, chatId, s));
        return new Response('ok');
      }
      if (s.step === 'collecting') {
        const fileId = extractFileId(msg);
        if (fileId) { s.photos.push(fileId); await putSession(env, chatId, s); await sendText(env, chatId, `دریافت شد (${s.photos.length} تصویر)`); }
      }
    } catch (e) {
      console.error('UPDATE_ERROR', e?.stack || e);
      try { await sendText(env, chatId, '⚠️ خطایی در پردازش درخواست رخ داد. لطفاً دوباره تلاش کنید.'); } catch {}
    }
    return new Response('ok');
  }
};
