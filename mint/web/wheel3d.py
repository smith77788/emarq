"""Колесо Фортуны 3D + талисман Минти (ШЕФ 21.11.2026, v3).

Three.js-сцена: студия (пол с отражением, задник, прожектор, мятные LED-стойки),
объёмное колесо (лак, хромированный обод, лампы, штифты, флажок), стойка с
рычагом. Минти — объёмная монета, лицо = НАСТОЯЩИЙ эмодзи-логотип Минта
(кадр анфас из mint_coin.tgs → mint_face.png), глаза сверху, руки-шланги в
перчатках, ноги в кедах. Минти сам дёргает рычаг — колесо идёт от рычага.

Исход спина решает сервер (/api/wheel/spin); клиент докручивает до сектора.
"""

PAGE_3D = r"""<!doctype html>
<html lang="@@LANG@@" dir="@@DIR@@">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>MINT · Wheel of Fortune</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script>setTimeout(function(){if(!window.__3dok){var u=new URL(location.href);u.searchParams.set("v","1");location.replace(u.toString())}},9000);</script>
<script type="importmap">{"imports":{"three":"/wheel-assets/three/three.module.min.js"}}</script>
<style>
@font-face{font-family:Rubik;src:url(/wheel-assets/fonts/rubik-arabic-wght-normal.woff2) format("woff2");font-weight:300 900;font-display:block;unicode-range:U+0600-06FF,U+0750-077F,U+0870-088E,U+0890-0891,U+0897-08E1,U+08E3-08FF,U+200C-200E,U+2010-2011,U+204F,U+2E41,U+FB50-FDFF,U+FE70-FE74,U+FE76-FEFC,U+102E0-102FB,U+10E60-10E7E,U+10EC2-10EC4,U+10EFC-10EFF,U+1EE00-1EE03,U+1EE05-1EE1F,U+1EE21-1EE22,U+1EE24,U+1EE27,U+1EE29-1EE32,U+1EE34-1EE37,U+1EE39,U+1EE3B,U+1EE42,U+1EE47,U+1EE49,U+1EE4B,U+1EE4D-1EE4F,U+1EE51-1EE52,U+1EE54,U+1EE57,U+1EE59,U+1EE5B,U+1EE5D,U+1EE5F,U+1EE61-1EE62,U+1EE64,U+1EE67-1EE6A,U+1EE6C-1EE72,U+1EE74-1EE77,U+1EE79-1EE7C,U+1EE7E,U+1EE80-1EE89,U+1EE8B-1EE9B,U+1EEA1-1EEA3,U+1EEA5-1EEA9,U+1EEAB-1EEBB,U+1EEF0-1EEF1}
@font-face{font-family:Rubik;src:url(/wheel-assets/fonts/rubik-cyrillic-ext-wght-normal.woff2) format("woff2");font-weight:300 900;font-display:block;unicode-range:U+0460-052F,U+1C80-1C8A,U+20B4,U+2DE0-2DFF,U+A640-A69F,U+FE2E-FE2F}
@font-face{font-family:Rubik;src:url(/wheel-assets/fonts/rubik-cyrillic-wght-normal.woff2) format("woff2");font-weight:300 900;font-display:block;unicode-range:U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116}
@font-face{font-family:Rubik;src:url(/wheel-assets/fonts/rubik-hebrew-wght-normal.woff2) format("woff2");font-weight:300 900;font-display:block;unicode-range:U+0307-0308,U+0590-05FF,U+200C-2010,U+20AA,U+25CC,U+FB1D-FB4F}
@font-face{font-family:Rubik;src:url(/wheel-assets/fonts/rubik-latin-ext-wght-normal.woff2) format("woff2");font-weight:300 900;font-display:block;unicode-range:U+0100-02BA,U+02BD-02C5,U+02C7-02CC,U+02CE-02D7,U+02DD-02FF,U+0304,U+0308,U+0329,U+1D00-1DBF,U+1E00-1E9F,U+1EF2-1EFF,U+2020,U+20A0-20AB,U+20AD-20C0,U+2113,U+2C60-2C7F,U+A720-A7FF}
@font-face{font-family:Rubik;src:url(/wheel-assets/fonts/rubik-latin-wght-normal.woff2) format("woff2");font-weight:300 900;font-display:block;unicode-range:U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215,U+FEFF,U+FFFD}
:root{--ink:#F4FFF9;--mint:#3DF5A6;--mintD:#0E8F58;--gold:#FFC83D;--goldD:#B7790A;--mute:#8FA79C;--card:rgba(16,24,21,.92);--line:#26362F}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;height:100%;background:#060B09;color:var(--ink);overflow:hidden;font-family:Rubik,system-ui,sans-serif;
 user-select:none;-webkit-user-select:none}
#gl{position:fixed;inset:0;width:100%;height:100%;display:block;z-index:0;touch-action:none}
#confetti{position:fixed;inset:0;z-index:30;pointer-events:none}
.top{position:fixed;left:0;right:0;top:0;z-index:20;display:flex;align-items:center;justify-content:space-between;
 padding:calc(12px + env(safe-area-inset-top)) 14px 0}
.pill{display:flex;align-items:center;height:40px;border-radius:13px;background:var(--card);border:1px solid var(--line);
 box-shadow:0 3px 0 rgba(0,0,0,.6);cursor:pointer}
.back{gap:2px;padding:0 14px 0 6px;font-weight:600;font-size:15px}
.back svg{width:22px;height:22px;color:var(--mint)}
.back:active,.snd:active{transform:translateY(2px)}
.tr{display:flex;gap:8px}
.snd{width:40px;justify-content:center;color:var(--mute)}
.snd svg{width:19px;height:19px}
.chip{gap:4px;padding:0 14px 0 5px;font-weight:800;font-size:17px;font-variant-numeric:tabular-nums;cursor:default}
.chip img{width:30px;height:30px}
.chip.pop{animation:pop .45s ease}
.panel{position:fixed;left:0;right:0;bottom:0;z-index:20;display:flex;flex-direction:column;align-items:center;gap:11px;
 padding:0 14px calc(12px + env(safe-area-inset-bottom))}
.panel>*{max-width:430px}
.b3{position:relative;width:100%;height:60px;border:0;border-radius:18px;cursor:pointer;font-family:Rubik;font-weight:900;
 font-size:22px;color:#05140D;background:var(--mint);box-shadow:0 6px 0 var(--mintD),0 14px 24px rgba(0,0,0,.5);
 transition:transform .08s,box-shadow .08s;display:flex;align-items:center;justify-content:center;gap:10px}
.b3::before{content:"";position:absolute;left:10px;right:10px;top:5px;height:42%;border-radius:12px 12px 20px 20px;
 background:linear-gradient(rgba(255,255,255,.4),rgba(255,255,255,0));pointer-events:none}
.b3:active{transform:translateY(5px);box-shadow:0 1px 0 var(--mintD),0 4px 10px rgba(0,0,0,.4)}
.b3[disabled]{background:#2B3B35;color:#83998F;box-shadow:0 6px 0 #18221E,0 14px 24px rgba(0,0,0,.4)}
.b3[disabled]::before{opacity:.25}
.b3.gold{color:#2A1900;background:var(--gold);box-shadow:0 5px 0 var(--goldD),0 10px 20px rgba(0,0,0,.4)}
.b3.gold:active{box-shadow:0 1px 0 var(--goldD)}
.b3.sm{height:50px;font-size:17px;border-radius:15px}
.b3.dark{color:var(--ink);background:#1D2A25;box-shadow:0 5px 0 #0B110F,0 10px 18px rgba(0,0,0,.4);font-weight:700}
.b3.dark::before{opacity:.15}
.b3.dark:active{box-shadow:0 1px 0 #0B110F}
.b3 svg{width:24px;height:24px;flex:none}
.box{width:100%;border-radius:18px;padding:12px 14px;background:var(--card);border:1px solid var(--line);box-shadow:0 4px 0 rgba(0,0,0,.6)}
.cd{display:none}
.cdrow{display:flex;align-items:center;justify-content:space-between;gap:10px}
.cd .lbl{font-weight:600;font-size:13.5px;color:var(--mute)}
.cd .tm{font-weight:800;font-size:30px;font-variant-numeric:tabular-nums;line-height:1.1}
.bat{display:flex;gap:4px;height:11px;margin:10px 0 12px}
.bat i{flex:1;border-radius:3px;background:#1E2B26}
.bat i.on{background:var(--mint)}
.bat i.nx{animation:charge 1s steps(2) infinite}
.cd .pct{font-weight:600;font-size:13px;color:var(--mute);text-align:right}
.toast{position:fixed;left:50%;top:calc(64px + env(safe-area-inset-top));transform:translate(-50%,-20px);opacity:0;z-index:90;
 padding:11px 16px;border-radius:14px;background:#3A1520;border:1px solid #6B2536;color:#FFD5DD;font-weight:600;font-size:14px;
 transition:all .3s;max-width:88vw;text-align:center}
.toast.on{opacity:1;transform:translate(-50%,0)}
.bub{position:fixed;left:0;top:0;z-index:50;max-width:230px;padding:10px 13px;border-radius:16px;background:#F4FFF9;color:#08130E;
 font-weight:600;font-size:14.5px;line-height:1.32;box-shadow:0 4px 0 #9FB8AD,0 12px 24px rgba(0,0,0,.45);opacity:0;
 transition:opacity .2s;pointer-events:none}
.bub.on{opacity:1}
.bub::before{content:"";position:absolute;left:-9px;top:14px;border:9px solid transparent;border-right-color:#F4FFF9;border-left:0}
.dim{position:fixed;inset:0;z-index:40;background:rgba(3,6,5,.45);opacity:0;pointer-events:none;transition:opacity .35s}
.dim.on{opacity:1;pointer-events:auto}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:45;display:flex;justify-content:center;padding:0 12px calc(12px + env(safe-area-inset-bottom));
 transform:translateY(110%);transition:transform .5s cubic-bezier(.2,1.15,.3,1)}
.sheet.on{transform:none}
.card{width:100%;max-width:430px;border-radius:26px;padding:16px 18px 14px;text-align:center;background:#15201C;border:2px solid #2A3D35;
 box-shadow:0 -6px 0 #0E1714 inset,0 -14px 40px rgba(0,0,0,.55)}
.card.jp{border-color:var(--gold)}
.card .lbl{font-weight:800;font-size:16px;color:var(--mint)}
.card.jp .lbl{color:var(--gold);font-size:20px;font-weight:900}
.win{display:flex;align-items:center;justify-content:center;gap:4px}
.win span{font-weight:900;font-size:74px;line-height:1.05;color:#fff;text-shadow:0 5px 0 var(--mintD),0 10px 22px rgba(0,0,0,.5)}
.card.jp .win span{text-shadow:0 5px 0 var(--goldD),0 10px 22px rgba(0,0,0,.5)}
.win img{width:64px;height:64px}
.card .bal{margin:4px 0 14px;font-weight:600;font-size:15px;color:var(--mute)}
.card .bal b{color:var(--ink);font-weight:800}
.card .gap{height:12px}
.card .deplink{margin-top:12px;font-weight:600;font-size:13.5px;color:var(--gold);cursor:pointer}
.boot{position:fixed;inset:0;z-index:100;background:#060B09;display:flex;align-items:center;justify-content:center;transition:opacity .5s}
.boot img{width:84px;height:84px;animation:bspin 1.2s ease-in-out infinite}
.boot.off{opacity:0;pointer-events:none}
body.promo .top,body.promo .panel,body.promo .bub{display:none}
@keyframes pop{40%{transform:scale(1.12)}}
@keyframes charge{50%{background:#2C5E48}}
@keyframes bspin{50%{transform:scaleX(-1)}}
</style>
</head>
<body>
<canvas id="gl"></canvas>
<div class="top">
  <div class="pill back" id="backBtn" role="button"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8"
    stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"/></svg><span id="backT"></span></div>
  <div class="tr"><div class="pill snd" id="snd" role="button" aria-label="sound"></div>
    <div class="pill chip" id="chip"><img id="chipCoin" src="/wheel-assets/mint_face.png" alt=""><span id="bal">—</span></div></div>
</div>
<div class="panel" id="panel">
  <button class="b3" id="spinBtn" disabled>@@SPIN@@</button>
  <div class="box cd" id="cd">
    <div class="cdrow"><div><div class="lbl" id="cdLbl"></div><div class="tm" id="tm">00:00:00</div></div><div class="pct" id="pct"></div></div>
    <div class="bat" id="bat"></div>
    <button class="b3 gold sm" id="depBtn"></button>
  </div>
  <button class="b3 dark sm" id="homeBtn"></button>
</div>
<div class="bub" id="bub"></div>
<div class="dim" id="dim"></div>
<div class="sheet" id="sheet"><div class="card" id="card">
  <div class="lbl" id="ovLbl"></div>
  <div class="win"><span id="ovNum">+0</span><img src="/wheel-assets/mint_face.png" alt=""></div>
  <div class="bal"><span id="ovBalL"></span> <b id="ovBal">0</b></div>
  <button class="b3" id="goBtn"></button>
  <div class="gap"></div>
  <button class="b3 dark sm" id="okBtn"></button>
  <div class="deplink" id="ovDep"></div>
</div></div>
<canvas id="confetti"></canvas>
<div class="toast" id="toast"></div>
<div class="boot" id="boot"><img src="/wheel-assets/mint_face.png" alt=""></div>

<script type="module">
import * as THREE from "three";
import {RoomEnvironment} from "/wheel-assets/three/RoomEnvironment.js";
import {EffectComposer} from "/wheel-assets/three/jsm/postprocessing/EffectComposer.js";
import {RenderPass} from "/wheel-assets/three/jsm/postprocessing/RenderPass.js";
import {UnrealBloomPass} from "/wheel-assets/three/jsm/postprocessing/UnrealBloomPass.js";
import {OutputPass} from "/wheel-assets/three/jsm/postprocessing/OutputPass.js";

const T=@@TJS@@, SECT=@@SECTORS@@, COOLDOWN=@@COOLDOWN@@, BOT=@@BOTURL@@, JACK=@@JACKPOT@@, PROMO=@@PROMO@@, NY=@@THEME@@==="ny";
const HI=NY?"m_hi_ny":"m_hi";
const tg=(window.Telegram&&Telegram.WebApp)||null;
const $=id=>document.getElementById(id);
const N=SECT.length, STEP=360/N, D2R=Math.PI/180;
// все анимации на одних часах: время кадра = performance.now() (а не метка rAF)
{const raf=window.requestAnimationFrame.bind(window);window.requestAnimationFrame=cb=>raf(()=>cb(performance.now()))}
let rot=0,busy=false,ready=false,hold=false,left=0,balance=0,leftAt=0,mode="boot";

function haptic(k,a){try{const h=tg&&tg.HapticFeedback;if(!h)return;if(k==="sel")h.selectionChanged();else if(k==="imp")h.impactOccurred(a||"light");else h.notificationOccurred(a||"success")}catch(e){}}
if(tg){try{tg.ready();tg.expand();tg.setHeaderColor&&tg.setHeaderColor("#060B09");tg.setBackgroundColor&&tg.setBackgroundColor("#060B09");tg.disableVerticalSwipes&&tg.disableVerticalSwipes()}catch(e){}}
const NAME=(()=>{try{return((tg&&tg.initDataUnsafe&&tg.initDataUnsafe.user&&tg.initDataUnsafe.user.first_name)||"").slice(0,18)}catch(e){return""}})();

/* ═══════════════ renderer / scene ═══════════════ */
const canvas=$("gl");
let R;try{R=new THREE.WebGLRenderer({canvas,antialias:true,powerPreference:"high-performance"})}catch(e){const u=new URL(location.href);u.searchParams.set("v","1");location.replace(u.toString());throw e}
R.setPixelRatio(Math.min(devicePixelRatio||1,2.5));R.outputColorSpace=THREE.SRGBColorSpace;
R.toneMapping=THREE.LinearToneMapping;R.toneMappingExposure=1.08;R.shadowMap.enabled=true;R.shadowMap.type=THREE.PCFSoftShadowMap;
const S=new THREE.Scene();
S.background=(()=>{const c=document.createElement("canvas");c.width=8;c.height=512;const x=c.getContext("2d");
  const g=x.createLinearGradient(0,0,0,512);if(NY){g.addColorStop(0,"#0A1446");g.addColorStop(.4,"#123A6B");g.addColorStop(.66,"#0B3B4A");g.addColorStop(1,"#04121A")}else{g.addColorStop(0,"#1B0B3A");g.addColorStop(.38,"#0E2A44");g.addColorStop(.62,"#063A33");g.addColorStop(1,"#03140F")}
  x.fillStyle=g;x.fillRect(0,0,8,512);const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;return t})();
const pmrem=new THREE.PMREMGenerator(R);S.environment=pmrem.fromScene(new RoomEnvironment(R),.04).texture;
let composer=null,bloom=null;
const CAM=new THREE.PerspectiveCamera(30,1,.1,60);

const loader=new THREE.TextureLoader();
const faceTex=loader.load("/wheel-assets/mint_face.png");faceTex.colorSpace=THREE.SRGBColorSpace;faceTex.anisotropy=8;
const LOGO_MINT=0x84F5BF;

/* свет: прожектор спереди-сверху (тени), мятные контровые, тёплый от ламп */
S.add(new THREE.HemisphereLight(0xD8FFF0,0x1A0C33,.5));
const key=new THREE.SpotLight(0xFFF4E0,48,24,.55,.55,1.5);key.position.set(2.2,7.5,6.5);key.target.position.set(0,1.2,0);
key.castShadow=true;key.shadow.mapSize.set(1024,1024);key.shadow.bias=-.0004;key.shadow.radius=4;S.add(key,key.target);
const rimL=new THREE.PointLight(0x3DF5A6,18,10,1.6);rimL.position.set(-3,3.2,-2);S.add(rimL);
const rimR=new THREE.PointLight(0xFF3DB5,16,10,1.6);rimR.position.set(3.2,2.6,-2);S.add(rimR);
const warm=new THREE.PointLight(0xFFD58A,0,7,1.8);warm.position.set(0,2.2,1.6);S.add(warm);

/* студия: пол-лак, полукруглый задник, LED-стойки, ореол за колесом */
function radTex(inner,outer){const c=document.createElement("canvas");c.width=c.height=256;const x=c.getContext("2d");
  const g=x.createRadialGradient(128,128,0,128,128,128);g.addColorStop(0,inner);g.addColorStop(1,outer);x.fillStyle=g;x.fillRect(0,0,256,256);
  const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;return t}
const glowTex=radTex("rgba(255,255,255,1)","rgba(255,255,255,0)");
const floor=new THREE.Mesh(new THREE.CircleGeometry(14,96),new THREE.MeshStandardMaterial({color:0x0A1626,roughness:.22,metalness:.6,envMapIntensity:.35}));
floor.rotation.x=-Math.PI/2;floor.receiveShadow=true;S.add(floor);
const pool=new THREE.Mesh(new THREE.CircleGeometry(3.2,64),new THREE.MeshBasicMaterial({map:(NY?radTex("rgba(200,230,255,.22)","rgba(200,230,255,0)"):radTex("rgba(61,245,166,.2)","rgba(61,245,166,0)")),transparent:true,depthWrite:false}));
pool.rotation.x=-Math.PI/2;pool.position.set(0,.003,.4);S.add(pool);
// задник: арка из ламп за колесом + цветные лучи прожекторов + золотые блёстки
const TREE_LIGHTS=[];
function tree(x,z,sc){const g=new THREE.Group();g.position.set(x,0,z);g.scale.setScalar(sc);S.add(g);
  const nm=new THREE.MeshStandardMaterial({color:0x0E6B3A,roughness:.6,emissive:0x05301A,emissiveIntensity:.4});
  [[.62,.9,.75],[.5,.78,1.25],[.36,.66,1.7]].forEach(([r,h,y])=>{const c=new THREE.Mesh(new THREE.ConeGeometry(r,h,24),nm);c.position.y=y;c.castShadow=true;g.add(c)});
  const trunk=new THREE.Mesh(new THREE.CylinderGeometry(.08,.1,.35,12),new THREE.MeshStandardMaterial({color:0x4A2E14}));trunk.position.y=.2;g.add(trunk);
  const star=new THREE.Mesh(new THREE.OctahedronGeometry(.12),new THREE.MeshStandardMaterial({color:0xFFD36B,emissive:0xFFC94A,emissiveIntensity:3.2}));star.position.y=2.1;g.add(star);
  for(let i=0;i<14;i++){const lv=i/14,y=.5+lv*1.4,r=.55*(1-lv*.75),a=i*2.4;
    const m=new THREE.MeshStandardMaterial({color:0xffffff,emissive:0xff0000,emissiveIntensity:2.8});
    const b=new THREE.Mesh(new THREE.SphereGeometry(.045,10,8),m);b.position.set(Math.cos(a)*r,y,Math.sin(a)*r+.05);g.add(b);TREE_LIGHTS.push(m)}}
if(NY){tree(-2.35,-1.7,1.25);tree(2.35,-1.7,1.25)}
const ARCH=[];
for(let i=0;i<=26;i++){const a=Math.PI*(i/26),x=Math.cos(a)*2.55,y=1.0+Math.sin(a)*2.85;
  const m=new THREE.MeshStandardMaterial({color:0x332a10,emissive:0xFFC94A,emissiveIntensity:0});
  const b=new THREE.Mesh(new THREE.SphereGeometry(.07,14,10),m);b.position.set(x,y,-1.3);S.add(b);ARCH.push(m)}
const archRing=new THREE.Mesh(new THREE.TorusGeometry(2.55,.05,12,96,Math.PI),new THREE.MeshStandardMaterial({color:0xFFC94A,metalness:1,roughness:.25}));
archRing.position.set(0,1.0,-1.36);archRing.scale.set(1,2.85/2.55,1);S.add(archRing);
function beamTex(){const c=document.createElement("canvas");c.width=64;c.height=256;const x=c.getContext("2d");
  const g=x.createLinearGradient(0,0,0,256);g.addColorStop(0,"rgba(255,255,255,.85)");g.addColorStop(1,"rgba(255,255,255,0)");x.fillStyle=g;x.fillRect(0,0,64,256);
  const h=x.createLinearGradient(0,0,64,0);h.addColorStop(0,"rgba(0,0,0,1)");h.addColorStop(.5,"rgba(0,0,0,0)");h.addColorStop(1,"rgba(0,0,0,1)");
  x.globalCompositeOperation="destination-out";x.fillStyle=h;x.fillRect(0,0,64,256);const t=new THREE.CanvasTexture(c);return t}
const BT=beamTex(),BEAMS=[];
(NY?[[-3.4,7.2,-2.2,0x9FD8FF,.5],[3.4,7.2,-2.2,0xFFFFFF,-.5],[-1.4,7.6,-2.6,0x7FB8FF,.18],[1.4,7.6,-2.6,0xFFC94A,-.18]]:[[-3.4,7.2,-2.2,0x3DF5A6,.5],[3.4,7.2,-2.2,0xFF3DB5,-.5],[-1.4,7.6,-2.6,0x4FA3FF,.18],[1.4,7.6,-2.6,0xFFC94A,-.18]]).forEach(([x,y,z,c,tilt],i)=>{
  const m=new THREE.Mesh(new THREE.ConeGeometry(1.25,8,32,1,true),new THREE.MeshBasicMaterial({map:BT,color:c,transparent:true,opacity:.07,
    blending:THREE.AdditiveBlending,depthWrite:false,side:THREE.DoubleSide}));
  m.geometry.translate(0,-4,0);m.geometry.rotateX(Math.PI);m.position.set(x,y,z);m.rotation.z=tilt;S.add(m);BEAMS.push({m,tilt,ph:i*1.7})});
const SPK=(()=>{const n=NY?260:160,pos=new Float32Array(n*3),col=new Float32Array(n*3),pal=NY?[[1,1,1],[.85,.93,1],[1,1,1],[.75,.88,1]]:[[1,.85,.35],[.45,1,.75],[1,.45,.8],[.6,.8,1]];
  for(let i=0;i<n;i++){pos[i*3]=(Math.random()-.5)*7;pos[i*3+1]=Math.random()*6;pos[i*3+2]=NY?-2.6+Math.random()*4.4:-2.6+Math.random()*2.4;const c=pal[i%4];col.set(c,i*3)}
  const g=new THREE.BufferGeometry();g.setAttribute("position",new THREE.BufferAttribute(pos,3));g.setAttribute("color",new THREE.BufferAttribute(col,3));
  const st=(()=>{const c=document.createElement("canvas");c.width=c.height=64;const x=c.getContext("2d");const r=x.createRadialGradient(32,32,0,32,32,32);
    r.addColorStop(0,"rgba(255,255,255,1)");r.addColorStop(.25,"rgba(255,255,255,.7)");r.addColorStop(1,"rgba(255,255,255,0)");x.fillStyle=r;x.fillRect(0,0,64,64);
    x.fillStyle="rgba(255,255,255,.9)";x.fillRect(30,4,4,56);x.fillRect(4,30,56,4);return new THREE.CanvasTexture(c)})();
  const pts=new THREE.Points(g,new THREE.PointsMaterial({size:.09,map:st,vertexColors:true,transparent:true,depthWrite:false,blending:THREE.AdditiveBlending}));
  S.add(pts);return pts})();
for(const sx of [-1,1]){
  const led=new THREE.Mesh(new THREE.BoxGeometry(.08,5,.08),new THREE.MeshStandardMaterial({color:0x0,emissive:sx<0?0x3DF5A6:0xFF3DB5,emissiveIntensity:2.4}));
  led.position.set(sx*2.9,2.5,-2.6);S.add(led);
  const g=new THREE.Sprite(new THREE.SpriteMaterial({map:glowTex,color:sx<0?0x3DF5A6:0xFF3DB5,transparent:true,opacity:.14,blending:THREE.AdditiveBlending,depthWrite:false}));
  g.scale.set(1.6,6,1);g.position.copy(led.position);S.add(g)}
const halo=new THREE.Sprite(new THREE.SpriteMaterial({map:glowTex,color:0xFFD36B,transparent:true,opacity:.05,blending:THREE.AdditiveBlending,depthWrite:false}));
halo.scale.set(6.4,6.4,1);halo.position.set(0,2.3,-.6);S.add(halo);

/* ═══════════════ колесо ═══════════════ */
const WR=1.2, WY=2.32;           // радиус лица, высота центра
const chrome=new THREE.MeshStandardMaterial({color:0xFFC94A,metalness:1,roughness:.2,emissive:0x3A2400,emissiveIntensity:.25});
const steel=new THREE.MeshStandardMaterial({color:0xE6EEEA,metalness:1,roughness:.16});
const darkMetal=new THREE.MeshPhysicalMaterial({color:0x0B5A3E,metalness:.3,roughness:.3,clearcoat:1,clearcoatRoughness:.1});
// каждый сектор — свой сочный цвет (по номиналу), джекпот — золото
const VIVID={1:["#2FE39A","#7DFFC8"],2:["#16C6E8","#7BE9FF"],3:["#3D6BFF","#86A6FF"],5:["#FF5A5F","#FF9A9D"],8:["#E43DB5","#FF8FDB"],10:["#8B4DFF","#C2A0FF"],15:["#FF8A1F","#FFC080"],25:["#FFC23A","#FFF0A8"]};
const FILL={mint:"#2FE39A",blue:"#4F7DF5",gold:"#FFC23A",dark:"#14211C"},INK={mint:"#062B1C",blue:"#0A1638",gold:"#3A2400"};
const DARKFG={mint:"#3DF5A6",blue:"#8DABFF",ink:"#F4FFF9"};
function faceCanvas(img){const c=document.createElement("canvas");c.width=c.height=2048;const x=c.getContext("2d"),C=1024,Rr=1024;
  SECT.forEach((sc,i)=>{const a0=(i*STEP-90)*D2R,a1=((i+1)*STEP-90)*D2R;x.beginPath();x.moveTo(C,C);x.arc(C,C,Rr,a0,a1);x.closePath();
    const vv=VIVID[sc.v]||[FILL[sc.kind],FILL[sc.kind]],sg=x.createRadialGradient(C,C,Rr*.2,C,C,Rr);sg.addColorStop(0,vv[0]);sg.addColorStop(.72,vv[0]);sg.addColorStop(1,vv[1]);x.fillStyle=sg;x.fill();
    // фаска по внешнему краю сектора
    x.save();x.clip();const g=x.createRadialGradient(C,C,Rr*.84,C,C,Rr);g.addColorStop(0,"rgba(255,255,255,0)");
    g.addColorStop(.75,sc.kind==="dark"?"rgba(255,255,255,.05)":"rgba(255,255,255,.22)");g.addColorStop(1,"rgba(0,0,0,.25)");x.fillStyle=g;x.fillRect(0,0,2048,2048);x.restore()});
  const sh=x.createRadialGradient(C,C,0,C,C,Rr);sh.addColorStop(0,"rgba(0,0,0,.22)");sh.addColorStop(.5,"rgba(0,0,0,.0)");sh.addColorStop(1,"rgba(0,0,0,0)");
  x.fillStyle=sh;x.beginPath();x.arc(C,C,Rr,0,7);x.fill();
  for(let i=0;i<N;i++){const a=(i*STEP-90)*D2R;x.strokeStyle="#FFD86B";x.lineWidth=16;x.beginPath();x.moveTo(C+Math.cos(a)*300,C+Math.sin(a)*300);
    x.lineTo(C+Math.cos(a)*Rr,C+Math.sin(a)*Rr);x.stroke()}
  SECT.forEach((sc,i)=>{const c=(i*STEP+STEP/2)*D2R,dark=sc.kind==="dark";x.save();x.translate(C,C);x.rotate(c);
    x.font=`900 ${sc.v>=10?250:290}px Rubik`;x.textAlign="center";x.textBaseline="middle";
    if(sc.v!==JACK){x.save();x.translate(0,14);x.lineWidth=34;x.strokeStyle="rgba(0,0,0,.38)";x.lineJoin="round";x.strokeText(sc.v,0,-600);x.restore();x.lineWidth=22;x.strokeStyle="rgba(10,10,30,.55)";x.lineJoin="round";x.strokeText(sc.v,0,-600)}
    x.fillStyle=sc.v===JACK?"#3A2400":"#FFFFFF";x.fillText(sc.v,0,-600);
    if(sc.v===JACK){let jw=(T.jackpot||"JACKPOT").replace(/[!！¡]/g,"").trim();if(!/^[\p{Script=Latin}\p{Script=Cyrillic}\p{Script=Greek}\s'-]+$/u.test(jw))jw="JACKPOT";let fs=70;x.font=`800 ${fs}px Rubik`;const mw=x.measureText(jw).width;if(mw>300){fs=Math.max(38,Math.floor(fs*300/mw));x.font=`800 ${fs}px Rubik`}x.fillStyle="#3A2400";x.fillText(jw,0,-420)}
    if(img){x.globalAlpha=sc.kind==="dark"?.95:.9;x.drawImage(img,-62,-930,124,124)}x.restore()});
  const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.anisotropy=8;return t}
const wheelG=new THREE.Group();wheelG.position.set(0,WY,0);S.add(wheelG);
const spinG=new THREE.Group();wheelG.add(spinG);
const faceMat=new THREE.MeshPhysicalMaterial({color:0xffffff,roughness:.4,metalness:0,clearcoat:.55,clearcoatRoughness:.2,envMapIntensity:.3,emissive:0xffffff,emissiveIntensity:.04});
const face=new THREE.Mesh(new THREE.CircleGeometry(WR,128),faceMat);face.position.z=.096;face.receiveShadow=true;spinG.add(face);
const disc=new THREE.Mesh(new THREE.CylinderGeometry(WR,WR,.16,96),darkMetal);disc.rotation.x=Math.PI/2;disc.castShadow=true;spinG.add(disc);
const pinMat=chrome;
for(let i=0;i<N;i++){const a=(90-i*STEP)*D2R,p=new THREE.Group();p.position.set(Math.cos(a)*1.1,Math.sin(a)*1.1,.09);
  const st=new THREE.Mesh(new THREE.CylinderGeometry(.028,.028,.13,16),pinMat);st.rotation.x=Math.PI/2;st.position.z=.065;
  const hd=new THREE.Mesh(new THREE.SphereGeometry(.045,20,14),pinMat);hd.position.z=.13;p.add(st,hd);spinG.add(p)}
// хаб: хром + НАСТОЯЩИЙ логотип Минта
const hub=new THREE.Mesh(new THREE.CylinderGeometry(.3,.33,.16,64),chrome);hub.rotation.x=Math.PI/2;hub.position.z=.16;spinG.add(hub);
const hubFace=new THREE.Mesh(new THREE.CircleGeometry(.27,64),new THREE.MeshStandardMaterial({map:faceTex,roughness:.3,metalness:.1,transparent:true}));
hubFace.position.z=.245;spinG.add(hubFace);
// подсветка выигравшего сектора
const hlMat=new THREE.MeshBasicMaterial({color:0xffffff,transparent:true,opacity:0,depthWrite:false,blending:THREE.AdditiveBlending});
const hlG=new THREE.Group();const hl=new THREE.Mesh(new THREE.RingGeometry(.34,WR*.99,32,1,Math.PI/2-STEP/2*D2R,STEP*D2R),hlMat);hl.position.z=.1;hlG.add(hl);spinG.add(hlG);
// неподвижный обод: тёмное кольцо + хром + лампы
const bezel=new THREE.Mesh(new THREE.TorusGeometry(1.3,.11,24,128),darkMetal);bezel.position.z=.06;bezel.castShadow=true;wheelG.add(bezel);
const lipO=new THREE.Mesh(new THREE.TorusGeometry(1.42,.055,20,128),chrome);lipO.position.z=.06;wheelG.add(lipO);
const lipI=new THREE.Mesh(new THREE.TorusGeometry(1.2,.03,16,128),chrome);lipI.position.z=.12;wheelG.add(lipI);
const BULBS=[];
for(let i=0;i<24;i++){const a=(90-i*15)*D2R,x=Math.cos(a)*1.31,y=Math.sin(a)*1.31;
  const m=new THREE.MeshStandardMaterial({color:0x3a3226,emissive:0xFFE3A0,emissiveIntensity:0,roughness:.25});
  const b=new THREE.Mesh(new THREE.SphereGeometry(.05,16,12),m);b.position.set(x,y,.17);wheelG.add(b);
  const sock=new THREE.Mesh(new THREE.CylinderGeometry(.06,.06,.04,16),chrome);sock.rotation.x=Math.PI/2;sock.position.set(x,y,.14);wheelG.add(sock);
  const g=new THREE.Sprite(new THREE.SpriteMaterial({map:glowTex,color:0xFFD98A,transparent:true,opacity:0,blending:THREE.AdditiveBlending,depthWrite:false}));
  g.scale.set(.34,.34,1);g.position.set(x,y,.22);wheelG.add(g);BULBS.push({m,g})}
// флажок (хром-капля с мятным камнем) — пивот сверху
const ptrG=new THREE.Group();ptrG.position.set(0,1.5,.22);wheelG.add(ptrG);
{const sh=new THREE.Shape();sh.moveTo(0,-.36);sh.lineTo(-.13,-.02);sh.absarc(0,.02,.135,Math.PI*1.07,-Math.PI*.07,true);sh.lineTo(0,-.36);
 const pg=new THREE.ExtrudeGeometry(sh,{depth:.06,bevelEnabled:true,bevelThickness:.025,bevelSize:.02,bevelSegments:4,curveSegments:24});
 const p=new THREE.Mesh(pg,chrome);p.position.z=-.03;p.castShadow=true;ptrG.add(p);
 const gem=new THREE.Mesh(new THREE.SphereGeometry(.065,24,16),new THREE.MeshPhysicalMaterial({color:0x3DF5A6,emissive:0x0E8F58,emissiveIntensity:.6,roughness:.1,clearcoat:1}));
 gem.position.set(0,.02,.07);ptrG.add(gem)}
// стойка
const post=new THREE.Mesh(new THREE.CylinderGeometry(.14,.2,WY,32),darkMetal);post.position.set(0,WY/2,-.2);post.castShadow=true;S.add(post);
const base=new THREE.Mesh(new THREE.CylinderGeometry(.85,.95,.14,64),darkMetal);base.position.set(0,.07,-.1);base.castShadow=true;base.receiveShadow=true;S.add(base);
const baseLip=new THREE.Mesh(new THREE.TorusGeometry(.9,.03,12,96),new THREE.MeshStandardMaterial({color:0,emissive:0x3DF5A6,emissiveIntensity:2.2}));
baseLip.rotation.x=Math.PI/2;baseLip.position.set(0,.145,-.1);S.add(baseLip);
// пульт с рычагом
const LV={x:.78,y:.72,z:.3};
const boxM=new THREE.Mesh(new THREE.BoxGeometry(.42,.62,.42),darkMetal);boxM.position.set(.78,.31,.3);boxM.castShadow=true;boxM.receiveShadow=true;S.add(boxM);
const stripe=new THREE.Mesh(new THREE.BoxGeometry(.43,.04,.43),new THREE.MeshStandardMaterial({color:0,emissive:0xFFC94A,emissiveIntensity:2.2}));
stripe.position.set(.78,.5,.3);S.add(stripe);
const lever=new THREE.Group();lever.position.set(LV.x,LV.y-.1,LV.z);S.add(lever);
{const pv=new THREE.Mesh(new THREE.CylinderGeometry(.075,.075,.12,24),chrome);pv.rotation.x=Math.PI/2;lever.add(pv);
 const rod=new THREE.Mesh(new THREE.CylinderGeometry(.026,.03,.62,16),chrome);rod.position.y=.31;rod.castShadow=true;lever.add(rod);
 const knob=new THREE.Mesh(new THREE.SphereGeometry(.1,32,24),new THREE.MeshPhysicalMaterial({color:0xFF2E4D,roughness:.12,clearcoat:1,emissive:0x5A0010,emissiveIntensity:.5}));
 knob.position.y=.66;knob.castShadow=true;lever.add(knob);lever.userData.knob=knob}
lever.rotation.z=-.1;

/* ═══════════════ Минти (3D) ═══════════════ */
const mintMat=new THREE.MeshPhysicalMaterial({color:0x5CF5B4,roughness:.28,metalness:0,clearcoat:.8,emissive:0x1F9C68,emissiveIntensity:.45,envMapIntensity:.5});
const rimTex=(()=>{const c=document.createElement("canvas");c.width=256;c.height=16;const x=c.getContext("2d");
  x.fillStyle="#84F5BF";x.fillRect(0,0,256,16);x.fillStyle="#2E8A63";for(let i=0;i<32;i++)x.fillRect(i*8+5,2,3,12);
  const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.wrapS=THREE.RepeatWrapping;t.repeat.set(2,1);return t})();
const whiteMat=new THREE.MeshStandardMaterial({color:0xFFFFFF,roughness:.45,envMapIntensity:.4});
const inkMat=new THREE.MeshStandardMaterial({color:0x050807,roughness:.2});
const MZ=new THREE.Group();MZ.scale.setScalar(1.3);S.add(MZ);
const body=new THREE.Group();MZ.add(body);
const BR=.38;
const coinSide=new THREE.Mesh(new THREE.CylinderGeometry(BR,BR,.13,64,1,true),new THREE.MeshStandardMaterial({map:rimTex,emissiveMap:rimTex,emissive:0xffffff,emissiveIntensity:.25,roughness:.3,metalness:.1,envMapIntensity:.35}));
coinSide.rotation.x=Math.PI/2;coinSide.castShadow=true;body.add(coinSide);
const coinFront=new THREE.Mesh(new THREE.CircleGeometry(BR,64),new THREE.MeshStandardMaterial({map:faceTex,emissiveMap:faceTex,emissive:0xffffff,emissiveIntensity:.5,roughness:.25,metalness:0,envMapIntensity:.3}));
coinFront.position.z=.065;body.add(coinFront);
const coinBack=new THREE.Mesh(new THREE.CircleGeometry(BR,64),mintMat);coinBack.position.z=-.065;coinBack.rotation.y=Math.PI;body.add(coinBack);
if(NY){const hat=new THREE.Group();hat.position.set(-.04,.36,-.03);hat.rotation.z=.32;body.add(hat);
  const red=new THREE.MeshStandardMaterial({color:0xD7192F,roughness:.6,emissive:0x400008,emissiveIntensity:.4}),fur=new THREE.MeshStandardMaterial({color:0xFFFFFF,roughness:.95});
  const cone=new THREE.Mesh(new THREE.ConeGeometry(.21,.42,28),red);cone.position.y=.24;cone.rotation.z=.12;cone.castShadow=true;hat.add(cone);
  const brim=new THREE.Mesh(new THREE.TorusGeometry(.2,.055,12,32),fur);brim.rotation.x=Math.PI/2;brim.scale.set(1,1,.85);brim.position.y=.04;hat.add(brim);
  const pom=new THREE.Mesh(new THREE.SphereGeometry(.065,16,12),fur);pom.position.set(-.06,.46,0);hat.add(pom)}
// глаза сидят на верхнем крае монеты, логотип остаётся целым
const eyes=[];
for(const sx of [-1,1]){const g=new THREE.Group();g.position.set(sx*.13,.31,.07);
  const ball=new THREE.Mesh(new THREE.SphereGeometry(.105,32,24),whiteMat);ball.scale.set(1,1.15,.8);ball.castShadow=true;g.add(ball);
  const pup=new THREE.Mesh(new THREE.SphereGeometry(.052,24,16),inkMat);pup.position.z=.072;g.add(pup);
  const gl=new THREE.Mesh(new THREE.SphereGeometry(.016,12,8),new THREE.MeshBasicMaterial({color:0xffffff}));gl.position.set(-.02,.025,.115);g.add(gl);
  const brow=new THREE.Mesh(new THREE.CapsuleGeometry(.018,.08,4,8),mintMat);brow.rotation.z=Math.PI/2+sx*.15;brow.position.set(0,.16,.05);g.add(brow);
  body.add(g);eyes.push({g,pup,gl,brow,sx})}
// рот — у нижнего края, под логотипом
const mouthG=new THREE.Group();mouthG.position.set(.05,-.29,.068);body.add(mouthG);
const smile=new THREE.Mesh(new THREE.TorusGeometry(.055,.014,10,24,Math.PI),mintMat);smile.rotation.z=Math.PI;mouthG.add(smile);
const openM=new THREE.Mesh(new THREE.CircleGeometry(.06,32,Math.PI,Math.PI),new THREE.MeshStandardMaterial({color:0x0E8F58,roughness:.5}));openM.position.z=.002;mouthG.add(openM);
const ohM=new THREE.Mesh(new THREE.CircleGeometry(.036,24),new THREE.MeshStandardMaterial({color:0x0E8F58}));ohM.scale.y=1.3;mouthG.add(ohM);
// руки/ноги: «шланги» + перчатки + кеды
const limbMat=mintMat;
function mkLimb(){const m=new THREE.Mesh(new THREE.BufferGeometry(),limbMat);m.castShadow=true;MZ.add(m);return m}
const arms=[mkLimb(),mkLimb()],legs=[mkLimb(),mkLimb()];
function mkGlove(){const g=new THREE.Group();const p=new THREE.Mesh(new THREE.SphereGeometry(.075,24,16),whiteMat);p.scale.set(1,1,.8);p.castShadow=true;
  const cuff=new THREE.Mesh(new THREE.TorusGeometry(.045,.02,10,20),whiteMat);cuff.position.y=-.07;cuff.rotation.x=Math.PI/2;g.add(p,cuff);MZ.add(g);return g}
const gloves=[mkGlove(),mkGlove()];
function mkShoe(){const g=new THREE.Group();const p=new THREE.Mesh(new THREE.SphereGeometry(.09,24,16),whiteMat);p.scale.set(1.25,.62,1);p.position.set(.0,.05,.03);p.castShadow=true;
  const sole=new THREE.Mesh(new THREE.CylinderGeometry(.1,.1,.03,24),mintMat);sole.scale.set(1.2,1,1);sole.position.set(0,.015,.03);g.add(p,sole);MZ.add(g);return g}
const shoes=[mkShoe(),mkShoe()];
const anchors={sh:[new THREE.Object3D(),new THREE.Object3D()],hip:[new THREE.Object3D(),new THREE.Object3D()]};
anchors.sh[0].position.set(-.35,-.04,0);anchors.sh[1].position.set(.35,-.04,0);anchors.hip[0].position.set(-.13,-.33,0);anchors.hip[1].position.set(.13,-.33,0);
[...anchors.sh,...anchors.hip].forEach(a=>body.add(a));
const V=new THREE.Vector3(),V2=new THREE.Vector3();
function tube(mesh,a,b,sag,r){const mid=a.clone().add(b).multiplyScalar(.5),d=b.clone().sub(a),L=d.length()||1;
  const ctrl=mid.add(new THREE.Vector3(-d.y/L*sag,d.x/L*sag,.02));
  mesh.geometry.dispose();mesh.geometry=new THREE.TubeGeometry(new THREE.QuadraticBezierCurve3(a,ctrl,b),12,r,8,false);return ctrl}

// состояние Минти (локальные координаты группы MZ; земля y=0)
const BODY_Y=.6;
const M={x:-1.12,z:1.2,jy:0,flip:0,yaw:.25,by:0,rot:0,sx:1,sy:1,
  lh:[-.5,.36,.06],rh:[.5,.36,.06],lf:[-.14,0,.02],rf:[.14,0,.02],lx:0,ly:0,blink:1,brow:0,mouth:"smile",run:0,idle:1,talk:false,hang:0,grab:null};
const REST={lh:[-.5,.36,.06],rh:[.5,.36,.06],lf:[-.14,0,.02],rf:[.14,0,.02]};
const HOME={x:-1.12,z:1.2},LEVERSPOT={x:.3,z:.66};
let blinkAt=0,mouthT=0,mt=false;
function renderM(t){
  const br=M.idle?Math.sin(t/430)*.012:0;
  let lf=[...M.lf],rf=[...M.rf],lh=[...M.lh],rh=[...M.rh],by=M.by+br;
  if(M.run){const p=t/85;lf=[-.06+Math.sin(p)*.13,Math.max(0,-Math.cos(p))*.1,.02];rf=[.06-Math.sin(p)*.13,Math.max(0,Math.cos(p))*.1,.02];
    by+=Math.abs(Math.sin(p))*.035;lh=[-.48,.4-Math.sin(p)*.08,.1+Math.sin(p)*.1];rh=[.48,.4+Math.sin(p)*.08,.1-Math.sin(p)*.1]}
  if(M.hang){lf=[-.08,-.12,.02];rf=[.08,-.13,.02]}
  if(M.idle&&!M.run&&!M.hang){lh[1]+=Math.sin(t/430+1)*.015;rh[1]+=Math.sin(t/430+1.3)*.015}
  MZ.position.set(M.x,M.jy,M.z);MZ.rotation.set(0,M.yaw,0);
  body.position.set(0,BODY_Y+by,0);body.rotation.set(M.flip*D2R,0,M.rot*D2R);body.scale.set(M.sx,M.sy,1);
  if(M.grab){const k=M.grab.getWorldPosition(V2);MZ.updateMatrixWorld();MZ.worldToLocal(k);lh=[k.x-.06,k.y,k.z+.04];rh=[k.x+.06,k.y+.02,k.z+.04]}
  MZ.updateMatrixWorld(true);
  const loc=o=>{o.getWorldPosition(V);return MZ.worldToLocal(V).clone()};
  const s0=loc(anchors.sh[0]),s1=loc(anchors.sh[1]),h0=loc(anchors.hip[0]),h1=loc(anchors.hip[1]);
  const H=[new THREE.Vector3(...lh),new THREE.Vector3(...rh)],F=[new THREE.Vector3(lf[0],lf[1]+.05,lf[2]),new THREE.Vector3(rf[0],rf[1]+.05,rf[2])];
  [[s0,H[0],-.06],[s1,H[1],.06]].forEach(([a,b,sg],i)=>{const c=tube(arms[i],a,b,sg,.028);gloves[i].position.copy(b);
    gloves[i].rotation.set(0,0,Math.atan2(c.y-b.y,c.x-b.x)+Math.PI/2)});
  tube(legs[0],h0,F[0],-.03,.03);tube(legs[1],h1,F[1],.03,.03);
  shoes[0].position.set(lf[0],lf[1],lf[2]);shoes[1].position.set(rf[0],rf[1],rf[2]);
  if(t>blinkAt){M.blink=.1;if(t>blinkAt+120){M.blink=1;blinkAt=t+2200+Math.random()*3200}}
  eyes.forEach(e=>{e.g.scale.set(1,M.blink,1);e.pup.position.set(M.lx*.035,M.ly*.04,.072);e.gl.position.set(M.lx*.035-.02,M.ly*.04+.025,.115);
    e.brow.position.y=.16+M.brow*.035;e.brow.rotation.z=Math.PI/2+e.sx*(.15-M.brow*.25)});
  let mo=M.mouth;if(M.talk){if(t-mouthT>95){mouthT=t;mt=!mt}mo=mt?"o":"smile"}
  smile.visible=mo==="smile";openM.visible=mo==="grin";ohM.visible=mo==="o";
}
/* твины */
let tws=[];
const EZ={io:k=>k<.5?2*k*k:1-Math.pow(-2*k+2,2)/2,o:k=>1-Math.pow(1-k,3),lin:k=>k,back:k=>1+2.7*Math.pow(k-1,3)+1.7*Math.pow(k-1,2)};
function tw(props,ms,e){return new Promise(res=>{const from={};for(const k in props)from[k]=Array.isArray(M[k])?[...M[k]]:M[k];
  tws=tws.filter(t=>{for(const k in props)delete t.props[k];return Object.keys(t.props).length||(t.res(),false)});
  tws.push({from,props,ms,t0:performance.now(),e:EZ[e||"io"],res})})}
function twStep(now){tws=tws.filter(t=>{const k=Math.min(1,(now-t.t0)/t.ms),v=t.e(k);
  for(const p in t.props){const a=t.from[p],b=t.props[p];M[p]=Array.isArray(b)?b.map((bb,i)=>a[i]+(bb-a[i])*v):a+(b-a)*v}
  if(k>=1){t.res();return false}return true})}
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const rest=ms=>tw({by:0,rot:0,sx:1,sy:1,brow:0,lh:REST.lh,rh:REST.rh,lf:REST.lf,rf:REST.rf},ms||260);
function arc(to,ms,h){return new Promise(res=>{const x0=M.x,z0=M.z,y0=M.jy,ty=to.y||0,t0=performance.now();boing();
  (function f(t){const k=Math.min(1,(t-t0)/ms),e=EZ.io(k);M.x=x0+(to.x-x0)*e;M.z=z0+(to.z-z0)*e;M.jy=y0+(ty-y0)*e+4*h*k*(1-k);
    if(k<1)requestAnimationFrame(f);else res()})(t0)})}
async function hop(h,ms){boing();await tw({sy:.86,sx:1.1,by:-.04},110);const t0=performance.now();tw({sy:1.08,sx:.94,by:0},160);
  await new Promise(res=>(function f(t){const k=Math.min(1,(t-t0)/(ms||420));M.jy=4*h*k*(1-k);if(k<1)requestAnimationFrame(f);else{M.jy=0;res()}})(t0));
  await tw({sy:.88,sx:1.1,by:-.035},90);await tw({sy:1,sx:1,by:0},170,"back")}
async function runTo(p){M.yaw=p.x>M.x?.7:-.5;M.run=1;const d=Math.hypot(p.x-M.x,p.z-M.z);await tw({x:p.x,z:p.z},Math.max(300,d*700),"lin");
  M.run=0;await Promise.all([tw({yaw:.25},220),tw({sy:.9,sx:1.08},90).then(()=>tw({sy:1,sx:1},200,"back"))])}
let waving=false;
async function wave(n){waving=true;await tw({rh:[.42,1.05,.12],brow:1},220);
  for(let i=0;i<(n||3);i++){await tw({rh:[.58,1.0,.12]},150);await tw({rh:[.36,1.05,.12]},150)}await tw({rh:REST.rh,brow:0},260);waving=false}
const P3=new THREE.Vector3();
function lookScreen(sx,sy){body.getWorldPosition(P3);P3.y+=.3;P3.project(CAM);const hx=(P3.x*.5+.5)*innerWidth,hy=(-P3.y*.5+.5)*innerHeight;
  const dx=sx-hx,dy=sy-hy,L=Math.hypot(dx,dy)||1;M.lx=dx/L;M.ly=-dy/L}
function lookWorld(v){const p=v.clone().project(CAM);lookScreen((p.x*.5+.5)*innerWidth,(-p.y*.5+.5)*innerHeight)}

/* ═══════════════ сцена: камера под экран ═══════════════ */
// камера: цель считается под свободную область экрана (над панелью или над карточкой
// выигрыша), текущая плавно подтягивается к цели каждый кадр — сцена «отъезжает»
const camT={d:12,off:0},camC={d:12,off:0};let camSnap=true;
function fit(){const W=innerWidth,H=innerHeight;R.setSize(W,H,false);CAM.aspect=W/H;
  if(!composer){const pr=R.getPixelRatio();composer=new EffectComposer(R,new THREE.WebGLRenderTarget(W*pr,H*pr,{type:THREE.HalfFloatType,samples:4}));composer.addPass(new RenderPass(S,CAM));
    bloom=new UnrealBloomPass(new THREE.Vector2(W/2,H/2),.32,.15,2.6);composer.addPass(bloom);composer.addPass(new OutputPass())}
  composer.setPixelRatio(R.getPixelRatio());composer.setSize(W,H);
  const sheetOn=$("sheet").classList.contains("on");
  const topPx=64,botPx=(sheetOn?$("card").getBoundingClientRect().top+20:$("panel").getBoundingClientRect().top)-8,
    regH=Math.max(160,botPx-topPx),regC=topPx+regH/2;
  const vt=Math.tan(CAM.fov*D2R/2),ht=vt*CAM.aspect;
  const needW=1.95,needH=2.05,frac=regH/H;           // полуширина/полувысота сцены
  camT.d=Math.max(needW/ht,needH/(vt*frac))+.6;camT.off=H/2-regC;
  if(camSnap){camC.d=camT.d;camC.off=camT.off;camSnap=false}applyCam();
  if(confettiFx)cfSize()}
function applyCam(){const W=innerWidth,H=innerHeight,cy=1.95;
  camC.d+=(camT.d-camC.d)*.09;camC.off+=(camT.off-camC.off)*.09;
  CAM.position.set(.7,cy+.55,camC.d);CAM.lookAt(0,cy,0);CAM.setViewOffset(W,H,0,camC.off,W,H);CAM.updateProjectionMatrix()}
let confettiFx=true;

/* ═══════════════ лампы ═══════════════ */
let bulbMode="idle",bulbT=0,bulbTimer=null;
const BCOL=NY?[0xFF3B3B,0x3DF57A,0xFFD36B,0xFFFFFF]:[0xFFD36B,0x7DFFC8,0xFF7AD9,0x7FC8FF];
function setBulb(i,v){const B=BULBS[i];if(!v){B.m.emissiveIntensity=.12;B.m.color.set(0x5a4a20);B.g.material.opacity=0;return}
  const c=v==="m"?0x7DFFC8:(v==="c"?BCOL[(i+bulbT)%4]:0xFFE3A0);B.m.emissive.set(c);B.m.color.set(0xffffff);B.m.emissiveIntensity=3.2;B.g.material.color.set(c);B.g.material.opacity=.22}
function bulbTick(){bulbT++;let on=0;for(let i=0;i<24;i++){let v=null;
  if(bulbMode==="idle")v=((i+bulbT)%2===0)?"c":"w";else if(bulbMode==="spin")v=((i+bulbT)%2===0)?"w":null;
  else if(bulbMode==="win")v=(bulbT%2===0)?"m":"w";else if(bulbMode==="jack")v=(bulbT%2===0)?"w":((i%2)?"m":null);
  else if(bulbMode==="cd")v=((i+bulbT)%3===0)?"c":(i%3===1?"w":null);else if(bulbMode==="promo")v=((i+bulbT)%2===0)?"w":null;
  if(v)on++;setBulb(i,v)}
  TREE_LIGHTS.forEach((m,i)=>{m.emissive.set(BCOL[(i+bulbT)%4]);m.emissiveIntensity=(i+bulbT)%3?2.8:.3});warm.intensity=on*.02;
  ARCH.forEach((m,i)=>{const lit=bulbMode==="spin"||bulbMode==="jack"?((i+bulbT)%2===0):((i+(bulbT>>1))%3!==0);
    m.emissive.set(NY?[0xFF3B3B,0x3DF57A,0xFFD36B][i%3]:(bulbMode==="jack"&&i%2?0x7DFFC8:0xFFC94A));m.emissiveIntensity=lit?2.8:.12})}
function bulbs(m){bulbMode=m;clearInterval(bulbTimer);bulbTimer=setInterval(bulbTick,{idle:220,spin:70,win:140,jack:90,cd:500,promo:100}[m]||200);bulbTick()}

/* ═══════════════ звук ═══════════════ */
let AC=null,sndOn=(localStorage.getItem("mint_wheel_snd")??"1")==="1";
const SVG_ON='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/></svg>';
const SVG_OFF='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M4 9v6h4l5 4V5L8 9H4z"/><path d="M17 9l5 6M22 9l-5 6"/></svg>';
function sndIcon(){$("snd").innerHTML=sndOn?SVG_ON:SVG_OFF;$("snd").style.color=sndOn?"#3DF5A6":"#8FA79C"}
$("snd").onclick=()=>{sndOn=!sndOn;localStorage.setItem("mint_wheel_snd",sndOn?"1":"0");sndIcon();audio();haptic("sel")};
function audio(){if(!AC){try{AC=new (window.AudioContext||window.webkitAudioContext)()}catch(e){}}if(AC&&AC.state==="suspended")AC.resume()}
function tone(f,t0,dur,vol,type,f2){if(!AC||!sndOn)return;const o=AC.createOscillator(),g=AC.createGain(),T0=AC.currentTime+t0;o.type=type||"sine";
  o.frequency.setValueAtTime(f,T0);if(f2)o.frequency.exponentialRampToValueAtTime(f2,T0+dur);
  g.gain.setValueAtTime(.0001,T0);g.gain.exponentialRampToValueAtTime(vol,T0+.008);g.gain.exponentialRampToValueAtTime(.0001,T0+dur);
  o.connect(g).connect(AC.destination);o.start(T0);o.stop(T0+dur+.02)}
const click=()=>{tone(1900+Math.random()*400,0,.03,.05,"square");tone(700,0,.03,.05,"triangle")};
const boing=()=>tone(180,0,.22,.07,"sine",520);
const clink=()=>{tone(2637,0,.12,.05,"triangle");tone(3520,.04,.14,.03,"sine")};
const clunk=()=>{tone(90,0,.18,.12,"square",50);tone(400,0,.05,.05,"triangle")};
const chime=jp=>(jp?[523,659,784,1047,1319,1568]:[659,880,1175]).forEach((f,i)=>{tone(f,i*.09,.5,.09,"triangle");tone(f*2,i*.09,.25,.03,"sine")});

/* ═══════════════ конфетти (2D поверх) ═══════════════ */
const cf=$("confetti"),cc=cf.getContext("2d");let C=[];
function cfSize(){cf.width=innerWidth*devicePixelRatio;cf.height=innerHeight*devicePixelRatio}
function burst(n,jp){const p=new THREE.Vector3(0,WY,0).project(CAM),dp=devicePixelRatio,cx=(p.x*.5+.5)*innerWidth*dp,cy=(-p.y*.5+.5)*innerHeight*dp,
  cols=jp?["#FFC83D","#FFE7A3","#3DF5A6","#FFFFFF","#E09A12"]:["#3DF5A6","#B8FFE0","#4F7DF5","#FFC83D","#F4FFF9"];
  for(let i=0;i<n;i++){const a=-Math.PI/2+(Math.random()-.5)*Math.PI*1.3,s=(5+Math.random()*13)*dp;
    C.push({x:cx,y:cy,vx:Math.cos(a)*s,vy:Math.sin(a)*s,g:.32*dp,r:Math.random()*6,vr:(Math.random()-.5)*.4,w:(5+Math.random()*7)*dp,h:(3+Math.random()*5)*dp,c:cols[i%cols.length],l:0,mx:150+Math.random()*90})}}
function cfDraw(){cc.clearRect(0,0,cf.width,cf.height);if(!C.length)return;C=C.filter(p=>p.l<p.mx);
  for(const p of C){p.l++;p.vx*=.985;p.vy=p.vy*.985+p.g;p.x+=p.vx;p.y+=p.vy;p.r+=p.vr;cc.save();cc.globalAlpha=Math.min(1,(p.mx-p.l)/40);
    cc.translate(p.x,p.y);cc.rotate(p.r);cc.fillStyle=p.c;cc.fillRect(-p.w/2,-p.h/2,p.w,p.h);cc.restore()}}

/* ═══════════════ 3D-монеты, летящие в баланс ═══════════════ */
const coinGeo=new THREE.CylinderGeometry(.11,.11,.025,40);
const coinMats=[new THREE.MeshStandardMaterial({map:rimTex,metalness:.4,roughness:.3}),new THREE.MeshStandardMaterial({map:faceTex,metalness:.15,roughness:.25}),new THREE.MeshStandardMaterial({map:faceTex,metalness:.15,roughness:.25})];
let flying=[];
function chipWorld(){const r=$("chipCoin").getBoundingClientRect(),nx=(r.left+r.width/2)/innerWidth*2-1,ny=-((r.top+r.height/2)/innerHeight*2-1);
  const v=new THREE.Vector3(nx,ny,.5).unproject(CAM).sub(CAM.position).normalize();return CAM.position.clone().add(v.multiplyScalar(2.2))}
function throwCoin(from){const m=new THREE.Mesh(coinGeo,coinMats);m.position.copy(from);S.add(m);const to=chipWorld();
  const ctrl=from.clone().lerp(to,.5);ctrl.y+=1.2;flying.push({m,from:from.clone(),ctrl,to,t0:performance.now(),ms:700})}
function flyStep(now){flying=flying.filter(f=>{const q=Math.min(1,(now-f.t0)/f.ms),a=1-q;
  f.m.position.set(a*a*f.from.x+2*a*q*f.ctrl.x+q*q*f.to.x,a*a*f.from.y+2*a*q*f.ctrl.y+q*q*f.to.y,a*a*f.from.z+2*a*q*f.ctrl.z+q*q*f.to.z);
  f.m.rotation.set(Math.PI/2,0,q*14);const s=1-q*.4;f.m.scale.set(s,s,s);
  if(q>=1){S.remove(f.m);$("chip").classList.remove("pop");void $("chip").offsetWidth;$("chip").classList.add("pop");haptic("sel");return false}return true})}

/* ═══════════════ реплики ═══════════════ */
const bub=$("bub");let typing=null,bubOn=false;
const NSEP={ja:"、",ar:"، ",fa:"، ",ur:"، "}[document.documentElement.lang]||", ";
const fill=(s,v)=>s.replace("%NAME%",v.name?NSEP+v.name:"").replace("%N%",v.n??"").replace("%TIME%",v.time||"");
function say(text){clearInterval(typing);bub.textContent="";bub.classList.add("on");bubOn=true;M.talk=true;let i=0;
  return new Promise(res=>{typing=setInterval(()=>{i++;bub.textContent=text.slice(0,i);if(i>=text.length){clearInterval(typing);M.talk=false;res()}},22)})}
function hush(){clearInterval(typing);M.talk=false;bub.classList.remove("on");bubOn=false}
function placeBubble(){if(!bubOn)return;body.getWorldPosition(P3);P3.x+=.5;P3.y+=.42;P3.project(CAM);
  const x=(P3.x*.5+.5)*innerWidth,y=(-P3.y*.5+.5)*innerHeight,bw=bub.offsetWidth,bh=bub.offsetHeight;
  bub.style.maxWidth=Math.min(240,innerWidth-x-12)+"px";bub.style.transform=`translate(${Math.min(x,innerWidth-bw-8).toFixed(1)}px,${(y-6).toFixed(1)}px)`}

/* ═══════════════ колесо: вращение ═══════════════ */
function applyRot(){spinG.rotation.z=-rot*D2R}
let flap=0,flapV=0;
let lastTickSnd=0,lastTickHap=0;
function tick(now,speed){flap=Math.min(.55,.18+speed/2600);if(now-lastTickSnd>28){click();lastTickSnd=now}if(now-lastTickHap>45){haptic("sel");lastTickHap=now}}
function easeOut(k){return 1-Math.pow(1-k,5)}
function spinTo(target,ms){return new Promise(res=>{const from=rot,t0=performance.now();let pb=Math.floor(from/STEP),pa=from,pt=t0;
  (function f(t){const k=Math.min(1,(t-t0)/ms);rot=from+(target-from)*easeOut(k);applyRot();const sp=Math.abs(rot-pa)/Math.max(1,t-pt)*1000;pa=rot;pt=t;
    const b=Math.floor(rot/STEP);if(b!==pb){pb=b;tick(t,sp)}if(k<1)requestAnimationFrame(f);else res()})(t0)})}
function windBack(ms){return new Promise(res=>{const from=rot,t0=performance.now();(function f(t){const k=Math.min(1,(t-t0)/ms);rot=from-18*EZ.io(k);applyRot();
  if(k<1)requestAnimationFrame(f);else res()})(t0)})}
function leverTo(a,ms,e){return new Promise(res=>{const a0=lever.rotation.z,t0=performance.now();(function f(t){const k=Math.min(1,(t-t0)/ms);
  lever.rotation.z=a0+(a-a0)*(EZ[e||"io"])(k);if(k<1)requestAnimationFrame(f);else res()})(t0)})}

/* ═══════════════ сценарии ═══════════════ */
function hms(s){return[Math.floor(s/3600),Math.floor(s%3600/60),s%60].map(v=>String(v).padStart(2,"0")).join(":")}
const remSec=()=>Math.max(0,Math.round(left-(performance.now()-leftAt)/1000));
async function enter(){M.x=-3.2;M.z=HOME.z;await runTo(HOME);lookScreen(innerWidth*.7,innerHeight*.3)}
async function pullLever(){ // подбежать к рычагу, запрыгнуть, повиснуть на ручке и дёрнуть вниз
  hush();M.brow=1;M.mouth="grin";await runTo(LEVERSPOT);M.yaw=.55;
  await tw({sy:.84,sx:1.12,by:-.05},120);
  const kn=lever.userData.knob;kn.getWorldPosition(V);
  M.idle=0;M.hang=1;M.grab=kn;await arc({x:LEVERSPOT.x,z:LEVERSPOT.z,y:Math.max(0,V.y-1.25)},380,.25);haptic("imp","light");
  await sleep(120);clunk();haptic("imp","heavy");
  // рычаг вниз — Минти едет вместе с ручкой
  const y0=M.jy;const pull=leverTo(1.0,420,"io");const t0=performance.now();
  await new Promise(res=>(function f(t){const k=Math.min(1,(t-t0)/420);kn.getWorldPosition(V);M.jy=Math.max(0,V.y-1.25);
    if(k<1)requestAnimationFrame(f);else res()})(t0));await pull}
async function release(){M.grab=null;M.hang=0;leverTo(-.1,650,"back");await arc({x:HOME.x,z:HOME.z,y:0},520,.35);M.idle=1;M.yaw=.25;await rest(200);M.mouth="smile"}
async function celebrate(r){const jp=r.win===JACK;M.mouth="grin";M.brow=1;await tw({lh:[-.42,1.1,.12],rh:[.42,1.1,.12]},180,"o");
  if(jp){await Promise.all([hop(.6,620),tw({flip:-360},620,"io")]);M.flip=0;await hop(.4,430)}else{await hop(.35,420);await hop(.25,360)}
  const key=jp?"m_jack":(r.win>=5?"m_win_m":"m_win_s");say(fill(T[key],{n:r.win}));
  setTimeout(()=>count($("bal"),r.prev,r.balance,1400,fmtBal),350);balance=r.balance;
  const k=Math.min(r.win,6);for(let i=0;i<k;i++){await tw({rh:[.5,.3,.2]},100);await tw({rh:[.55,1.15,.15]},110,"o");clink();
    gloves[1].getWorldPosition(V);throwCoin(V)}await rest(240)}
let chatter=null,chatN=0;
function startChatter(){clearInterval(chatter);chatter=setInterval(async()=>{if(busy||mode!=="cd"||$("sheet").classList.contains("on"))return;chatN++;
  if(chatN%2){M.brow=1;await say(T.m_dep);lookScreen(innerWidth/2,$("depBtn").getBoundingClientRect().top);tw({rh:[.62,.2,.2]},300)}
  else{await say(fill(T.m_wait,{time:hms(remSec())}));tw({rh:REST.rh,brow:0},300)}},11000)}

/* ═══════════════ api / состояния ═══════════════ */
async function api(path,extra){const ctl=new AbortController(),to=setTimeout(()=>ctl.abort(),12000);
  try{const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},signal:ctl.signal,body:JSON.stringify(Object.assign({tgdata:tg?tg.initData:""},extra||{}))});
    const j=await r.json().catch(()=>({ok:false,error:"net"}));if(r.status===403)j.error="auth";return j}catch(e){return{ok:false,error:"net"}}finally{clearTimeout(to)}}
function toast(m){const t=$("toast");t.textContent=m;t.classList.add("on");clearTimeout(toast._t);toast._t=setTimeout(()=>t.classList.remove("on"),3200)}
const fmtBal=n=>Number(n).toLocaleString("en-US");
function count(node,from,to,ms,fmt){const t0=performance.now();(function f(t){const k=Math.min(1,(t-t0)/ms),e=1-Math.pow(1-k,3);node.textContent=fmt(Math.round(from+(to-from)*e));if(k<1)requestAnimationFrame(f)})(t0)}
for(let i=0;i<10;i++)$("bat").appendChild(document.createElement("i"));
function setReady(){ready=true;mode="ready";left=0;$("spinBtn").style.display="";$("spinBtn").disabled=false;$("spinBtn").textContent=T.spin;$("cd").style.display="none";bulbs("idle");fit()}
function setCooldown(sec){ready=false;mode="cd";left=Math.max(0,sec|0);leftAt=performance.now();$("spinBtn").style.display="none";$("cd").style.display="block";bulbs("cd");cdRender();fit()}
function cdRender(){const rem=remSec();if(rem<=0&&!ready&&!busy){setReady();haptic("ok","success");say(fill(T[HI+"_known"]||T[HI],{name:NAME}));return}
  $("tm").textContent=hms(rem);const pct=Math.round((COOLDOWN-rem)/COOLDOWN*100),on=Math.floor(pct/10);
  [...$("bat").children].forEach((b,i)=>{b.className=i<on?"on":(i===on?"nx":"")});$("pct").textContent=T.charging.replace("%PCT%",pct)}
setInterval(()=>{if(!ready&&mode==="cd")cdRender()},1000);

async function spin(){if(busy||!ready)return;busy=true;audio();haptic("imp","medium");const btn=$("spinBtn");btn.disabled=true;btn.textContent=T.spinning;
  bulbs("spin");hlMat.opacity=0;hold=false;
  const req=api("/api/wheel/spin");await pullLever();const wb=windBack(380);const r=await req;await wb;
  if(!r.ok){await release();busy=false;bulbs("idle");btn.disabled=false;btn.textContent=T.spin;
    if(r.error==="cooldown"){setCooldown(r.left||0);say(T.cooldown)}else say(r.error==="auth"?T.err_auth:T.err_net);return}
  const vi=SECT.findIndex(s=>s.v===r.win),jit=(Math.random()*2-1)*STEP*.32;let target=-(vi*STEP+STEP/2+jit);while(target<rot+360*7)target+=360;
  const sp=spinTo(target,7600);release().then(()=>{M.brow=1;tw({lh:[-.16,.5,.2],rh:[.16,.5,.2]},250);say(T.m_go)});await sp;hold=true;
  await win(r,vi)}
async function win(r,vi){const jp=r.win===JACK;hlG.rotation.z=-(vi*STEP+STEP/2)*D2R;hlMat.opacity=.35;
  bulbs(jp?"jack":"win");haptic("ok","success");chime(jp);burst(jp?260:140,jp);if(jp)[0,180,360].forEach(d=>setTimeout(()=>haptic("imp","heavy"),d));
  await celebrate(r);await sleep(800);
  const card=$("card");card.classList.toggle("jp",jp);$("ovLbl").textContent=jp?T.jackpot:T.won;$("ovBal").textContent=fmtBal(r.balance);$("ovNum").textContent="+"+r.win;
  $("dim").classList.add("on");$("sheet").classList.add("on");setTimeout(fit,560);
  M.mouth="smile";M.brow=0;say(T.m_after);tw({rh:[.6,.15,.25]},300);lookScreen(innerWidth/2,innerHeight);
  setCooldown(r.left||COOLDOWN);busy=false}

/* ═══════════════ кнопки ═══════════════ */
$("spinBtn").onclick=spin;
let leaving=false;
async function goHome(){if(leaving)return;leaving=true;haptic("imp","light");$("okBtn").disabled=true;$("homeBtn").disabled=true;await api("/api/wheel/home");try{tg&&tg.close()}catch(e){}}
$("okBtn").onclick=goHome;$("homeBtn").onclick=goHome;$("backBtn").onclick=goHome;
try{if(tg&&tg.BackButton){tg.BackButton.onClick(goHome);tg.BackButton.show()}}catch(e){}
$("goBtn").onclick=async()=>{if(leaving)return;leaving=true;haptic("imp","light");$("goBtn").disabled=true;await api("/api/wheel/launch");try{tg&&tg.close()}catch(e){}};
function openDep(){haptic("imp","light");try{if(tg&&tg.openTelegramLink){tg.openTelegramLink(BOT+"?start=deposit");setTimeout(()=>{try{tg.close()}catch(e){}},350);return}}catch(e){}location.href=BOT+"?start=deposit"}
$("depBtn").onclick=openDep;$("ovDep").onclick=openDep;
// тап по Минти или по рычагу
const ray=new THREE.Raycaster(),ndc=new THREE.Vector2();
canvas.addEventListener("pointerdown",async e=>{ndc.set(e.clientX/innerWidth*2-1,-(e.clientY/innerHeight)*2+1);ray.setFromCamera(ndc,CAM);
  if(ready&&!busy&&ray.intersectObjects(lever.children,true).length){spin();return}
  if(!busy&&ray.intersectObject(MZ,true).length){audio();haptic("imp","light");M.mouth="grin";await hop(.3,380);M.mouth="smile";
    say(ready?fill(T[HI+"_known"]||T[HI],{name:NAME}):(chatN++%2?T.m_dep:fill(T.m_wait,{time:hms(remSec())})))}});

$("cdLbl").textContent=T.next;$("depBtn").textContent=T.dep_btn;$("ovBalL").textContent=T.balance;
$("goBtn").innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M5 15c-1.5 1.3-2 5-2 5s3.7-.5 5-2c.7-.8.7-2.1-.1-2.9a2.2 2.2 0 0 0-2.9-.1z"/><path d="M12 15l-3-3a22 22 0 0 1 2-3.9A12.9 12.9 0 0 1 22 2c0 2.7-.8 7.5-6 11a22.4 22.4 0 0 1-4 2z"/><path d="M9 12H4s.6-3 2-4c1.6-1.1 5 0 5 0M12 15v5s3-.6 4-2c1.1-1.6 0-5 0-5"/></svg><span></span>';
$("goBtn").querySelector("span").textContent=T.launch;$("okBtn").textContent=T.home;$("homeBtn").textContent=T.home;$("backT").textContent=T.back;$("ovDep").textContent=T.dep_btn;sndIcon();

/* ═══════════════ цикл ═══════════════ */
let last=performance.now();const pT0=performance.now();let pB=0;
function loop(t){const dt=Math.min(64,t-last);last=t;twStep(t);flyStep(t);
  if(PROMO){rot=(performance.now()-pT0)*.18;applyRot();const b=Math.floor(rot/STEP);if(b!==pB){pB=b;tick(t,600)}}
  else if(!busy&&!hold){rot+=dt*(ready?.012:.004);applyRot()}
  flapV+=(-flap*.32)-flapV*.28;flap+=flapV;ptrG.rotation.z=flap;   // пружинящий флажок
  if(hold)hlMat.opacity=.22+.16*Math.sin(t/160);
  if(busy&&!M.grab&&M.hang===0)lookWorld(new THREE.Vector3(0,WY+1.4,0));
  applyCam();renderM(t);placeBubble();cfDraw();
  BEAMS.forEach(b=>{b.m.rotation.z=b.tilt+Math.sin(t/1900+b.ph)*.16});
  {const a=SPK.geometry.attributes.position;for(let i=0;i<a.count;i++){if(NY){let y=a.getY(i)-.0011*dt*(.5+(i%5)*.18);if(y<0)y=6;a.setY(i,y);a.setX(i,a.getX(i)+Math.sin(t/900+i)*.0009*dt)}else{let y=a.getY(i)-.0006*dt*(.4+(i%5)*.15);if(y<0)y=6;a.setY(i,y);a.setX(i,a.getX(i)+Math.sin(t/1300+i)*.0004*dt)}}a.needsUpdate=true;
   SPK.material.size=NY?.075:.055+.02*Math.sin(t/260)}
  composer?composer.render():R.render(S,CAM);requestAnimationFrame(loop)}
addEventListener("resize",fit);

(async()=>{
  await document.fonts.load("900 100px Rubik").catch(()=>{});await document.fonts.load("800 70px Rubik").catch(()=>{});
  const img=await new Promise(res=>{const i=new Image();i.onload=()=>res(i);i.onerror=()=>res(null);i.src="/wheel-assets/mint_face.png"});
  const ft=faceCanvas(img);faceMat.map=ft;faceMat.emissiveMap=ft;faceMat.needsUpdate=true;
  buildDone();
})();
function buildDone(){window.__3dok=true;fit();cfSize();bulbs(PROMO?"promo":"idle");requestAnimationFrame(loop);setTimeout(()=>$("boot").classList.add("off"),150);
  if(PROMO){document.body.classList.add("promo");M.x=-1.2;fit();return}
  (async()=>{const st=(tg&&tg.initData)?api("/api/wheel/state"):Promise.resolve({ok:false,error:"auth"});
    await sleep(350);await enter();const s=await st;
    if(!s.ok){say(s.error==="auth"?T.err_auth:T.err_net);return}
    $("bal").textContent=fmtBal(s.balance);balance=s.balance;
    if(s.ready){setReady();wave(3);await say(fill(T[s.met&&T[HI+"_known"]?HI+"_known":HI],{name:NAME}))}else{setCooldown(s.left);wave(3);await say(fill(T.m_hi_cd,{name:NAME,time:hms(s.left)}))}
    startChatter()})()}
</script>
</body>
</html>
"""
