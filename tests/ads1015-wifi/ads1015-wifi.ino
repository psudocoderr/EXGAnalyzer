/*
 * EXG-Final: single-channel EEG on NodeMCU-32S + ADS1015 (12-bit) + BioAmp EXG Pill
 *
 * Wiring (same as nodemcu32s_eeg_wifi_dashboard):
 *   ADS1015 VDD -> 3V3 | GND -> GND (shared with Pill GND) | ADDR -> GND (0x48)
 *   ADS1015 SDA -> GPIO25 | SCL -> GPIO26
 *   Pill VCC -> 5V (VIN), Pill OUT -> 1k/2.2k divider -> AIN0   (0..5 V -> 0..3.44 V)
 *   3V3 -> 10k/10k divider -> AIN1 (1.65 V reference)
 *   Recommended: 10 uF + 100 nF from AIN1 to GND (keeps Wi-Fi/supply ripple off the reference)
 *
 * Signal path:
 *   ADS1015 continuous AIN0-AIN1, PGA +-2.048 V (12 bit: 1 mV steps), 1600 SPS
 *   -> read every 500 us by a core-1 task woken by esp_timer (timing locked to the ESP32 crystal,
 *      web/Wi-Fi can't stall it)
 *   -> CIC-2 decimation 2 kHz -> 250 Hz (triangular 15 taps, nulls at 250/500 Hz)
 *   -> UNFILTERED uV at the ADC out on serial + WebSocket. Filtering happens in the viewers.
 *
 * Outputs:
 *   Serial 460800: "=idx,uV,clip" per sample, "# ..." status every 10 s
 *   http://<ip>/ or http://eeg-node.local/ : phone dashboard, WebSocket on port 81
 */
#include <WiFi.h>
#include <WebServer.h>
#include <WebSocketsServer.h>
#include <ESPmDNS.h>
#include <Wire.h>
#include "esp_timer.h"

// ---------- Network ----------
const char *STA_SSID = "YOUR_WIFI_SSID";   // set locally, never commit real credentials
const char *STA_PASS = "YOUR_WIFI_PASSWORD";
const uint32_t STA_TIMEOUT_MS = 15000;          // then fall back to our own AP
const char *AP_SSID = "EXG-Monitor";
const char *AP_PASS = "exgmonitor";
// Wi-Fi TX bursts couple into the analog front end: lowest power that still reaches the phone.
const wifi_power_t TX_POWER = WIFI_POWER_8_5dBm;

// ---------- ADS1015 ----------
const uint8_t SDA_PIN = 25, SCL_PIN = 26, ADS_ADDR = 0x48;
// OS=0 | MUX=000 (AIN0-AIN1) | PGA=010 (+-2.048 V) | MODE=0 continuous | DR=100 (1600 SPS) | comparator off
// ADS1015 DR codes differ from the ADS1115: 111 here is 3300 SPS (what the nodemcu sketch's 0x04E3 ran at).
// 3300 SPS read at 2 kHz would skip conversions and fold ~2 kHz noise into 0-45 Hz. At 1600 SPS
// (+-10 % oscillator: <= 1760) every 500 us read sees each conversion at least once, and the
// converter's own 625 us averaging nulls 1600 Hz.
const uint16_t ADS_CFG = 0x0483;
// 12-bit result left-justified in the 16-bit register (low 4 bits 0): as int16, 2.048 V / 32768 per unit,
// real step = 16 units = 1 mV. Full scale reads 0x7FF0 / 0x8000.
const float UV_PER_COUNT = 62.5f;
const int16_t FS_POS = 0x7FF0, FS_NEG = -32768;

// ---------- Sampling ----------
const uint32_t READ_US = 500;                   // 2 kHz reads (ADS makes 1600 conversions/s; reads hold the last)
const uint8_t DECIM = 8;                        // 2000 / 8 = 250 Hz out
const uint32_t FS_HZ = 1000000 / READ_US / DECIM;
// CIC-2 = boxcar8 * boxcar8: weights 1..8..1 (sum 64). -27 dB at 205 Hz vs -13 dB for a plain boxcar,
// so less EMG / amplifier noise aliases into beta-gamma. Mains harmonics all fold onto 0/50 Hz.
const uint8_t NTAP = 2 * DECIM - 1;

