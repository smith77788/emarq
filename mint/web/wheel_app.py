"""Колесо Фортуны MINT — живая мини-апка (ШЕФ 21.11.2026).

GET  /wheel-app?lang=xx      — страница: SVG-колесо в стиле MINT, LED-обод, флажок,
                               живая Lottie-монета минта, звук/вибро, конфетти.
POST /api/wheel/state        — {ready, left, balance} по initData лида.
POST /api/wheel/spin         — СЕРВЕР решает исход: атомарный claim → roll → add_tokens.
                               Клиент лишь докручивает колесо до выпавшего сектора.
POST /api/wheel/launch       — «Запустить автотрейд»: карточка с кнопкой в чат сразу.
/wheel-assets/*              — lottie-плеер, монета минта (Lottie), шрифты MINT.

Зависимости из oauth_app (проверка initData, язык лида) передаются в
register_wheel_routes() явно — без циклического импорта (oauth_app запускается
как __main__).
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo
import html
import json
import logging
from pathlib import Path
from typing import Awaitable, Callable

from aiohttp import web

from bot.config import settings
from bot.db.database import add_tokens, claim_wheel_spin, get_lead, get_wheel_last_at, minti_met
from bot.i18n import t
from bot.services import wheel

logger = logging.getLogger("binodex.wheel_app")

ASSETS_DIR = Path(__file__).resolve().parent / "wheel_assets"
_INITDATA_MAX_AGE_S = 3600          # колесо открыто — лид может крутить не сразу
_CARD_DELAY_S = 11                  # карточка в чат — ПОСЛЕ анимации (без спойлера)
_RTL = {"ar", "fa", "ur", "he"}

# tg_id → (отложенная задача карточки, параметры карточки). Отменяется, если лид
# сам нажал «Запустить автотрейд» — тогда та же карточка уходит сразу.
_pending_cards: dict[int, tuple[asyncio.Task, tuple]] = {}

_TEXT_KEYS = (
    "title", "sub", "spin", "spinning", "next", "charging", "won", "jackpot",
    "credited", "balance", "launch", "home", "back", "dep_title", "dep_sub", "dep_btn",
    "foot", "err_net", "err_auth", "cooldown",
    # реплики талисмана Минти (v2)
    "m_hi", "m_hi_ny", "m_hi_cd", "m_go", "m_win_s", "m_win_m", "m_jack", "m_after", "m_dep", "m_wait",
    "m_hi_known", "m_hi_ny_known",   # уже знаком с Минти (рега/депозит) → «Снова я», без «Я Минти»
)


# ─────────────────────────────── page ────────────────────────────────

_PAGE = r"""<!doctype html>
<html lang="@@LANG@@" dir="@@DIR@@">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>MINT · Wheel of Fortune</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script src="/wheel-assets/lottie_light.min.js"></script>
<style>
@font-face{font-family:Brico;src:url(/wheel-assets/fonts/bricolage-grotesque-latin-700-normal.woff2) format("woff2");font-weight:700;font-display:swap}
@font-face{font-family:Geist;src:url(/wheel-assets/fonts/geist-mono-latin-700-normal.woff2) format("woff2");font-weight:700;font-display:swap;unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD}
@font-face{font-family:Geist;src:url(/wheel-assets/fonts/geist-mono-cyrillic-700-normal.woff2) format("woff2");font-weight:700;font-display:swap;unicode-range:U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116}
@font-face{font-family:Inst;src:url(/wheel-assets/fonts/instrument-sans-latin-700-normal.woff2) format("woff2");font-weight:700;font-display:swap}
:root{--bg:#0B0F0E;--ink:#F2FFF9;--mint:#3DF5A6;--mint2:#16B87A;--red:#FF3B5C;--blue:#5B8CFF;--gold:#FFC83D;
 --mute:#7E968B;--S:min(84vw,372px,44vh)}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);overflow:hidden;
 font-family:Inst,Geist,system-ui,sans-serif;user-select:none;-webkit-user-select:none}
canvas{display:block}
#fx{position:fixed;inset:0;z-index:1;pointer-events:none}
#confetti{position:fixed;inset:0;z-index:40;pointer-events:none}
.glow{position:fixed;left:50%;top:42%;width:150vmax;height:150vmax;transform:translate(-50%,-50%);z-index:0;
 pointer-events:none;background:radial-gradient(closest-side,rgba(61,245,166,.20),rgba(61,245,166,.05) 42%,transparent 70%);
 transition:background .8s}
.glow.gold{background:radial-gradient(closest-side,rgba(255,200,61,.30),rgba(255,200,61,.07) 42%,transparent 70%)}
.glow2{position:fixed;left:50%;bottom:-40vmax;width:110vmax;height:80vmax;transform:translateX(-50%);z-index:0;
 pointer-events:none;background:radial-gradient(closest-side,rgba(91,140,255,.12),transparent 70%)}
.frame{position:fixed;inset:9px;border:1px solid rgba(61,245,166,.10);border-radius:28px;pointer-events:none;z-index:2}
.app{position:relative;z-index:5;height:100%;overflow-y:auto;overflow-x:hidden;display:flex;flex-direction:column;
 align-items:center;padding:calc(14px + env(safe-area-inset-top)) 18px calc(18px + env(safe-area-inset-bottom))}
.top{width:100%;max-width:440px;display:flex;align-items:center;justify-content:space-between;gap:10px}
.back{display:flex;align-items:center;gap:4px;height:38px;padding:0 14px 0 8px;border-radius:13px;cursor:pointer;
 border:1px solid rgba(61,245,166,.20);background:rgba(255,255,255,.04);color:var(--ink);font-family:Geist;font-size:14px;
 box-shadow:inset 0 1px 0 rgba(255,255,255,.05)}
.back svg{width:20px;height:20px;color:var(--mint)}
.back:active{transform:scale(.96)}
.logo{font-family:Brico,Geist;font-size:12px;letter-spacing:.42em;color:var(--mint);display:flex;align-items:center;gap:8px;margin-top:12px}
.logo i{width:7px;height:7px;border-radius:50%;background:var(--mint);box-shadow:0 0 12px var(--mint);animation:blink 1.6s infinite}
.tr{display:flex;align-items:center;gap:8px}
.snd{width:36px;height:36px;border-radius:12px;border:1px solid rgba(61,245,166,.16);background:rgba(255,255,255,.03);
 display:flex;align-items:center;justify-content:center;color:var(--mute);cursor:pointer}
.snd svg{width:18px;height:18px}
.chip{display:flex;align-items:center;gap:4px;padding:3px 13px 3px 3px;border-radius:999px;background:rgba(255,255,255,.04);
 border:1px solid rgba(61,245,166,.20);box-shadow:inset 0 1px 0 rgba(255,255,255,.06),0 0 24px rgba(61,245,166,.08);
 font-family:Geist;font-size:15px;letter-spacing:.02em}
