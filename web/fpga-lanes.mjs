// Read-only TIADC diagnostics on physical-rate Q6 data. Each residue
// class n mod M gets a DC term and a complex sinusoid. Frequency is shared.
import {control} from "./usb-display.mjs";
import {volts} from "./fpga-data.mjs";
import {crossings, TICK} from "./fpga-depth.mjs";

const TAU=2*Math.PI;
const average = a=>a.reduce((x,y)=>x+y,0)/a.length;
const fail = message=>{throw new Error(message);};
const rankError = "На линиях недостаточно разных фаз. Измените частоту синуса или развёртку.";
const toneError = "Форма плохо согласуется с синусом. Проверьте вход, частоту и уровень.";

// Order after the original conversion wrappers. The discarded margins
// are multiples of M. These are T10 software indices, not pad numbers.
export function laneOrder(h,ch) {
  if (![0,1].includes(ch) || !((1<<ch) & h.enabled)) fail("Канал выключен.");
  if (h.enabled===3) return [1,0,3,2].map(i=>4*ch+i);
  if (h.rate===950e6) return [5,1,4,0,7,3,6,2];
  if (h.rate===475e6) return [1,5,4,0,7,3,6,2];
  if (h.rate>0 && h.rate<=237.5e6) return [1,5,4,0,3,7,6,2];
  fail("Неизвестный порядок линий при этой частоте АЦП.");
}

function estimate(edges,N) {
  // Regress the time of each half-cycle on its ordinal. Individual
  // interpolation errors don't accumulate like errors in cycle counts.
  const n=edges.length, center=(n-1)/2;
  if (n<8) fail("Для автопоиска нужны хотя бы четыре периода в записи.");
  let dot=0;
  for(let i=0;i<n;++i) dot+=(i-center)*edges[i];
  return N*TICK*(n-1)*n*(n+1)/(24*dot);
}

function basis(c,s,f) {
  const N=c.length, w=TAU*f/N, cw=Math.cos(w), sw=Math.sin(w);
  let u=1,v=0;
  for(let i=0;i<N;i++) {
    // Limit error propagation in long records. Centre the phase at the
    // segment midpoint to reduce correlation with frequency error.
    if (!(i&255)) {
      const t=w*(i-(N-1)/2);
      u=Math.cos(t); v=Math.sin(t);
    }
    c[i]=u; s[i]=v;
    const t=cw*u-sw*v;
    v=sw*u+cw*v; u=t;
  }
}

// Fit DC, cosine and sine by eliminating the constant column. Project
// the frequency derivative onto the orthogonal complement of all three
// regressors before taking the shared Gauss-Newton frequency step.
function solve(row,M,c,s) {
  const N=c.length, m=N/M, fits=[];
  let gradient=0, curvature=0;
  for(let k=0;k<M;k++) {
    let yc=0,ys=0,cc=0,cs=0,ss=0,x=0,z=0,y=0;
    for(let i=k;i<N;i+=M) {
      const u=c[i],v=s[i],p=row[i];
      y+=p; x+=u; z+=v;
      cc+=u*u; cs+=u*v; ss+=v*v; yc+=p*u; ys+=p*v;
    }
    x/=m; z/=m;
    cc-=m*x*x; cs-=m*x*z; ss-=m*z*z;
    yc-=y*x; ys-=y*z;
    const det=cc*ss-cs*cs;
    const min=(cc+ss-Math.hypot(cc-ss,2*cs))/2;
    if (!(min>=.02*m && det>0)) fail(rankError);
    const a=(ss*yc-cs*ys)/det, b=(cc*ys-cs*yc)/det;
    const dc=y/m-a*x-b*z, amp=Math.hypot(a,b);
    let loss=0,cg=0,sg=0,g2=0,g0=0;
    for(let i=k;i<N;i+=M) {
      const u=c[i], v=s[i];
      const e=row[i]-(dc+a*u+b*v);
      const g=TAU/N*(i-(N-1)/2)*(b*u-a*v);
      loss+=e*e;
      gradient+=g*e;
      g2+=g*g; g0+=g; cg+=u*g; sg+=v*g;
    }
    cg-=g0*x; sg-=g0*z;
    curvature+=g2-g0*g0/m-(ss*cg*cg-2*cs*cg*sg+cc*sg*sg)/det;
    const phaseVar=loss/(m-3)*(ss*b*b+2*cs*a*b+cc*a*a)/(det*amp**4);
    fits.push({a,b,dc,amp,rms:Math.sqrt(loss/m),phaseVar});
  }
  return {fits,step:gradient/curvature};
}

// DFT of the periodic phasors and offsets. These predicted components
// are conditional on a single-tone model. No FFT of the input is claimed.
function images(fits,rate,hz) {
  const n=fits.length, out=[];
  const base=Math.hypot(average(fits.map(t=>t.a)),average(fits.map(t=>t.b)));
  const dc=average(fits.map(t=>t.dc));
  function add(kind,k,f,amp) {
    f=Math.abs(f-rate*Math.round(f/rate));
    if (amp>base*1e-12)
      out.push({kind,k,hz:f,dbc:20*Math.log10(amp/base)});
  }
  for(let k=1;k<n;k++) {
    let real=0,imag=0,d=0,q=0;
    for(let i=0;i<n;i++) {
      const x=TAU*k*i/n, u=Math.cos(x),v=Math.sin(x),t=fits[i];
      real+=t.b*u+t.a*v;
      imag+=t.a*u-t.b*v;
      d+=(t.dc-dc)*u; q-=(t.dc-dc)*v;
    }
    add("tone",k,hz+k*rate/n,Math.hypot(real,imag)/n);
    if(k<=n/2) add("dc",k,k*rate/n,Math.hypot(d,q)*(k===n/2 ? 1:2)/n);
  }
  return out.sort((a,b)=>b.dbc-a.dbc);
}

