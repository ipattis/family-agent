// Family Agent WhatsApp bridge.
//
// Links to YOUR WhatsApp account as a "linked device" (like WhatsApp Web) so the
// Family Agent can post the digest into an existing chat or family group.
// Listens on 127.0.0.1 only; every request needs `Authorization: Bearer $WA_BRIDGE_TOKEN`.
//
//   GET  /status  -> { connected, state, me, qr }   (qr is a PNG data URL while unlinked)
//   GET  /chats   -> { chats: [{ id, name, group }] }
//   POST /send    { jid, text } -> { ok, id }
//   POST /logout  -> unlink this device
//
// Note: this uses an unofficial client library. Sending a few messages a day to your
// own family group is low-risk, but WhatsApp can restrict accounts that automate
// heavily. Use the Cloud API provider if you need an officially supported path.
import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { timingSafeEqual } from "node:crypto";
import {
  makeWASocket,
  useMultiFileAuthState,
  DisconnectReason,
  fetchLatestBaileysVersion,
  Browsers,
} from "baileys";
import pino from "pino";
import QRCode from "qrcode";

const PORT = Number(process.env.WA_BRIDGE_PORT || 3077);
const TOKEN = process.env.WA_BRIDGE_TOKEN || "";
const AUTH_DIR =
  process.env.WA_AUTH_DIR ||
  (process.platform === "darwin"
    ? path.join(os.homedir(), "Library", "Application Support", "FamilyAgent", "whatsapp-auth")
    : path.join(os.homedir(), ".local", "share", "familyagent", "whatsapp-auth"));

if (!TOKEN || TOKEN.length < 16) {
  console.error("Set WA_BRIDGE_TOKEN (16+ chars) – the same value is entered in Family Agent → WhatsApp.");
  process.exit(1);
}

const logger = pino({ level: process.env.WA_LOG_LEVEL || "warn" });
const state = { connected: false, state: "starting", qr: null, me: null };
let sock = null;
let groupsCache = { at: 0, chats: [] };

async function connect() {
  fs.mkdirSync(AUTH_DIR, { recursive: true, mode: 0o700 });
  const { state: auth, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion().catch(() => ({ version: undefined }));
  sock = makeWASocket({
    auth,
    version,
    logger,
    browser: Browsers.macOS("Family Agent"),
    markOnlineOnConnect: false,
    syncFullHistory: false,
  });
  sock.ev.on("creds.update", saveCreds);
  sock.ev.on("connection.update", async (u) => {
    if (u.qr) {
      state.qr = await QRCode.toDataURL(u.qr, { margin: 1, width: 260 });
      state.state = "waiting_for_scan";
    }
    if (u.connection === "open") {
      Object.assign(state, { connected: true, state: "open", qr: null, me: sock.user?.name || sock.user?.id });
      console.log("WhatsApp linked as", state.me);
    }
    if (u.connection === "close") {
      state.connected = false;
      const code = u.lastDisconnect?.error?.output?.statusCode;
      if (code === DisconnectReason.loggedOut) {
        console.warn("Logged out – clearing credentials; a new QR code will be shown.");
        fs.rmSync(AUTH_DIR, { recursive: true, force: true });
        state.state = "logged_out";
      } else {
        state.state = `reconnecting (${code ?? "unknown"})`;
      }
      setTimeout(() => connect().catch((e) => console.error("reconnect failed", e)), 3000);
    }
  });
}

function toJid(target) {
  const t = String(target || "").trim();
  if (t.includes("@")) return t;
  const digits = t.replace(/\D/g, "");
  if (!digits) throw new Error("empty target");
  return `${digits}@s.whatsapp.net`;
}

async function listChats() {
  if (Date.now() - groupsCache.at < 60_000) return groupsCache.chats;
  const groups = await sock.groupFetchAllParticipating();
  const chats = Object.values(groups)
    .map((g) => ({ id: g.id, name: g.subject || g.id, group: true }))
    .sort((a, b) => a.name.localeCompare(b.name));
  if (sock.user?.id) {
    const self = sock.user.id.split(":")[0].split("@")[0];
    chats.unshift({ id: `${self}@s.whatsapp.net`, name: "Message yourself", group: false });
  }
  groupsCache = { at: Date.now(), chats };
  return chats;
}

function authorized(req) {
  const got = Buffer.from(req.headers.authorization || "");
  const want = Buffer.from(`Bearer ${TOKEN}`);
  return got.length === want.length && timingSafeEqual(got, want);
}

function send(res, code, body) {
  res.writeHead(code, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
}

async function readJson(req) {
  let raw = "";
  for await (const chunk of req) {
    raw += chunk;
    if (raw.length > 100_000) throw new Error("body too large");
  }
  return raw ? JSON.parse(raw) : {};
}

const server = http.createServer(async (req, res) => {
  try {
    if (!authorized(req)) return send(res, 401, { error: "unauthorized" });
    const url = new URL(req.url, "http://127.0.0.1");
    if (req.method === "GET" && url.pathname === "/status") return send(res, 200, { ok: true, ...state });
    if (req.method === "GET" && url.pathname === "/chats") {
      if (!state.connected) return send(res, 409, { error: "not linked" });
      return send(res, 200, { chats: await listChats() });
    }
    if (req.method === "POST" && url.pathname === "/send") {
      if (!state.connected) return send(res, 409, { error: "not linked" });
      const { jid, text } = await readJson(req);
      if (!text) return send(res, 400, { error: "text required" });
      const sent = await sock.sendMessage(toJid(jid), { text: String(text) });
      return send(res, 200, { ok: true, id: sent?.key?.id });
    }
    if (req.method === "POST" && url.pathname === "/logout") {
      await sock?.logout();
      return send(res, 200, { ok: true });
    }
    return send(res, 404, { error: "not found" });
  } catch (e) {
    console.error(e);
    return send(res, 500, { error: String(e?.message || e) });
  }
});

server.listen(PORT, "127.0.0.1", () => console.log(`WhatsApp bridge on http://127.0.0.1:${PORT}`));
connect().catch((e) => {
  console.error("startup failed", e);
  process.exit(1);
});
