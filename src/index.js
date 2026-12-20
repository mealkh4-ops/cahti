import { Jimp, BlendMode } from "jimp";

const API_ROOT = "https://api.splus.ir/bot";
const FILE_ROOT = "https://api.splus.ir/file/bot";
const MAX_PHOTOS = 20;
const MAX_IMAGE_BYTES = 12 * 1024 * 1024;
const SESSION_TTL = 86400;

const MENU = `لطفاً حالت پردازش را انتخاب کنید:

1️⃣ فقط واترمارک (بدون تغییر رنگ و نور)
2️⃣ واترمارک + فیلتر (کنتراست +۱۰٪، اشباع +۱۵٪، روشنایی +۱۰٪)

عدد ۱ یا ۲ را بفرستید.`;

function api(env, method) {
  return `${API_ROOT}${env.SOROUSH_BOT_TOKEN}/${method}`;
}

async function callApi(env, method, body) {
  const response = await fetch(api(env, method), {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body)
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || data.ok === false) {
    throw new Error(`${method} failed (HTTP ${response.status}): ${JSON.stringify(data)}`);
  }
  return data.result;
}

async function sendText(env, chatId, text) {
  return callApi(env, "sendMessage", { chat_id: chatId, text });
}

async function getSession(env, chatId) {
  return env.SESSIONS.get(`u:${chatId}`, "json");
}

async function putSession(env, chatId, session) {
  await env.SESSIONS.put(`u:${chatId}`, JSON.stringify(session), {
    expirationTtl: SESSION_TTL
  });
}

async function clearSession(env, chatId) {
  await env.SESSIONS.delete(`u:${chatId}`);
}

async function getFileBytes(env, fileId) {
  const meta = await callApi(env, "getFile", { file_id: fileId });
  if (!meta?.file_path) throw new Error("Soroush getFile did not return file_path");
  if (meta.file_size && meta.file_size > MAX_IMAGE_BYTES) {
    throw new Error("File exceeds configured size limit");
  }

  const response = await fetch(`${FILE_ROOT}${env.SOROUSH_BOT_TOKEN}/${meta.file_path}`);
  if (!response.ok) throw new Error(`File download failed: HTTP ${response.status}`);

  const bytes = new Uint8Array(await response.arrayBuffer());
  if (bytes.byteLength > MAX_IMAGE_BYTES) throw new Error("Downloaded file is too large");
  return bytes;
}

function clamp(value) {
  return Math.max(0, Math.min(255, value));
}

function adjustSaturation(image, factor) {
  const data = image.bitmap.data;
  for (let i = 0; i < data.length; i += 4) {
    const r = data[i], g = data[i + 1], b = data[i + 2];
    const gray = 0.299 * r + 0.587 * g + 0.114 * b;
    data[i] = clamp(gray + (r - gray) * factor);
    data[i + 1] = clamp(gray + (g - gray) * factor);
    data[i + 2] = clamp(gray + (b - gray) * factor);
  }
  return image;
}

function adjustContrast(image, factor) {
  const data = image.bitmap.data;
  for (let i = 0; i < data.length; i += 4) {
    for (let c = 0; c < 3; c++) data[i + c] = clamp((data[i + c] - 128) * factor + 128);
  }
  return image;
}

function adjustBrightness(image, factor) {
  const data = image.bitmap.data;
  for (let i = 0; i < data.length; i += 4) {
    for (let c = 0; c < 3; c++) data[i + c] = clamp(data[i + c] * factor);
  }
  return image;
}

async function makeImage(env, photoId, watermarkBytes, filtered) {
  const [photoBytes, base, watermark] = await (async () => {
    const bytes = await getFileBytes(env, photoId);
    return [bytes, await Jimp.read(bytes), await Jimp.read(watermarkBytes)];
  })();

  if (!base.bitmap.width || !base.bitmap.height || !watermark.bitmap.width) {
    throw new Error("Invalid image dimensions");
  }

  // Keep the processing bounded to avoid excessive Worker memory use.
  if (base.bitmap.width * base.bitmap.height > 16_000_000) {
    throw new Error("Image dimensions exceed the processing limit");
  }

  if (filtered) {
    adjustContrast(base, 1.10);
    adjustSaturation(base, 1.15);
    adjustBrightness(base, 1.10);
  }

  const targetWidth = Math.max(1, Math.round(base.bitmap.width * 0.12));
  const targetHeight = Math.max(1, Math.round(
    watermark.bitmap.height * targetWidth / watermark.bitmap.width
  ));
  watermark.resize({ w: targetWidth, h: targetHeight });

  const x = Math.round((base.bitmap.width - watermark.bitmap.width) / 2);
  const y = Math.max(
    0,
    base.bitmap.height - watermark.bitmap.height - Math.round(base.bitmap.height * 0.03)
  );

  base.composite(watermark, x, y, {
    mode: BlendMode.SRC_OVER,
    opacitySource: 1,
    opacityDest: 1
  });

  return base.getBuffer("image/jpeg", { quality: 90 });
}