// ---------- Clipping ----------
// Pill on 5 V through the 2.2/3.2 divider swings 0..3.44 V at AIN0 -> -1650..+1787 mV differential.
// Calibration knob: a Pill output doesn't quite reach its rails; flag anything within CLIP_MARGIN_MV.
const float PILL_VCC_MV = 5000, DIVIDER = 2.2f / 3.2f, REF_MV = 1650, CLIP_MARGIN_MV = 100;
const float CLIP_HI_MV = PILL_VCC_MV * DIVIDER - REF_MV - CLIP_MARGIN_MV;   // ~ +1687 mV
const float CLIP_LO_MV = -REF_MV + CLIP_MARGIN_MV;                          // ~ -1550 mV

const uint32_t BAUD = 460800;
const uint8_t WS_BATCH = 10;                    // samples per WebSocket frame (25 frames/s)

struct Sample { uint32_t idx; int32_t uv; uint8_t clip; };
QueueHandle_t q;
TaskHandle_t samplerTask;
volatile uint32_t late = 0, i2cErr = 0, dropped = 0, clipped = 0;

WebServer server(80);
WebSocketsServer ws(81);

// ---------- Embedded phone dashboard ----------
const char INDEX_HTML[] PROGMEM = R"rawliteral(
<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>EXG-Final</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:system-ui,sans-serif;background:#090d16;color:#e2e8f0;padding:12px}
.wrap{max-width:1120px;margin:0 auto;display:flex;flex-direction:column;gap:12px}
.card{background:#111827;border:1px solid #1e293b;border-radius:14px;padding:12px}
.top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px}
.badge{font-size:12px;padding:3px 10px;border-radius:99px;background:#064e3b;color:#6ee7b7;margin-left:6px}
.err{background:#4c0519;color:#fda4af}
button{background:#1e293b;color:#e2e8f0;border:1px solid #334155;border-radius:8px;padding:7px 12px;font-size:12px}
button.on{background:#0891b2;border-color:#06b6d4;color:#fff}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:800px){.grid{grid-template-columns:1fr}}
canvas{width:100%;height:220px;display:block;background:#0b1120;border-radius:10px;margin-top:8px}
.meta{display:flex;justify-content:space-between;font-size:12px;color:#94a3b8}
.bands{display:grid;grid-template-columns:repeat(5,1fr);gap:8px;margin-top:8px}
@media(max-width:700px){.bands{grid-template-columns:repeat(2,1fr)}}
.bc{background:#0b1120;border:1px solid #1e293b;border-radius:10px;padding:8px;font-size:12px}
.bg{height:6px;background:#1e293b;border-radius:99px;overflow:hidden;margin-top:6px}
.fg{height:100%;width:0%}
</style></head><body><div class="wrap">
<div class="card top">
 <div><strong>EXG-Final</strong><span id="st" class="badge err">connecting</span><span id="clipb" class="badge">clip 0%</span></div>
 <div><button id="bf" class="on" onclick="filt=!filt;this.className=filt?'on':''">Filtered</button>
 <button id="bp" onclick="paused=!paused;this.textContent=paused?'Resume':'Pause'">Pause</button>
 <button onclick="exportCsv()">Export CSV</button></div>
</div>
<div class="card"><div class="meta"><span id="tl">Signal (last 8 s)</span><span id="rate">0 Hz</span></div><canvas id="cT"></canvas></div>
<div class="grid">
 <div class="card"><div class="meta"><span>Welch PSD 0-60 Hz (8 s, log)</span><span id="pk">peak -</span></div><canvas id="cP"></canvas></div>
 <div class="card"><div class="meta"><span>Spectrogram (60 s)</span><span>0-60 Hz</span></div><canvas id="cS"></canvas></div>
</div>
<div class="card"><div class="meta"><span>Band power (electrode uV&sup2;, % of 0.5-45 Hz total)</span><span id="ratio"></span></div><div class="bands" id="bands"></div></div>
</div>
<script>
let FS=250;
// Calibration knob: electrode uV = ADC uV / GAIN. BioAmp EXG Pill gain (~1211) x 2.2k/3.2k divider.
const GAIN=1211*0.6875, KEEP_S=60, HI_HZ=60, LP_HZ=70;   // HI_HZ = display range; LP 70 keeps 30-45 Hz gamma flat
const BANDS=[['Delta',0.5,4,'#a78bfa'],['Theta',4,8,'#38bdf8'],['Alpha',8,13,'#34d399'],['Beta',13,30,'#fbbf24'],['Gamma',30,45,'#fb7185']];
document.getElementById('bands').innerHTML=BANDS.map(b=>`<div class="bc"><div class="meta"><span>${b[0]} ${b[1]}-${b[2]}</span><b id="p${b[0]}">-</b></div><div class="bg"><div id="r${b[0]}" class="fg" style="background:${b[3]}"></div></div></div>`).join('');
let raw=[],fl=[],cl=[],idxs=[],filt=true,paused=false,lastIdx=-1,gaps=0,rx=0,rateT=performance.now(),spec=[],secs;

function bq(kind,f0,Q){const w=2*Math.PI*f0/FS,c=Math.cos(w),a=Math.sin(w)/(2*Q),a0=1+a;
 const b=kind=='lp'?[(1-c)/2,1-c,(1-c)/2]:kind=='hp'?[(1+c)/2,-(1+c),(1+c)/2]:[1,-2*c,1];
 return{b0:b[0]/a0,b1:b[1]/a0,b2:b[2]/a0,a1:-2*c/a0,a2:(1-a)/a0,z1:0,z2:0};}
function mkFilters(){secs=[bq('n',50,10),bq('n',100,10),bq('hp',0.5,0.5412),bq('hp',0.5,1.3066),bq('lp',LP_HZ,0.5412),bq('lp',LP_HZ,1.3066)];}
function step(x){for(const s of secs){const w=x-s.a1*s.z1-s.a2*s.z2;x=s.b0*w+s.b1*s.z1+s.b2*s.z2;s.z2=s.z1;s.z1=w;}return x;}
mkFilters();

function fft(re,im){const N=re.length;
 for(let i=1,j=0;i<N;i++){let b=N>>1;for(;j&b;b>>=1)j^=b;j^=b;if(i<j){[re[i],re[j]]=[re[j],re[i]];[im[i],im[j]]=[im[j],im[i]];}}
 for(let len=2;len<=N;len<<=1){const an=-2*Math.PI/len,wr0=Math.cos(an),wi0=Math.sin(an);
  for(let i=0;i<N;i+=len){let wr=1,wi=0;for(let j=0;j<len/2;j++){const k=i+j+len/2,vr=re[k]*wr-im[k]*wi,vi=re[k]*wi+im[k]*wr;
   re[k]=re[i+j]-vr;im[k]=im[i+j]-vi;re[i+j]+=vr;im[i+j]+=vi;const t=wr*wr0-wi*wi0;wi=wr*wi0+wi*wr0;wr=t;}}}}
// One-sided PSD (uV^2/Hz), Welch: Hann, nper, 50 % overlap, segment mean removed
function welch(x,nper){const win=new Float64Array(nper);let u=0;
 for(let i=0;i<nper;i++){win[i]=0.5-0.5*Math.cos(2*Math.PI*i/nper);u+=win[i]*win[i];}
 const psd=new Float64Array(nper/2+1);let segs=0;
 for(let s=0;s+nper<=x.length;s+=nper/2){let m=0;for(let i=0;i<nper;i++)m+=x[s+i];m/=nper;
  const re=new Float64Array(nper),im=new Float64Array(nper);for(let i=0;i<nper;i++)re[i]=(x[s+i]-m)*win[i];
  fft(re,im);for(let k=0;k<=nper/2;k++)psd[k]+=(re[k]*re[k]+im[k]*im[k])*(k&&k<nper/2?2:1)/(FS*u);segs++;}
 for(let k=0;k<psd.length;k++)psd[k]/=Math.max(segs,1);return psd;}

function onData(txt){
 if(txt[0]=='F'){FS=+txt.slice(2);mkFilters();return;}
 if(txt[0]!='D'||paused)return;
 for(const r of txt.slice(2).split(';')){const p=r.split(',');if(p.length<3)continue;
  const i=+p[0],v=+p[1],c=+p[2];if(lastIdx>=0&&i!=lastIdx+1)gaps++;lastIdx=i;
  idxs.push(i);raw.push(v);fl.push(step(v)/GAIN);cl.push(c);rx++;}
 const ex=raw.length-KEEP_S*FS;if(ex>FS){raw.splice(0,ex);fl.splice(0,ex);cl.splice(0,ex);idxs.splice(0,ex);}}

function connect(){const s=new WebSocket('ws://'+location.hostname+':81/'),st=document.getElementById('st');
 s.onopen=()=>{st.textContent='live';st.className='badge';};
 s.onmessage=e=>onData(e.data);
 s.onclose=()=>{st.textContent='reconnecting';st.className='badge err';setTimeout(connect,1000);};}
connect();

function ctx2(id){const c=document.getElementById(id),x=c.getContext('2d');c.width=c.clientWidth*devicePixelRatio;c.height=c.clientHeight*devicePixelRatio;return[x,c.width,c.height];}
function label(x,t,px,py){x.fillStyle='#94a3b8';x.font=11*devicePixelRatio+'px monospace';x.fillText(t,px,py);}

function drawTrace(){const[x,w,h]=ctx2('cT'),n=Math.min(raw.length,8*FS);if(n<2)return;
 const ys=(filt?fl:raw).slice(-n),cs=cl.slice(-n);let mn,mx;
 if(filt){const a=ys.map(Math.abs).sort((p,q)=>p-q);mx=Math.max(20,a[Math.floor(a.length*0.99)]*1.3);mn=-mx;}
 else{mn=-2048000;mx=2048000;}
 const Y=v=>h-((Math.min(mx,Math.max(mn,v))-mn)/(mx-mn))*(h-16)-8,X=i=>(i+8*FS-n)/(8*FS-1)*w;
 if(!filt){x.strokeStyle='#7f1d1d';for(const v of[CLIP_HI,CLIP_LO]){x.beginPath();x.moveTo(0,Y(v));x.lineTo(w,Y(v));x.stroke();}}
 x.lineWidth=1.5*devicePixelRatio;
 for(let i=1;i<n;i++){x.strokeStyle=cs[i]?'#ef4444':'#22d3ee';x.beginPath();x.moveTo(X(i-1),Y(ys[i-1]));x.lineTo(X(i),Y(ys[i]));x.stroke();}
 label(x,filt?`electrode uV  +-${mx.toFixed(0)}  (notch 50/100, 0.5-70 Hz)`:'ADC uV, full scale +-2.048 V, red = clipped',8,14*devicePixelRatio);}
const CLIP_HI=1687000,CLIP_LO=-1550000;

function analyse(){const n=8*FS;if(fl.length<n)return;
 const seg=fl.slice(-n),psd=welch(seg,512),df=FS/512,top=Math.floor(HI_HZ/df);
 // PSD plot (log10)
 const[x,w,h]=ctx2('cP'),lg=[];for(let k=1;k<=top;k++)lg.push(Math.log10(psd[k]+1e-12));
 const lo=Math.min(...lg),hi=Math.max(...lg),Y=v=>h-(v-lo)/(hi-lo+1e-9)*(h-20)-10;
 for(const b of BANDS){x.fillStyle=b[3]+'22';x.fillRect(b[1]/HI_HZ*w,0,(b[2]-b[1])/HI_HZ*w,h);}
 x.strokeStyle='#34d399';x.lineWidth=2*devicePixelRatio;x.beginPath();
 lg.forEach((v,i)=>{const px=(i+1)*df/HI_HZ*w;i?x.lineTo(px,Y(v)):x.moveTo(px,Y(v));});x.stroke();
 let pk=2;for(let k=2;k<=top;k++)if(psd[k]>psd[pk])pk=k;let ap=Math.ceil(7/df);for(let k=ap;k<=13/df;k++)if(psd[k]>psd[ap])ap=k;
 document.getElementById('pk').textContent=`peak ${(pk*df).toFixed(1)} Hz | alpha peak ${(ap*df).toFixed(1)} Hz`;
 label(x,`log10 uV^2/Hz  ${lo.toFixed(1)}..${hi.toFixed(1)}`,8,14*devicePixelRatio);
 // band powers
 const bp={};let tot=0;for(const b of BANDS){let s=0;for(let k=Math.ceil(b[1]/df);k*df<b[2];k++)s+=psd[k]*df;bp[b[0]]=s;tot+=s;}
 for(const b of BANDS){const pc=100*bp[b[0]]/(tot||1);document.getElementById('p'+b[0]).textContent=`${bp[b[0]].toFixed(1)} | ${pc.toFixed(0)}%`;document.getElementById('r'+b[0]).style.width=pc+'%';}
 document.getElementById('ratio').textContent=`theta/alpha ${(bp.Theta/bp.Alpha).toFixed(2)}  beta/alpha ${(bp.Beta/bp.Alpha).toFixed(2)}`;
 // spectrogram column from the last 2 s (512 pts), dB
 const col=welch(fl.slice(-512),512).slice(0,top+1).map(v=>10*Math.log10(v+1e-12));
 spec.push(col);if(spec.length>120)spec.shift();drawSpec(top);}

function color(t){const s=[[68,1,84],[59,82,139],[33,145,140],[94,201,98],[253,231,37]];t=Math.max(0,Math.min(0.9999,t))*4;const i=Math.floor(t),f=t-i;return s[i].map((v,j)=>Math.round(v+f*(s[i+1][j]-v)));}
function drawSpec(top){const[x,w,h]=ctx2('cS'),all=spec.flat().sort((a,b)=>a-b),lo=all[Math.floor(all.length*0.05)],hi=all[Math.floor(all.length*0.995)];
 const img=x.createImageData(120,top+1);
 spec.forEach((col,c)=>{const cc=c+120-spec.length;for(let r=0;r<=top;r++){const[R,G,B]=color((col[r]-lo)/(hi-lo+1e-9)),o=((top-r)*120+cc)*4;img.data.set([R,G,B,255],o);}});
 const tmp=document.createElement('canvas');tmp.width=120;tmp.height=top+1;tmp.getContext('2d').putImageData(img,0,0);
 x.imageSmoothingEnabled=false;x.drawImage(tmp,0,0,w,h);label(x,HI_HZ+' Hz',4,14*devicePixelRatio);label(x,'0',4,h-4);}

function stats(){const n=Math.min(cl.length,4*FS);let c=0;for(let i=cl.length-n;i<cl.length;i++)c+=cl[i];
 const pc=n?100*c/n:0,b=document.getElementById('clipb');b.textContent=`clip ${pc.toFixed(1)}% | gaps ${gaps}`;b.className=pc>1||gaps?'badge err':'badge';
 const now=performance.now();document.getElementById('rate').textContent=(rx*1000/(now-rateT)).toFixed(1)+' Hz';rx=0;rateT=now;}

function exportCsv(){const csv='sample,time_ms,uv,clip\n'+raw.map((v,i)=>`${idxs[i]},${Math.round(idxs[i]*1000/FS)},${v},${cl[i]}`).join('\n');
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv'}));a.download='exg_phone.csv';a.click();}

setInterval(()=>{if(!paused)drawTrace();},66);
setInterval(()=>{if(!paused)analyse();},500);
setInterval(stats,1000);
</script></body></html>
)rawliteral";

// ---------- ADS1015 ----------
bool adsWrite(uint8_t reg, uint16_t v)
{
  Wire.beginTransmission(ADS_ADDR);
  Wire.write(reg);
  Wire.write(v >> 8);
  Wire.write(v & 0xFF);
  return Wire.endTransmission() == 0;
}

// The pointer register already sits on the conversion register: a bare 2-byte read is enough.
bool adsReadConv(int16_t &v)
{
  if (Wire.requestFrom(ADS_ADDR, (uint8_t)2) != 2) return false;
  v = (int16_t)((Wire.read() << 8) | Wire.read());
  return true;
}

bool adsInit()
{
  if (!adsWrite(1, ADS_CFG)) return false;
  Wire.beginTransmission(ADS_ADDR);             // point at the conversion register, once
  Wire.write(0);
  return Wire.endTransmission() == 0;
}

// ---------- Sampler (core 1, high priority) ----------
void IRAM_ATTR onTick(void *) { xTaskNotifyGive(samplerTask); }

void sampler(void *)
{
  static const uint8_t W[NTAP] = { 1, 2, 3, 4, 5, 6, 7, 8, 7, 6, 5, 4, 3, 2, 1 };
  int16_t hist[NTAP] = {}, last = 0;
  uint8_t head = 0, phase = 0, clipLeft = 0;
  uint32_t idx = 0;
  const int16_t hiCnt = CLIP_HI_MV * 1000 / UV_PER_COUNT, loCnt = CLIP_LO_MV * 1000 / UV_PER_COUNT;
  for (;;) {
    uint32_t ticks = ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
    if (ticks > 1) late += ticks - 1;
    int16_t v;
    if (adsReadConv(v)) last = v;
    else i2cErr++, v = last;
    bool clip = v >= hiCnt || v <= loCnt || v >= FS_POS || v == FS_NEG;
    // Missed ticks reuse this read, so the output stays on the 250 Hz grid
    for (uint32_t t = 0; t < ticks; t++) {
      hist[head] = v;
      head = (head + 1) % NTAP;
      if (clip) clipLeft = NTAP;                  // flag every output whose window saw a clipped read
      else if (clipLeft) clipLeft--;
      if (++phase < DECIM) continue;
      phase = 0;
      int32_t acc = 0;
      for (uint8_t k = 0; k < NTAP; k++) acc += W[k] * hist[(head + k) % NTAP];
      Sample s = { idx++, (int32_t)lroundf(acc * (UV_PER_COUNT / 64)), (uint8_t)(clipLeft > 0) };
      clipped += s.clip;
      if (xQueueSend(q, &s, 0) != pdTRUE) dropped++;
    }
  }
}

// ---------- Web ----------
void onWs(uint8_t num, WStype_t type, uint8_t *, size_t)
{
  if (type == WStype_CONNECTED) {
    char msg[16];
    snprintf(msg, sizeof(msg), "F:%lu", (unsigned long)FS_HZ);
    ws.sendTXT(num, msg);
  }
}

void startWifi()
{
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);   // modem sleep wakes every DTIM beacon (~9.8 Hz): current bursts right in alpha
  WiFi.begin(STA_SSID, STA_PASS);
  WiFi.setTxPower(TX_POWER);
  Serial.printf("# joining %s", STA_SSID);
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < STA_TIMEOUT_MS) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\n# dashboard http://%s/\n", WiFi.localIP().toString().c_str());
  } else {
    WiFi.disconnect(true);
    WiFi.mode(WIFI_AP);
    WiFi.softAP(AP_SSID, AP_PASS);
    WiFi.setTxPower(TX_POWER);
    Serial.printf("\n# no %s: join AP %s / %s, open http://%s/\n", STA_SSID, AP_SSID, AP_PASS,
                  WiFi.softAPIP().toString().c_str());
  }
  if (MDNS.begin("eeg-node")) Serial.println("# also http://eeg-node.local/");
}

void setup()
{
  Serial.setTxBufferSize(4096);
  Serial.begin(BAUD);
  delay(300);
  Wire.begin(SDA_PIN, SCL_PIN, 400000);
  while (!adsInit()) {
    Serial.println("# ADS1015 not answering at 0x48 on SDA25/SCL26, retrying");
    delay(1000);
  }
  Serial.printf("# ADS1015 ok: AIN0-AIN1 +-2.048 V 1600 SPS, out %lu Hz, clip <%.0f or >%.0f mV\n",
                (unsigned long)FS_HZ, CLIP_LO_MV, CLIP_HI_MV);

  startWifi();
  server.on("/", [] { server.send_P(200, "text/html", INDEX_HTML); });
  server.begin();
  ws.begin();
  ws.onEvent(onWs);

  q = xQueueCreate(FS_HZ * 2, sizeof(Sample));   // 2 s of slack for loop() stalls
  xTaskCreatePinnedToCore(sampler, "sampler", 4096, NULL, configMAX_PRIORITIES - 2, &samplerTask, 1);
  esp_timer_create_args_t args = {};
  args.callback = onTick;
  args.name = "adsTick";
  esp_timer_handle_t timer;
  ESP_ERROR_CHECK(esp_timer_create(&args, &timer));
  ESP_ERROR_CHECK(esp_timer_start_periodic(timer, READ_US));
}

void loop()
{
  static char frame[2 + WS_BATCH * 28];
  static size_t flen = 0;
  static uint8_t inFrame = 0;
  static uint32_t lastStatus = 0;

  server.handleClient();
  ws.loop();

  Sample s;
  while (xQueueReceive(q, &s, 0) == pdTRUE) {
    Serial.printf("=%lu,%ld,%u\n", (unsigned long)s.idx, (long)s.uv, s.clip);
    if (!inFrame) flen = snprintf(frame, sizeof(frame), "D:");
    flen += snprintf(frame + flen, sizeof(frame) - flen, "%s%lu,%ld,%u", inFrame ? ";" : "",
                     (unsigned long)s.idx, (long)s.uv, s.clip);
    if (++inFrame == WS_BATCH) {
      if (ws.connectedClients()) ws.broadcastTXT(frame, flen);
      inFrame = 0;
    }
  }

  if (millis() - lastStatus >= 10000) {
    lastStatus = millis();
    Serial.printf("# fs=%lu late=%lu i2c_err=%lu dropped=%lu clipped=%lu clients=%u\n", (unsigned long)FS_HZ,
                  (unsigned long)late, (unsigned long)i2cErr, (unsigned long)dropped, (unsigned long)clipped,
                  ws.connectedClients());
  }
}