export function inspectLanes(h,t,ch,{hz=null}={}) {
  const order=laneOrder(h,ch), M=order.length;
  const row=t?.full?.channels[ch];
  if (!row) fail("Для диагностики нужен полный кадр FSE2.");
  const N=row.length;
  if (N!==h.samples || N%M || N/M<16 || N>51000 || !(h.rate>0 && h.rate<=1e9))
    fail("Недопустимая длина или частота записи.");
  const {edges,clipped,quiet,hi,lo}=t.full.tracks?.[ch] ?? crossings(row);
  if (clipped) fail("Перегрузка. Уменьшите сигнал или измените В/дел.");
  if (quiet) fail("Слишком малый размах. Увеличьте сигнал в пределах диапазона.");
  const automatic=hz===null;
  if(!automatic && !(Number.isFinite(hz) && hz>0 && hz<h.rate/2))
    fail("Частота должна быть положительной и меньше половины частоты АЦП.");
  // Above Fs/4 a true half-cycle can fall entirely inside the
  // hysteresis band. Translate by Fs/2 for the initial estimate only.
  let f;
  if (!automatic) f=hz*N/h.rate;
  else if (edges.length>N/2) {
    const reflected=row.map((v,i)=>i%2 ? hi+lo-v : v);
    f=N/2-estimate(crossings(reflected).edges,N);
  } else f=estimate(edges,N);
  const c=new Float64Array(N), s=new Float64Array(N);
  let fits;
  for(let pass=0;;++pass) {
    if (!(f>=3.999 && f<N/2)) fail("Нужны четыре периода и частота ниже половины частоты АЦП.");
    basis(c,s,f);
    const result=solve(row,M,c,s);
    fits=result.fits;
    if (!automatic || Math.abs(result.step)<1e-9) break;
    if (pass>=7 || !Number.isFinite(result.step) || Math.abs(result.step)>.6) fail(toneError);
    f+=result.step;
  }
  hz=f*h.rate/N;
  if (!fits.every(t=>t.amp>=256 && Math.SQRT2*t.rms/t.amp<=.10)) fail(toneError);
  const a=average(fits.map(t=>t.a)), b=average(fits.map(t=>t.b));
  const amp=average(fits.map(t=>t.amp)), dc=average(fits.map(t=>t.dc));
  const phase=fits.map(t=>Math.atan2(t.a*b-t.b*a,t.a*a+t.b*b));
  const ref=average(phase), varMean=average(fits.map(t=>t.phaseVar))/M;
  const toV=h.scale[ch]/(h.unit*h.ydiv*1e6);
  const lanes=fits.map((t,i)=>{
    const angle=phase[i]-ref;
    // Without a bound on the phase, a folded tone can appear to have
    // a large alternating delay. Never unwrap it into a calibration.
    if (Math.abs(angle)>=Math.PI*hz/h.rate) fail("Сдвиг не укладывается в половину шага АЦП. Проверьте частоту и наложение спектров.");
    const se=Math.sqrt((1-2/M)*t.phaseVar+varMean);
    return {i,lane:order[i],dc:volts(h,ch,t.dc),amplitude:t.amp*toV,
      offsetMv:(t.dc-dc)*toV*1000, gainPct:100*(t.amp/amp-1), phaseDeg:angle*360/TAU,
      timePs:angle*1e12/(TAU*hz), residualMv:t.rms*toV*1000, noisePs:se*1e12/(TAU*hz)};
  });
  return {hz,automatic,rate:h.rate,ch,samples:N,dc:volts(h,ch,dc),amplitude:amp*toV,
    lanes,images:images(fits,h.rate,hz)};
}

export function lanesCsv(r,t,synthetic) {
  const header="synthetic,frame,segment,channel,rate_hz,tone_hz,automatic,n,phase_index,software_lane,dc_v,amplitude_v,offset_mv,gain_percent,phase_deg,equiv_ps,residual_rms_mv,noise_equiv_ps";
  const prefix=[+synthetic,t.frame,t.index+1,r.ch+1,r.rate,r.hz,+r.automatic,r.samples];
  const rows=r.lanes.map(v=>[...prefix,v.i,v.lane,v.dc,v.amplitude,v.offsetMv,v.gainPct,v.phaseDeg,
    v.timePs,v.residualMv,v.noisePs].join(","));
  return [header,...rows,""].join("\r\n");
}

export async function readHealth(link) {
  const v=await control(link,0x60,5,80);
  if (v.byteLength!==80 || v.getUint32(0)!==0x44484333) fail("Нет корректного ответа DHC3.");
  const lanes=Array.from({length:8},(_,i)=>v.getUint32(4+i*4,true));
  const clocks=[0,1].map(k=>({errors:v.getUint32(48+k*4,true),hz:v.getUint32(56+k*4,true)}));
  const jobs={failures:v.getUint32(64,true),start:v.getUint32(68,true),
    ready:v.getUint32(72,true),invalid:v.getUint32(76,true)};
  if (jobs.invalid>0x7fff) fail("Неверная маска DHC3.");
  if (clocks.some(c=>c.hz && (c.hz<2605 || c.hz>200000000))) fail("Неверная частота DHC3.");
  return {lanes,recovered:v.getUint32(36,true),lost:lanes.reduce((a,b)=>a+b,0),
    auto:v.getUint32(40,true),roll:v.getUint32(44,true),clocks,jobs};
}