.chip .coin{width:30px;height:30px}
.chip.pop{animation:pop .5s ease}
h1{margin:6px 0 0;font-family:Brico,Geist;font-weight:700;font-size:clamp(25px,7.6vw,33px);line-height:1.04;
 letter-spacing:.01em;text-align:center;background:linear-gradient(180deg,#fff 0%,var(--ink) 48%,var(--mint) 100%);
 -webkit-background-clip:text;background-clip:text;color:transparent;filter:drop-shadow(0 0 18px rgba(61,245,166,.18))}
.sub{margin:6px 0 0;color:var(--mute);font-family:Geist;font-size:12.5px;text-align:center;letter-spacing:.01em;max-width:330px;line-height:1.45;text-wrap:balance}

/* ── stage ── */
.stage{position:relative;width:var(--S);height:var(--S);margin:20px 0 10px;flex:none}
.stage.shake{animation:shake .55s cubic-bezier(.36,.07,.19,.97) both}
.bezel{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.wheel{position:absolute;left:7.5%;top:7.5%;width:85%;height:85%;border-radius:50%;will-change:transform}
.wheel svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.wcoin{position:absolute;left:50%;top:50%;width:11%;height:11%;margin:-5.5% 0 0 -5.5%;pointer-events:none}
.speed{position:absolute;left:7.5%;top:7.5%;width:85%;height:85%;border-radius:50%;pointer-events:none;opacity:0;
 background:repeating-conic-gradient(from 0deg,rgba(255,255,255,.07) 0deg 1.2deg,transparent 1.2deg 7.5deg);
 -webkit-mask:radial-gradient(circle,transparent 34%,#000 36%,#000 99%,transparent 100%);
 mask:radial-gradient(circle,transparent 34%,#000 36%,#000 99%,transparent 100%)}
.hl{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;opacity:0;transition:opacity .35s}
.hl.on{opacity:1;animation:hlpulse 1s ease-in-out infinite}
.hub{position:absolute;left:50%;top:50%;width:29%;height:29%;transform:translate(-50%,-50%);border-radius:50%;
 display:flex;align-items:center;justify-content:center;
 background:radial-gradient(circle at 50% 35%,#1b2a24 0%,#0b1210 70%);
 box-shadow:0 0 0 2px rgba(0,0,0,.6),0 10px 30px rgba(0,0,0,.6),inset 0 2px 6px rgba(255,255,255,.08),0 0 34px rgba(61,245,166,.25)}
.hub::before{content:"";position:absolute;inset:-5px;border-radius:50%;padding:3px;
 background:conic-gradient(from 0deg,var(--mint),rgba(61,245,166,.05),var(--blue),rgba(91,140,255,.05),var(--gold),rgba(255,200,61,.05),var(--mint));
 -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);-webkit-mask-composite:xor;mask-composite:exclude;
 animation:spin 4s linear infinite}
.hub .coin{width:82%;height:82%}
.ptr{position:absolute;left:50%;top:-4.5%;width:13%;height:17%;margin-left:-6.5%;transform-origin:50% 14%;z-index:6;
 filter:drop-shadow(0 4px 6px rgba(0,0,0,.6)) drop-shadow(0 0 10px rgba(61,245,166,.55))}
.ptr svg{width:100%;height:100%;overflow:visible}

/* ── controls ── */
.zone{width:100%;max-width:400px;display:flex;flex-direction:column;align-items:center;gap:10px;margin-top:4px}
.btn{position:relative;overflow:hidden;width:100%;height:62px;border:0;border-radius:19px;cursor:pointer;
 font-family:Brico,Geist;font-weight:700;font-size:21px;letter-spacing:.14em;color:#03140c;
 background:linear-gradient(180deg,#7DFFC8 0%,var(--mint) 42%,#17C27F 100%);
 box-shadow:0 12px 34px rgba(61,245,166,.34),inset 0 1px 0 rgba(255,255,255,.65),inset 0 -3px 0 rgba(0,0,0,.18);
 transition:transform .12s,filter .2s}
.btn:active{transform:scale(.97)}
.btn.pulse{animation:btnpulse 1.8s ease-in-out infinite}
.btn::after{content:"";position:absolute;top:0;left:-60%;width:40%;height:100%;
 background:linear-gradient(100deg,transparent,rgba(255,255,255,.55),transparent);transform:skewX(-18deg);animation:shine 2.6s ease-in-out infinite}
.btn[disabled]{filter:saturate(.35) brightness(.8);animation:none}
.btn[disabled]::after{display:none}
.btn.gold{color:#2a1900;background:linear-gradient(180deg,#FFE7A3 0%,var(--gold) 45%,#E09A12 100%);
 box-shadow:0 12px 30px rgba(255,200,61,.28),inset 0 1px 0 rgba(255,255,255,.6),inset 0 -3px 0 rgba(0,0,0,.15)}
.btn.ghost{height:52px;font-size:15px;letter-spacing:.08em;color:var(--ink);background:rgba(255,255,255,.05);
 border:1px solid rgba(255,255,255,.10);box-shadow:none}
.btn.ghost::after,.btn.gold.small::after{display:none}
.btn.small{height:48px;font-size:15px;letter-spacing:.08em}
.foot{font-family:Geist;font-size:11.5px;color:var(--mute);text-align:center;letter-spacing:.02em}
.glass{width:100%;border-radius:22px;padding:13px 16px 13px;background:rgba(18,26,23,.72);
 border:1px solid rgba(61,245,166,.16);box-shadow:inset 0 1px 0 rgba(255,255,255,.05),0 14px 40px rgba(0,0,0,.35);
 -webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px)}
.cd{display:none;text-align:center}
.cd .lbl{font-family:Geist;font-size:11.5px;letter-spacing:.16em;text-transform:uppercase;color:var(--mute)}
.cd .tm{font-family:Geist;font-size:34px;letter-spacing:.06em;margin:4px 0 8px;color:var(--ink);
 text-shadow:0 0 22px rgba(61,245,166,.25)}
.cd .tm b{color:var(--mint);animation:blink 1s steps(2) infinite}
.bar{height:8px;border-radius:99px;background:rgba(255,255,255,.06);overflow:hidden;box-shadow:inset 0 1px 2px rgba(0,0,0,.5)}
.bar i{display:block;height:100%;width:0;border-radius:99px;background:linear-gradient(90deg,#17C27F,var(--mint),#B8FFE0);
 box-shadow:0 0 14px rgba(61,245,166,.7);transition:width 1s linear}
.cd .pct{margin-top:8px;font-family:Geist;font-size:11.5px;color:var(--mute)}
.dep{display:none;border-color:rgba(255,200,61,.22)}
.dep h3{margin:0 0 4px;font-family:Geist;font-size:15px;color:var(--gold)}
.dep p{margin:0 0 10px;font-family:Geist;font-size:12.5px;color:#b9c9c1;line-height:1.45}
.toast{position:fixed;left:50%;bottom:calc(22px + env(safe-area-inset-bottom));transform:translate(-50%,30px);opacity:0;
 z-index:60;padding:11px 16px;border-radius:14px;background:rgba(255,59,92,.14);border:1px solid rgba(255,59,92,.35);
 color:#ffd5dd;font-family:Geist;font-size:13px;transition:all .3s;max-width:88vw;text-align:center}
.toast.on{opacity:1;transform:translate(-50%,0)}

/* ── result overlay ── */
.ov{position:fixed;inset:0;z-index:50;display:flex;align-items:flex-end;justify-content:center;padding:18px 16px calc(18px + env(safe-area-inset-bottom));
 background:linear-gradient(180deg,rgba(5,8,7,0) 0%,rgba(5,8,7,.35) 40%,rgba(5,8,7,.92) 75%);opacity:0;pointer-events:none;transition:opacity .35s}
.ov.on{opacity:1;pointer-events:auto}
.card{width:100%;max-width:420px;border-radius:28px;padding:22px 20px 16px;text-align:center;
 background:linear-gradient(180deg,#18251f 0%,#0e1512 100%);border:1px solid rgba(61,245,166,.28);
 box-shadow:0 -10px 60px rgba(61,245,166,.18),inset 0 1px 0 rgba(255,255,255,.08);
 transform:translateY(60px) scale(.96);transition:transform .55s cubic-bezier(.2,1.25,.3,1)}
.ov.on .card{transform:none}
.card.jp{border-color:rgba(255,200,61,.45);box-shadow:0 -10px 70px rgba(255,200,61,.25),inset 0 1px 0 rgba(255,255,255,.1)}
.card .lbl{font-family:Geist;font-size:12px;letter-spacing:.3em;color:var(--mint);text-transform:uppercase}
.card.jp .lbl{color:var(--gold);font-size:14px;animation:blink .5s steps(2) 6}
.win{display:flex;align-items:center;justify-content:center;gap:4px;margin:6px 0 2px}
.win span{font-family:Brico,Geist;font-size:88px;line-height:1;letter-spacing:-.02em;
 background:linear-gradient(180deg,#fff 10%,var(--ink) 45%,var(--mint) 100%);-webkit-background-clip:text;background-clip:text;color:transparent;
 filter:drop-shadow(0 0 22px rgba(61,245,166,.45))}
.card.jp .win span{background:linear-gradient(180deg,#fff 10%,#FFE7A3 45%,var(--gold) 100%);-webkit-background-clip:text;background-clip:text;
 filter:drop-shadow(0 0 26px rgba(255,200,61,.55))}
.win .coin{width:82px;height:82px}
.card .cred{font-family:Geist;font-size:13.5px;color:#cfe0d8}
.card .bal{margin:10px auto 16px;display:inline-flex;align-items:center;gap:8px;padding:7px 14px;border-radius:12px;
 background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.08);font-family:Geist;font-size:14px;color:var(--mute)}
.card .bal b{color:var(--ink);font-size:16px}
.card .gap{height:9px}
#goBtn{font-size:17px;letter-spacing:.05em;display:flex;align-items:center;justify-content:center;gap:10px}
#goBtn svg{width:22px;height:22px;flex:none}
.card .deplink{margin-top:12px;font-family:Geist;font-size:12.5px;color:var(--gold);cursor:pointer;opacity:.9}

/* ── promo: кадр для видео-пуша «Фортуна снова открыта» (только колесо, без UI/текста) ── */
body.promo .top,body.promo .logo,body.promo h1,body.promo .sub,body.promo .zone,body.promo .frame,body.promo #fx{display:none}
body.promo .app{justify-content:center;overflow:hidden}
body.promo{--S:min(86vw,86vh)}
body.promo .stage{margin:0}
body.promo .speed{opacity:.55!important}
body.promo .hub::before{animation:none;transform:rotate(var(--rr,0deg))}
body.promo .glow{background:radial-gradient(closest-side,rgba(61,245,166,.34),rgba(61,245,166,.08) 45%,transparent 72%)}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes blink{50%{opacity:.25}}
@keyframes pop{40%{transform:scale(1.12)}}
@keyframes shine{0%{left:-60%}55%,100%{left:130%}}
@keyframes btnpulse{0%,100%{box-shadow:0 12px 34px rgba(61,245,166,.30),inset 0 1px 0 rgba(255,255,255,.65),inset 0 -3px 0 rgba(0,0,0,.18)}
 50%{box-shadow:0 12px 48px rgba(61,245,166,.58),0 0 0 6px rgba(61,245,166,.10),inset 0 1px 0 rgba(255,255,255,.65),inset 0 -3px 0 rgba(0,0,0,.18)}}
@keyframes hlpulse{50%{opacity:.55}}
@keyframes shake{10%,90%{transform:translate(-2px,1px)}20%,80%{transform:translate(4px,-2px)}30%,50%,70%{transform:translate(-6px,2px)}40%,60%{transform:translate(6px,-1px)}}
</style>
</head>
<body>
<div class="glow" id="glow"></div><div class="glow2"></div>
<canvas id="fx"></canvas>
<div class="frame"></div>
<div class="app">
  <div class="top">
    <div class="back" id="backBtn" role="button"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6"
      stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg><span id="backT"></span></div>
    <div class="tr">
      <div class="snd" id="snd" role="button" aria-label="sound"></div>
      <div class="chip" id="chip"><div class="coin" id="chipCoin"></div><span id="bal">—</span></div>
    </div>
  </div>
  <div class="logo"><i></i>MINT</div>
  <h1>@@TITLE@@</h1>
  <p class="sub">@@SUB@@</p>

  <div class="stage" id="stage">
    <svg class="bezel" id="bezel" viewBox="-200 -200 400 400"></svg>
    <div class="wheel" id="wheel"><svg id="wsvg" viewBox="-170 -170 340 340"></svg></div>
    <div class="speed" id="speed"></div>
    <svg class="hl" id="hl" viewBox="-200 -200 400 400"></svg>
    <div class="hub"><div class="coin" id="hubCoin"></div></div>
    <div class="ptr" id="ptr"><svg viewBox="0 0 52 68">
      <defs><linearGradient id="pg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFFFFF"/><stop offset=".45" stop-color="#B8FFE0"/><stop offset="1" stop-color="#3DF5A6"/></linearGradient></defs>
      <path d="M26 66 L4 18 A23 23 0 1 1 48 18 Z" fill="url(#pg)" stroke="#03140c" stroke-width="2.5" stroke-linejoin="round"/>
      <circle cx="26" cy="20" r="8.5" fill="#0B0F0E" stroke="#03140c" stroke-width="1.5"/>
      <circle cx="26" cy="20" r="4" fill="#3DF5A6"/></svg></div>
  </div>

  <div class="zone">
    <button class="btn pulse" id="spinBtn" disabled>@@SPIN@@</button>
    <div class="glass cd" id="cd">
      <div class="lbl" id="cdLbl"></div>
      <div class="tm" id="tm">00<b>:</b>00<b>:</b>00</div>
      <div class="bar"><i id="barI"></i></div>
      <div class="pct" id="pct"></div>
    </div>
    <div class="glass dep" id="dep">
      <h3 id="depT"></h3><p id="depS"></p>
      <button class="btn gold small" id="depBtn"></button>
    </div>
    <div class="foot" id="foot"></div>
    <button class="btn ghost" id="homeBtn"></button>
  </div>
</div>

<div class="ov" id="ov"><div class="card" id="card">
  <div class="lbl" id="ovLbl"></div>
  <div class="win"><span id="ovNum">+0</span><div class="coin" id="ovCoin"></div></div>
  <div class="cred" id="ovCred"></div>
  <div class="bal"><span id="ovBalL"></span> <b id="ovBal">0</b></div>
  <button class="btn" id="goBtn"></button>
  <div class="gap"></div>
  <button class="btn ghost" id="okBtn"></button>
  <div class="deplink" id="ovDep"></div>
</div></div>
<canvas id="confetti"></canvas>
<div class="toast" id="toast"></div>

<script>
(function(){
"use strict";
const T=@@TJS@@, SECT=@@SECTORS@@, COOLDOWN=@@COOLDOWN@@, BOT=@@BOTURL@@, JACK=@@JACKPOT@@, PROMO=@@PROMO@@;
const tg=(window.Telegram&&Telegram.WebApp)||null;
const $=id=>document.getElementById(id);
const N=SECT.length, STEP=360/N;
const COL={mint:"#3DF5A6",blue:"#5B8CFF",gold:"#FFC83D",ink:"#F2FFF9",red:"#FF3B5C"};
let rot=0, busy=false, ready=false, hold=false, left=0, balance=0, coinData=null, ledMode="idle", leftAt=0, hubAnim=null;

/* ───────── telegram ───────── */
function haptic(kind,arg){try{const h=tg&&tg.HapticFeedback;if(!h)return;
  if(kind==="sel")h.selectionChanged();else if(kind==="imp")h.impactOccurred(arg||"light");else if(kind==="ok")h.notificationOccurred(arg||"success")}catch(e){}}
if(tg){try{tg.ready();tg.expand();tg.setHeaderColor&&tg.setHeaderColor("#0B0F0E");tg.setBackgroundColor&&tg.setBackgroundColor("#0B0F0E");
  tg.disableVerticalSwipes&&tg.disableVerticalSwipes()}catch(e){}}

/* ───────── svg helpers ───────── */
const NS="http://www.w3.org/2000/svg";
function el(tag,attrs,parent){const e=document.createElementNS(NS,tag);for(const k in attrs)e.setAttribute(k,attrs[k]);if(parent)parent.appendChild(e);return e}
function pt(r,deg){const a=(deg-90)*Math.PI/180;return [r*Math.cos(a),r*Math.sin(a)]}
function wedge(r,a0,a1,r0){const [x0,y0]=pt(r,a0),[x1,y1]=pt(r,a1);
  if(!r0)return `M0 0 L${x0} ${y0} A${r} ${r} 0 0 1 ${x1} ${y1} Z`;
  const [u0,v0]=pt(r0,a0),[u1,v1]=pt(r0,a1);
  return `M${u0} ${v0} L${x0} ${y0} A${r} ${r} 0 0 1 ${x1} ${y1} L${u1} ${v1} A${r0} ${r0} 0 0 0 ${u0} ${v0} Z`}

/* ───────── build wheel ───────── */
function buildWheel(){
  const s=$("wsvg"), d=el("defs",{},s);
  const G={mint:["#062a1c","#159a63","#3DF5A6","#B8FFE0"],blue:["#08112c","#2c4fc0","#5B8CFF","#C9D8FF"],
           gold:["#2a1800","#b77d0e","#FFC83D","#FFF1C2"],dark:["#050807","#0b1210","#121d19","#1a2a24"]};
  for(const k in G){const g=el("radialGradient",{id:"g_"+k,cx:0,cy:0,r:170,gradientUnits:"userSpaceOnUse"},d);
    [[0,0],[.45,1],[.86,2],[1,3]].forEach(([o,i])=>el("stop",{offset:o,"stop-color":G[k][i]},g))}
  const gl=el("filter",{id:"tglow",x:"-50%",y:"-50%",width:"200%",height:"200%"},d);
  el("feGaussianBlur",{stdDeviation:"2.2",result:"b"},gl);const m=el("feMerge",{},gl);el("feMergeNode",{in:"b"},m);el("feMergeNode",{in:"SourceGraphic"},m);
  SECT.forEach((sc,i)=>{
    const a0=i*STEP,a1=a0+STEP,c=a0+STEP/2;
    el("path",{d:wedge(170,a0,a1),fill:`url(#g_${sc.kind})`},s);
    // inner sheen
    el("path",{d:wedge(168,a0+.6,a1-.6,120),fill:"rgba(255,255,255,"+(sc.kind==="dark"?".025":".07")+")"},s);
    const g=el("g",{transform:`rotate(${c})`},s);
    const light=sc.kind!=="dark";
    const fg=light?({mint:"#03180f",blue:"#060e2a",gold:"#2a1700"}[sc.kind]):COL[sc.fg||"ink"];
    const tx=el("text",{x:0,y:-102,"text-anchor":"middle","dominant-baseline":"central",fill:fg,
      "font-family":"Brico,Geist,sans-serif","font-size":sc.v>=10?37:43,"font-weight":700,
      filter:light?"":"url(#tglow)"},g);tx.textContent=sc.v;
    if(sc.v===JACK){const j=el("text",{x:0,y:-73,"text-anchor":"middle","dominant-baseline":"central",fill:"#2a1700",
      "font-family":"Geist,monospace","font-size":10.5,"letter-spacing":"2.2"},g);j.textContent="JACKPOT"}
  });
  // separators + rim pins
  for(let i=0;i<N;i++){const a=i*STEP,[x0,y0]=pt(52,a),[x1,y1]=pt(170,a);
    el("line",{x1:x0,y1:y0,x2:x1,y2:y1,stroke:"rgba(0,0,0,.55)","stroke-width":3},s);
    el("line",{x1:x0,y1:y0,x2:x1,y2:y1,stroke:"rgba(255,255,255,.16)","stroke-width":1},s);}
  el("circle",{r:169,fill:"none",stroke:"rgba(0,0,0,.6)","stroke-width":3},s);
  el("circle",{r:120,fill:"none",stroke:"rgba(255,255,255,.06)","stroke-width":1},s);
  for(let i=0;i<N;i++){const [x,y]=pt(160,i*STEP);
    el("circle",{cx:x,cy:y,r:5.2,fill:"#0a0f0d"},s);
    el("circle",{cx:x,cy:y,r:3.6,fill:"#E8FFF4",stroke:"#3DF5A6","stroke-width":1})}
  // coin icons (rotate with the wheel)
  SECT.forEach((sc,i)=>{const c=i*STEP+STEP/2, w=$("wheel"), div=document.createElement("div");
    div.className="wcoin";div.style.transform=`rotate(${c}deg) translateY(-402%)`;w.appendChild(div);
    sc._coin=div});
}
function buildBezel(){
  const b=$("bezel"),d=el("defs",{},b);
  const g=el("linearGradient",{id:"bz",x1:0,y1:0,x2:0,y2:1},d);
  el("stop",{offset:0,"stop-color":"#22302b"},g);el("stop",{offset:.5,"stop-color":"#0d1412"},g);el("stop",{offset:1,"stop-color":"#1a2622"},g);
  const f=el("filter",{id:"lg",x:"-200%",y:"-200%",width:"500%",height:"500%"},d);
  el("feGaussianBlur",{stdDeviation:"3.2",result:"b"},f);const m=el("feMerge",{},f);el("feMergeNode",{in:"b"},m);el("feMergeNode",{in:"SourceGraphic"},m);
  el("circle",{r:199,fill:"rgba(61,245,166,.05)"},b);
  el("circle",{r:196,fill:"url(#bz)",stroke:"rgba(61,245,166,.45)","stroke-width":1.5},b);
  el("circle",{r:174,fill:"#050807",stroke:"rgba(0,0,0,.8)","stroke-width":2},b);
  el("circle",{r:192,fill:"none",stroke:"rgba(255,255,255,.06)","stroke-width":1},b);
  window._leds=[];for(let i=0;i<28;i++){const [x,y]=pt(185,i*360/28);
    const c=el("circle",{cx:x,cy:y,r:4.3,fill:"#1d2a25",stroke:"rgba(0,0,0,.6)","stroke-width":1},b);_leds.push(c)}
  // highlight wedge at the pointer (fixed)
  const h=$("hl"),hd=el("defs",{},h),hg=el("radialGradient",{id:"hlg",cx:0,cy:0,r:170,gradientUnits:"userSpaceOnUse"},hd);
  el("stop",{offset:.3,"stop-color":"rgba(255,255,255,0)"},hg);el("stop",{offset:1,"stop-color":"rgba(255,255,255,.38)"},hg);
  window._hlPath=el("path",{d:wedge(170,-STEP/2,STEP/2,52),fill:"url(#hlg)",stroke:"#fff","stroke-width":2.5,"stroke-opacity":.85,
    style:"filter:drop-shadow(0 0 8px #fff)"},h);
}
function setLed(i,color){const c=_leds[i];if(!color){c.setAttribute("fill","#1d2a25");c.removeAttribute("filter");return}
  c.setAttribute("fill",color);c.setAttribute("filter","url(#lg)")}
let ledT=0;
function ledTick(){ledT++;const n=_leds.length;
  for(let i=0;i<n;i++){let col=null;
    if(ledMode==="idle")col=((i+ledT)%4===0)?COL.mint:(((i+ledT)%4===2)?"rgba(242,255,249,.55)":null);
    else if(ledMode==="spin")col=((i+ledT)%3===0)?COL.gold:(((i+ledT)%3===1)?COL.mint:null);
    else if(ledMode==="win")col=(ledT%2===0)?COL.mint:null;
    else if(ledMode==="jack")col=(ledT%2===0)?COL.gold:((i%2)?COL.mint:null);
    else if(ledMode==="cd")col=(i%7===(ledT>>1)%7)?"rgba(61,245,166,.6)":null;
    else if(ledMode==="promo")col=((i+ledT)%4===0)?COL.gold:(((i+ledT)%4===2)?COL.mint:null);
    setLed(i,col)}}
let ledTimer=null;function leds(mode){ledMode=mode;clearInterval(ledTimer);
  ledTimer=setInterval(ledTick,{idle:150,spin:55,win:110,jack:85,cd:420,promo:50}[mode]||150);ledTick()}

/* ───────── lottie mint coin ───────── */
function coin(container,{loop=true,autoplay=true,frame=null,speed=1}={}){
  if(!coinData||!window.lottie||!container)return null;
  container.innerHTML="";
  const a=lottie.loadAnimation({container,renderer:"svg",loop,autoplay:autoplay&&frame===null,
    animationData:JSON.parse(JSON.stringify(coinData)),rendererSettings:{preserveAspectRatio:"xMidYMid meet"}});
  a.setSpeed(speed);if(frame!==null)a.addEventListener("DOMLoaded",()=>a.goToAndStop(frame,true));return a}

/* ───────── sound (WebAudio, synthesized) ───────── */
let AC=null,sndOn=(localStorage.getItem("mint_wheel_snd")??"1")==="1";
const SVG_ON='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/></svg>';
const SVG_OFF='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M17 9l5 6M22 9l-5 6"/></svg>';
function sndIcon(){$("snd").innerHTML=sndOn?SVG_ON:SVG_OFF;$("snd").style.color=sndOn?"#3DF5A6":"#7E968B"}
$("snd").onclick=()=>{sndOn=!sndOn;localStorage.setItem("mint_wheel_snd",sndOn?"1":"0");sndIcon();audio();haptic("sel")};
function audio(){if(!AC){try{AC=new (window.AudioContext||window.webkitAudioContext)()}catch(e){}}if(AC&&AC.state==="suspended")AC.resume()}
function tone(f,t0,dur,vol,type){if(!AC||!sndOn)return;const o=AC.createOscillator(),g=AC.createGain();o.type=type||"sine";
  o.frequency.setValueAtTime(f,AC.currentTime+t0);g.gain.setValueAtTime(0.0001,AC.currentTime+t0);
  g.gain.exponentialRampToValueAtTime(vol,AC.currentTime+t0+.008);g.gain.exponentialRampToValueAtTime(0.0001,AC.currentTime+t0+dur);
  o.connect(g).connect(AC.destination);o.start(AC.currentTime+t0);o.stop(AC.currentTime+t0+dur+.02)}
function click(){tone(2100+Math.random()*500,0,.035,.05,"square");tone(900,0,.03,.04,"triangle")}
function chime(jp){const seq=jp?[523,659,784,1047,1319,1568]:[659,880,1175];seq.forEach((f,i)=>{tone(f,i*.09,.5,.09,"triangle");tone(f*2,i*.09,.25,.03,"sine")})}

/* ───────── background particles ───────── */
const fx=$("fx"),fc=fx.getContext("2d");let P=[];
function fxSize(){fx.width=innerWidth*devicePixelRatio;fx.height=innerHeight*devicePixelRatio}
function fxInit(){fxSize();P=[];for(let i=0;i<46;i++)P.push(newP(true))}
function newP(any){return{x:Math.random()*fx.width,y:any?Math.random()*fx.height:fx.height+10,r:(.7+Math.random()*1.9)*devicePixelRatio,
  v:(.15+Math.random()*.45)*devicePixelRatio,ph:Math.random()*6.28,c:Math.random()<.72?"61,245,166":(Math.random()<.5?"255,200,61":"242,255,249")}}
function fxDraw(t){fc.clearRect(0,0,fx.width,fx.height);for(const p of P){p.y-=p.v;p.x+=Math.sin(t/1400+p.ph)*.25;
  if(p.y<-10)Object.assign(p,newP(false));const a=.18+.32*(.5+.5*Math.sin(t/500+p.ph));
  fc.beginPath();fc.fillStyle=`rgba(${p.c},${a})`;fc.arc(p.x,p.y,p.r,0,6.283);fc.fill()}}

/* ───────── confetti ───────── */
const cf=$("confetti"),cc=cf.getContext("2d");let C=[];
function cfSize(){cf.width=innerWidth*devicePixelRatio;cf.height=innerHeight*devicePixelRatio}
function burst(n,jp){cfSize();const r=$("stage").getBoundingClientRect(),dp=devicePixelRatio,
  cx=(r.left+r.width/2)*dp,cy=(r.top+r.height*.42)*dp,cols=jp?["#FFC83D","#FFE7A3","#3DF5A6","#FFFFFF","#E09A12"]:["#3DF5A6","#B8FFE0","#5B8CFF","#FFC83D","#F2FFF9"];
  for(let i=0;i<n;i++){const a=-Math.PI/2+(Math.random()-.5)*Math.PI*1.25,s=(5+Math.random()*13)*dp;
    C.push({x:cx,y:cy,vx:Math.cos(a)*s,vy:Math.sin(a)*s,g:.32*dp,rot:Math.random()*6,vr:(Math.random()-.5)*.4,
      w:(5+Math.random()*7)*dp,h:(3+Math.random()*5)*dp,c:cols[i%cols.length],shape:Math.random()<.18?"coin":(Math.random()<.5?"r":"c"),life:0,max:150+Math.random()*90})}}
function cfDraw(){if(!C.length){cc.clearRect(0,0,cf.width,cf.height);return}cc.clearRect(0,0,cf.width,cf.height);
  C=C.filter(p=>p.life<p.max);for(const p of C){p.life++;p.vx*=.985;p.vy=p.vy*.985+p.g;p.x+=p.vx;p.y+=p.vy;p.rot+=p.vr;
    const a=Math.min(1,(p.max-p.life)/40);cc.save();cc.globalAlpha=a;cc.translate(p.x,p.y);cc.rotate(p.rot);
    if(p.shape==="coin"){const R=p.w*.9,gr=cc.createRadialGradient(-R*.3,-R*.3,R*.1,0,0,R);gr.addColorStop(0,"#B8FFE0");gr.addColorStop(.6,"#3DF5A6");gr.addColorStop(1,"#0f8f5a");
      cc.scale(1,Math.abs(Math.cos(p.life/7)));cc.fillStyle=gr;cc.beginPath();cc.arc(0,0,R,0,6.283);cc.fill();cc.strokeStyle="rgba(3,20,12,.5)";cc.lineWidth=R*.18;cc.beginPath();cc.arc(0,0,R*.62,0,6.283);cc.stroke()}
    else if(p.shape==="r"){cc.fillStyle=p.c;cc.fillRect(-p.w/2,-p.h/2,p.w,p.h)}
    else{cc.fillStyle=p.c;cc.beginPath();cc.arc(0,0,p.h*.7,0,6.283);cc.fill()}cc.restore()}}

/* ───────── main loop: idle drift + fx ───────── */
let last=performance.now();
// promo: всё от АБСОЛЮТНОГО времени с периодами, кратными 4 с → бесшовный луп видео
// (колесо 180°/с = 2 оборота, кольцо 90°/с = 1 оборот, лампы период 200 мс).
let promoB=0;const promoT0=performance.now();
function loop(t){const dt=Math.min(64,t-last);last=t;
  if(PROMO){const e=performance.now()-promoT0;rot=e*.18;applyRot();
    document.documentElement.style.setProperty("--rr",(e*.09%360).toFixed(2)+"deg");
    const b=Math.floor(rot/STEP);if(b!==promoB){promoB=b;tick(t,600)}}
  else if(!busy&&!hold){rot+=dt*(ready?.012:.004);applyRot()}
  fxDraw(t);cfDraw();requestAnimationFrame(loop)}
function applyRot(){$("wheel").style.transform=`rotate(${rot}deg)`}

/* ───────── pointer tick ───────── */
let lastTickSnd=0,lastTickHap=0;
function tick(now,speed){const p=$("ptr");p.style.transition="none";p.style.transform=`rotate(${-Math.min(26,8+speed/90)}deg)`;
  void p.offsetWidth;p.style.transition="transform .16s cubic-bezier(.2,1.8,.4,1)";p.style.transform="rotate(0deg)";
  if(now-lastTickSnd>28){click();lastTickSnd=now}if(now-lastTickHap>45){haptic("sel");lastTickHap=now}}

/* ───────── api ───────── */
async function api(path,extra){const ctl=new AbortController(),to=setTimeout(()=>ctl.abort(),12000);
  try{const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},signal:ctl.signal,
      body:JSON.stringify(Object.assign({tgdata:tg?tg.initData:""},extra||{}))});
    const j=await r.json().catch(()=>({ok:false,error:"net"}));if(r.status===403)j.error="auth";return j}
  catch(e){return{ok:false,error:"net"}}finally{clearTimeout(to)}}
function toast(msg){const t=$("toast");t.textContent=msg;t.classList.add("on");clearTimeout(toast._t);toast._t=setTimeout(()=>t.classList.remove("on"),3200)}

/* ───────── states ───────── */
function fmtBal(n){return Number(n).toLocaleString("en-US")}
function setBal(n,animate){const from=balance;balance=n;const b=$("bal");
  if(!animate){b.textContent=fmtBal(n);return}count(b,from,n,1200,fmtBal);$("chip").classList.remove("pop");void $("chip").offsetWidth;$("chip").classList.add("pop")}
function count(node,from,to,ms,fmt){const t0=performance.now();(function f(t){const k=Math.min(1,(t-t0)/ms),e=1-Math.pow(1-k,3);
  node.textContent=(fmt||String)(Math.round(from+(to-from)*e));if(k<1)requestAnimationFrame(f)})(t0)}
function setReady(){ready=true;left=0;$("spinBtn").style.display="";$("spinBtn").disabled=false;$("spinBtn").textContent=T.spin;
  $("spinBtn").classList.add("pulse");$("cd").style.display="none";$("dep").style.display="none";leds("idle")}
function setCooldown(sec){ready=false;left=Math.max(0,sec|0);leftAt=performance.now();$("spinBtn").style.display="none";
  $("cd").style.display="block";$("dep").style.display="block";leds("cd");cdRender()}
function cdRender(){const rem=Math.max(0,Math.round(left-(performance.now()-leftAt)/1000));
  if(rem<=0&&!ready&&!busy){setReady();haptic("ok","success");return}
  const h=String(Math.floor(rem/3600)).padStart(2,"0"),m=String(Math.floor(rem%3600/60)).padStart(2,"0"),s=String(rem%60).padStart(2,"0");
  $("tm").innerHTML=`${h}<b>:</b>${m}<b>:</b>${s}`;const pct=Math.round((COOLDOWN-rem)/COOLDOWN*100);
  $("barI").style.width=pct+"%";$("pct").textContent=T.charging.replace("%PCT%",pct)}
setInterval(()=>{if(!ready&&$("cd").style.display==="block")cdRender()},1000);

/* ───────── spin ───────── */
function easeOut(k){return 1-Math.pow(1-k,5)}
function windBack(){return new Promise(res=>{const from=rot,to=rot-16,t0=performance.now(),ms=380;
  (function f(t){const k=Math.min(1,(t-t0)/ms),e=k<.5?2*k*k:1-Math.pow(-2*k+2,2)/2;rot=from+(to-from)*e;applyRot();
    if(k<1)requestAnimationFrame(f);else res()})(t0)})}
function spinTo(target,ms){return new Promise(res=>{const from=rot,t0=performance.now();let prevB=Math.floor(from/STEP),prevA=from,prevT=t0;
  (function f(t){const k=Math.min(1,(t-t0)/ms);rot=from+(target-from)*easeOut(k);applyRot();
    const speed=Math.abs(rot-prevA)/Math.max(1,t-prevT)*1000;prevA=rot;prevT=t;
    $("speed").style.opacity=Math.min(.9,speed/1400).toFixed(3);
    if(hubAnim)hubAnim.setSpeed(1+Math.min(5,speed/300));
    const b=Math.floor(rot/STEP);if(b!==prevB){prevB=b;tick(t,speed)}
    if(k<1)requestAnimationFrame(f);else{$("speed").style.opacity=0;if(hubAnim)hubAnim.setSpeed(1);res()}})(t0)})}
async function spin(){if(busy||!ready)return;busy=true;audio();haptic("imp","medium");
  const btn=$("spinBtn");btn.disabled=true;btn.classList.remove("pulse");btn.textContent=T.spinning;leds("spin");
  $("hl").classList.remove("on");$("glow").classList.remove("gold");
  const req=api("/api/wheel/spin");await windBack();const r=await req;
  if(!r.ok){busy=false;leds("idle");btn.disabled=false;btn.textContent=T.spin;btn.classList.add("pulse");
    if(r.error==="cooldown"){setCooldown(r.left||0);toast(T.cooldown)}else toast(r.error==="auth"?T.err_auth:T.err_net);return}
  const vi=SECT.findIndex(s=>s.v===r.win),jit=(Math.random()*2-1)*STEP*.32;
  let target=-(vi*STEP+STEP/2+jit);while(target<rot+360*7)target+=360;
  await spinTo(target,7600);
  hold=true;  // колесо замирает на выигрыше — флажок не уползает на соседний сектор
  // settle: pointer catches the last pin
  const p=$("ptr");p.style.transition="transform .5s cubic-bezier(.2,2.2,.3,1)";p.style.transform="rotate(-9deg)";
  setTimeout(()=>{p.style.transform="rotate(0deg)"},120);
  win(r,vi)}
function win(r,vi){const jp=r.win===JACK;
  // подсветка ровно по границам выигравшего сектора (с учётом разброса остановки)
  const off=((vi*STEP+STEP/2+rot)%360+540)%360-180;_hlPath.setAttribute("transform",`rotate(${off.toFixed(2)})`);
  $("hl").classList.add("on");leds(jp?"jack":"win");
  haptic("ok","success");chime(jp);burst(jp?280:150,jp);
  if(jp){$("glow").classList.add("gold");$("stage").classList.add("shake");setTimeout(()=>$("stage").classList.remove("shake"),700);
    [0,180,360].forEach(d=>setTimeout(()=>haptic("imp","heavy"),d));setTimeout(()=>burst(160,true),550)}
  setTimeout(()=>{const card=$("card");card.classList.toggle("jp",jp);$("ovLbl").textContent=jp?T.jackpot:T.won;
    count($("ovNum"),0,r.win,700,v=>"+"+v);$("ovBal").textContent=fmtBal(r.prev);
    $("ov").classList.add("on");coin($("ovCoin"),{speed:jp?1.6:1.15});
    setTimeout(()=>count($("ovBal"),r.prev,r.balance,1100,fmtBal),500);setBal(r.balance,true)},900);
  setCooldown(r.left||COOLDOWN);busy=false}

/* ───────── buttons ───────── */
$("spinBtn").onclick=spin;
// «Главное меню» — ВСЕГДА есть выход: бот присылает главное меню в чат, апка закрывается.
let leaving=false;
async function goHome(){if(leaving)return;leaving=true;haptic("imp","light");
  $("okBtn").disabled=true;$("homeBtn").disabled=true;await api("/api/wheel/home");try{tg&&tg.close()}catch(e){}}
$("okBtn").onclick=goHome;$("homeBtn").onclick=goHome;$("backBtn").onclick=goHome;
try{if(tg&&tg.BackButton){tg.BackButton.onClick(goHome);tg.BackButton.show()}}catch(e){}
$("goBtn").onclick=async()=>{if(leaving)return;leaving=true;haptic("imp","light");$("goBtn").disabled=true;
  await api("/api/wheel/launch");try{tg&&tg.close()}catch(e){}};
function openDep(){haptic("imp","light");try{if(tg&&tg.openTelegramLink){tg.openTelegramLink(BOT+"?start=deposit");setTimeout(()=>{try{tg.close()}catch(e){}},350);return}}catch(e){}location.href=BOT+"?start=deposit"}
$("depBtn").onclick=openDep;$("ovDep").onclick=openDep;

/* ───────── texts ───────── */
$("cdLbl").textContent=T.next;$("depT").textContent=T.dep_title;$("depS").textContent=T.dep_sub;$("depBtn").textContent=T.dep_btn;
$("foot").textContent=T.foot;$("ovCred").textContent=T.credited;$("ovBalL").textContent=T.balance;
$("goBtn").innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 15c-1.5 1.3-2 5-2 5s3.7-.5 5-2c.7-.8.7-2.1-.1-2.9a2.2 2.2 0 0 0-2.9-.1z"/><path d="M12 15l-3-3a22 22 0 0 1 2-3.9A12.9 12.9 0 0 1 22 2c0 2.7-.8 7.5-6 11a22.4 22.4 0 0 1-4 2z"/><path d="M9 12H4s.6-3 2-4c1.6-1.1 5 0 5 0M12 15v5s3-.6 4-2c1.1-1.6 0-5 0-5"/></svg><span></span>';
$("goBtn").querySelector("span").textContent=T.launch;$("okBtn").textContent=T.home;$("homeBtn").textContent=T.home;
$("backT").textContent=T.back;
$("ovDep").textContent=T.dep_sub;sndIcon();

/* ───────── boot ───────── */
buildBezel();buildWheel();leds("idle");fxInit();addEventListener("resize",()=>{fxSize()});requestAnimationFrame(loop);
fetch("/wheel-assets/mint_coin.json").then(r=>r.json()).then(d=>{coinData=d;
  // монета: 180 кадров @60fps = 3 с; в промо скорости с периодом, кратным 4 с (2.25→1.33 с, 1.5→2 с)
  hubAnim=coin($("hubCoin"),{speed:PROMO?2.25:1});coin($("chipCoin"),{speed:.8});
  SECT.forEach(s=>coin(s._coin,s.v===JACK?{speed:PROMO?1.5:1.3}:{frame:0}))}).catch(()=>{});
if(PROMO){document.body.classList.add("promo");leds("promo")}
(async()=>{if(PROMO)return;
  if(!tg||!tg.initData){$("spinBtn").textContent=T.err_auth;toast(T.err_auth);return}
  const st=await api("/api/wheel/state");
  if(!st.ok){toast(st.error==="auth"?T.err_auth:T.err_net);$("spinBtn").textContent=T.spin;return}
  setBal(st.balance,false);if(st.ready)setReady();else setCooldown(st.left)})();
})();
</script>
</body>
</html>
"""


def _bot_mention() -> str:
    """@username нашего бота (из getMe → settings.bot_public_url); переводы архива зашивают чужой."""
    from bot.config import settings
    uname = (settings.bot_public_url or "").rstrip("/").rsplit("/", 1)[-1]
    return f"@{uname}" if uname and "." not in uname else "Telegram"


def _texts(lang: str) -> dict[str, str]:
    out = {k: t(f"wheel_app_{k}", lang=lang) for k in _TEXT_KEYS}
    out["err_auth"] = out["err_auth"].replace("@mintstyle_bot", _bot_mention())
    return out


def season_theme(now: datetime | None = None) -> str:
    """Новогодняя тема 1 декабря – 14 января (по Киеву), иначе обычная."""
    d = now or datetime.now(ZoneInfo("Europe/Kyiv"))
    return "ny" if d.month == 12 or (d.month == 1 and d.day <= 14) else "base"


def render_page(lang: str, promo: bool = False, v2: bool = False, theme: str | None = None) -> str:
    sectors = [{"v": s["v"], "kind": s["kind"], **({"fg": s["fg"]} if "fg" in s else {})}
               for s in wheel.VISUAL]
    tx = _texts(lang)
    # Знакомство с Минти (ШЕФ 22.11): кто уже видел его (рега/депозит/вывод) — «Снова я» (m_hi_known),
    # кто впервые — «Я Минти». Выбор — по флагу met из /api/wheel/state (см. wheel3d.py).
    for k in ("m_hi", "m_hi_ny"):
        if tx[f"{k}_known"].startswith("wheel_app_"):   # нет перевода → обычное знакомство
            tx[f"{k}_known"] = tx[k]

    def js(obj: object) -> str:  # JSON into <script>, safe against </script> breakout
        return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")

    repl = {
        "@@LANG@@": html.escape(lang, quote=True),
        "@@DIR@@": "rtl" if lang in _RTL else "ltr",
        "@@TITLE@@": html.escape(tx["title"]),
        "@@SUB@@": html.escape(tx["sub"]),
        "@@SPIN@@": html.escape(tx["spin"]),
        "@@TJS@@": js(tx),
        "@@SECTORS@@": js(sectors),
        "@@COOLDOWN@@": str(wheel.COOLDOWN_SEC),
        "@@JACKPOT@@": str(wheel.JACKPOT),
        "@@BOTURL@@": js(settings.bot_public_url),
        "@@PROMO@@": "true" if promo else "false",
        "@@THEME@@": js(theme or season_theme()),
    }
    if v2:
        from web.wheel3d import PAGE_3D
        page = PAGE_3D
    else:
        page = _PAGE
    for k, v in repl.items():
        page = page.replace(k, v)
    return page


# ─────────────────────────────── chat card ───────────────────────────────

async def _send_card(tg_id: int, win: int, bal: int, lang: str, mode: str) -> None:
    """Карточка выигрыша в чат с кнопкой запуска автотрейда (мост обратно в бота)."""
    from aiogram import Bot
    from aiogram.client.default import DefaultBotProperties
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from bot.premium_emoji import HOUSE, ROCKET, ZAP_TOPUP
    live = mode == "real"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_launch_real" if live else "btn_launch_demo", lang=lang),
                              callback_data="live:start" if live else "demo:start",
                              style="success", icon_custom_emoji_id=ROCKET)],
        [InlineKeyboardButton(text=t("btn_topup_mints", lang=lang), callback_data="real:start",
                              icon_custom_emoji_id=ZAP_TOPUP)],
        [InlineKeyboardButton(text=t("btn_home", lang=lang), callback_data="trade:start",
                              icon_custom_emoji_id=HOUSE)],
    ])
    bot = Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode="HTML"))
    try:
        await bot.send_message(tg_id, t("wheel_win", lang=lang, win=win, bal=bal), reply_markup=kb)
    except Exception as exc:  # noqa: BLE001 — карточка = мост, колесо уже выплачено
        logger.warning("wheel card failed tg=%s: %s", tg_id, exc)
    finally:
        await bot.session.close()


async def _card_later(tg_id: int, win: int, bal: int, lang: str, mode: str) -> None:
    try:
        await asyncio.sleep(_CARD_DELAY_S)
        await _send_card(tg_id, win, bal, lang, mode)
    except asyncio.CancelledError:
        pass
    finally:
        cur = _pending_cards.get(tg_id)
        if cur and cur[0] is asyncio.current_task():
            _pending_cards.pop(tg_id, None)


# ─────────────────────────────── routes ───────────────────────────────

def register_wheel_routes(
    app: web.Application, *,
    verify: Callable[..., dict | None],
    user_id: Callable[[dict], int | None],
    lead_lang: Callable[[int | None], Awaitable[str]],
) -> None:
    """Подключить колесо к aiohttp-приложению oauth_app (DI вместо импорта __main__)."""

    async def _auth(request: web.Request) -> int | None:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return None
        pairs = verify(str(body.get("tgdata", "")), settings.telegram_bot_token,
                       max_age=_INITDATA_MAX_AGE_S)
        return user_id(pairs) if pairs else None

    async def page(request: web.Request) -> web.Response:
        from bot.i18n import DEFAULT_LANG, SUPPORTED_LANGS
        raw = (request.query.get("lang") or DEFAULT_LANG).lower()
        # регистр не теряем: «en-NG» в SUPPORTED_LANGS с заглавными
        lang = next((x for x in SUPPORTED_LANGS if x.lower() == raw), DEFAULT_LANG)
        # 3D-колесо по умолчанию; v=1 — старое 2D (фолбэк, если у лида нет WebGL).
        # theme=ny|base — превью темы для ШЕФа, иначе тема по дате.
        theme = request.query.get("theme")
        theme = theme if theme in ("ny", "base") else None
        return web.Response(text=render_page(lang, v2=request.query.get("v") != "1", theme=theme), content_type="text/html",
                            headers={"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})

    async def state(request: web.Request) -> web.Response:
        tg_id = await _auth(request)
        if tg_id is None:
            return web.json_response({"ok": False, "error": "auth"}, status=403)
        lead = await get_lead(tg_id)
        if not lead:
            return web.json_response({"ok": False, "error": "nolead"}, status=404)
        left = wheel.remaining_cooldown(await get_wheel_last_at(tg_id))
        met = await minti_met(tg_id, mark=True)   # знаком ли с Минти ДО этого захода
        return web.json_response({"ok": True, "ready": left == 0, "left": left,
                                  "balance": int(lead.get("tokens") or 0), "met": met})

    async def spin(request: web.Request) -> web.Response:
        tg_id = await _auth(request)
        if tg_id is None:
            return web.json_response({"ok": False, "error": "auth"}, status=403)
        lead = await get_lead(tg_id)
        if not lead:
            return web.json_response({"ok": False, "error": "nolead"}, status=404)
        if not lead.get("access_token_enc"):
            # колесо — после регистрации (ШЕФ 23.11): у 22k незарегистрированных висит старый
            # анонс с кнопкой колеса; спин → карточка → рега в обход разминки. Закрыто.
            return web.json_response({"ok": False, "error": "auth"}, status=403)
        # Атомарный claim ДО ролла: параллельные запросы, кроме первого, получают cooldown.
        if not await claim_wheel_spin(tg_id, wheel.COOLDOWN_SEC):
            left = wheel.remaining_cooldown(await get_wheel_last_at(tg_id))
            return web.json_response({"ok": False, "error": "cooldown", "left": left})
        win = wheel.roll()
        bal = await add_tokens(tg_id, win)
        logger.info("wheel spin tg=%s win=%s bal=%s", tg_id, win, bal)
        lang = await lead_lang(tg_id)
        old = _pending_cards.pop(tg_id, None)
        if old:
            old[0].cancel()
        args = (tg_id, win, bal, lang, str(lead.get("mode") or "demo"))
        _pending_cards[tg_id] = (asyncio.create_task(_card_later(*args)), args)
        return web.json_response({"ok": True, "win": win, "balance": bal, "prev": bal - win,
                                  "left": wheel.COOLDOWN_SEC})

    async def launch(request: web.Request) -> web.Response:
        """«Запустить автотрейд» в мини-апке → карточка в чат СРАЗУ (а не через таймер)."""
        tg_id = await _auth(request)
        if tg_id is None:
            return web.json_response({"ok": False, "error": "auth"}, status=403)
        pending = _pending_cards.pop(tg_id, None)
        if pending and not pending[0].done():
            pending[0].cancel()
            await _send_card(*pending[1])  # та же карточка выигрыша, но сразу
        return web.json_response({"ok": True})

    async def home(request: web.Request) -> web.Response:
        """«Главное меню» из мини-апки → бот присылает главное меню в чат (выход есть всегда).
        Отложенная карточка выигрыша отменяется — меню уже показывает баланс Минтов."""
        tg_id = await _auth(request)
        if tg_id is None:
            return web.json_response({"ok": False, "error": "auth"}, status=403)
        pending = _pending_cards.pop(tg_id, None)
        if pending and not pending[0].done():
            pending[0].cancel()
        lead = await get_lead(tg_id) or {}
        lang = await lead_lang(tg_id)
        from aiogram import Bot
        from aiogram.client.default import DefaultBotProperties
        from bot.i18n import set_current_lang
        from bot.registration import deliver_entry
        set_current_lang(lang)
        bot = Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode="HTML"))
        try:
            await deliver_entry(bot, tg_id, tg_id, lead.get("first_name") or t("default_name", lang=lang))
        except Exception as exc:  # noqa: BLE001 — апка закроется в любом случае
            logger.warning("wheel home failed tg=%s: %s", tg_id, exc)
        finally:
            await bot.session.close()
        return web.json_response({"ok": True})

    app.router.add_get("/wheel-app", page)
    app.router.add_post("/api/wheel/home", home)
    app.router.add_post("/api/wheel/state", state)
    app.router.add_post("/api/wheel/spin", spin)
    app.router.add_post("/api/wheel/launch", launch)
    app.router.add_static("/wheel-assets/", ASSETS_DIR, follow_symlinks=False)