async function sendPhoto(env, chatId, bytes, index) {
  const form = new FormData();
  form.set("chat_id", String(chatId));
  form.set("photo", new File([bytes], `watermarked-${index}.jpg`, {
    type: "image/jpeg"
  }));

  const response = await fetch(api(env, "sendPhoto"), {
    method: "POST",
    body: form
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || data.ok === false) {
    throw new Error(`sendPhoto failed (HTTP ${response.status}): ${JSON.stringify(data)}`);
  }
}

async function processBatch(env, chatId, session) {
  let sent = 0;
  let failed = 0;

  try {
    await sendText(env, chatId, `⏳ پردازش ${session.photos.length} تصویر شروع شد...`);
    const watermarkBytes = await getFileBytes(env, session.watermark);

    for (let i = 0; i < session.photos.length; i++) {
      try {
        const output = await makeImage(
          env,
          session.photos[i],
          watermarkBytes,
          session.mode === "wm_filter"
        );
        await sendPhoto(env, chatId, output, i + 1);
        sent++;
      } catch (error) {
        failed++;
        console.error("IMAGE_PROCESS_ERROR", i + 1, error?.message || error);
      }
    }

    await sendText(
      env,
      chatId,
      `✅ پردازش پایان یافت.\nارسال موفق: ${sent}\nناموفق: ${failed}\n\nبرای شروع دوباره /start را بفرستید.`
    );
  } catch (error) {
    console.error("BATCH_ERROR", error?.stack || error);
    try {
      await sendText(env, chatId, "❌ پردازش انجام نشد. لطفاً دوباره /start را بفرستید.");
    } catch {}
  } finally {
    await clearSession(env, chatId);
  }
}

function extractImageFileId(message) {
  if (Array.isArray(message.photo) && message.photo.length) {
    return message.photo[message.photo.length - 1].file_id;
  }
  if (message.document?.mime_type?.startsWith("image/")) {
    return message.document.file_id;
  }
  return null;
}

function ok() {
  return new Response("ok", { status: 200 });
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/health")) {
      return new Response("Soroush watermark bot is running", { status: 200 });
    }

    // Soroush webhook does not need to send a custom HTTP header.
    // The secret is part of the webhook URL path instead.
    if (request.method !== "POST" || url.pathname !== `/webhook/${env.WEBHOOK_SECRET || "missing"}`) {
      return new Response("Not found", { status: 404 });
    }

    if (!env.SOROUSH_BOT_TOKEN || !env.WEBHOOK_SECRET || !env.SESSIONS) {
      return new Response("Worker is not configured", { status: 500 });
    }

    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("Bad JSON", { status: 400 });
    }

    const message = update?.message;
    if (!message?.chat?.id) return ok();

    const chatId = message.chat.id;
    const text = (message.text || "").trim();

    try {
      if (text === "/start") {
        await putSession(env, chatId, {
          photos: [],
          watermark: null,
          step: "choose_mode",
          mode: null
        });
        await sendText(env, chatId, `سلام! 👋\n\n${MENU}`);
        return ok();
      }

      let session = await getSession(env, chatId);
      if (!session) {
        await sendText(env, chatId, "لطفاً ابتدا /start را بفرستید.");
        return ok();
      }

      if (session.step === "choose_mode") {
        if (text === "1" || text === "۱") {
          session.mode = "wm_only";
          session.step = "collecting";
          await putSession(env, chatId, session);
          await sendText(env, chatId, "✅ حالت «فقط واترمارک» انتخاب شد.\n📸 تصاویر را ارسال کنید؛ پس از اتمام، ✅ را بفرستید.");
        } else if (text === "2" || text === "۲") {
          session.mode = "wm_filter";
          session.step = "collecting";
          await putSession(env, chatId, session);
          await sendText(env, chatId, "✅ حالت «واترمارک + فیلتر» انتخاب شد.\n📸 تصاویر را ارسال کنید؛ پس از اتمام، ✅ را بفرستید.");
        } else {
          await sendText(env, chatId, `⚠️ فقط عدد ۱ یا ۲ را بفرستید.\n\n${MENU}`);
        }
        return ok();
      }

      if (session.step === "collecting" && text === "✅") {
        if (!session.photos.length) {
          await sendText(env, chatId, "هنوز تصویری ارسال نکرده‌اید.");
        } else {
          session.step = "waiting_watermark";
          await putSession(env, chatId, session);
          await sendText(env, chatId, "✅ دریافت شد. لطفاً تصویر واترمارک را به‌صورت فایل PNG ارسال کنید.");
        }
        return ok();
      }

      if (session.step === "waiting_watermark") {
        if (!message.document || message.document.mime_type !== "image/png") {
          await sendText(env, chatId, "⚠️ لطفاً واترمارک را به‌صورت فایل PNG ارسال کنید.");
          return ok();
        }
        session.watermark = message.document.file_id;
        session.step = "processing";
        await putSession(env, chatId, session);
        ctx.waitUntil(processBatch(env, chatId, session));
        return ok();
      }

      if (session.step === "collecting") {
        const fileId = extractImageFileId(message);
        if (fileId) {
          if (session.photos.length >= MAX_PHOTOS) {
            await sendText(env, chatId, `حداکثر ${MAX_PHOTOS} تصویر در هر نوبت قابل پردازش است. برای پردازش این مجموعه، ✅ را بفرستید.`);
            return ok();
          }
          session.photos.push(fileId);
          await putSession(env, chatId, session);
          await sendText(env, chatId, `📥 تصویر ${session.photos.length} دریافت شد.`);
        }
      }
    } catch (error) {
      console.error("UPDATE_ERROR", error?.stack || error);
      try {
        await sendText(env, chatId, "⚠️ خطایی رخ داد. لطفاً دوباره تلاش کنید یا /start را بفرستید.");
      } catch {}
    }

    return ok();
  }
};
