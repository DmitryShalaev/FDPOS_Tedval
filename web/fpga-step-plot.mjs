// Static trace and interpolation markers. The movable sample cursor
// lives in its own overlay, so pointer motion never rescans a segment.
import { pathSamples } from "./fpga-scope.mjs";
import { volts } from "./fpga-data.mjs";

export const stepColors=["#ffdd00","#00ddff"];
export const stepMarks={level:"#d9edff",peak:"#ffad57",stable:"#60e4a8"};
const clamp=(x,a,b)=>Math.max(a,Math.min(x,b));
const number=x=>String(+x.toPrecision(4));

function extent(n,e,p,zoom) {
  if(!zoom || !e) return [0,n-1];
  const margin=Math.max(4/p.physical,(e.steps??0)/p.physical);
  const a=e.first??e.mid, b=e.last??e.mid;
  if(e.record.rangeOnly) return [Math.max(0,Math.floor(a-margin)),Math.min(n-1,Math.ceil(b+margin))];
  return [Math.max(0,Math.floor(a-3.5*margin)),Math.min(n-1,Math.ceil(b+(p.window+.5)*margin))];
}

function ticks(span,slots) {
  const scale=10**Math.floor(Math.log10(span/slots));
  return scale*[1,2,5,10].find(d=>d*scale>=span/slots);
}

export function drawStep(canvas,s,bank,e,zoom) {
  const {width:w,height:h}=canvas.getBoundingClientRect();
  if(w<128 || h<100) return null;
  const ratio=clamp(window.devicePixelRatio || 1,1,3);
  const pw=Math.round(w*ratio),ph=Math.round(h*ratio);
  if(canvas.width!==pw || canvas.height!==ph) { canvas.width=pw; canvas.height=ph; }
  const g=canvas.getContext("2d");
  g.setTransform(pw/w,0,0,ph/h,0,0);
  g.clearRect(0,0,w,h);
  const {row,low,high}=bank, {capture,p}=s, {channel,dt}=p;
  const [start,end]=extent(row.length,e,p,zoom);
  const narrow=w<460;
  const left=narrow?44:62, right=w-(narrow?29:40), top=13, bottom=h-25;
  const width=right-left,height=bottom-top;
  let lo=low??row[start], hi=high??row[start];
  for(let i=start;i<=end;i++) { lo=Math.min(lo,row[i]); hi=Math.max(hi,row[i]); }
  const pad=.11*Math.max(1,hi-lo);
  hi+=pad; lo-=pad;
  const dx=width/Math.max(1,end-start);
  const x=i=>left+(i-start)*dx, y=q=>top+(hi-q)*height/(hi-lo);
  const v=q=>volts(capture.h,channel,q);
  const color=stepColors[channel], {level,peak,stable}=stepMarks;
  function line(a,b,c,d,stroke,dash=[]) {
    g.strokeStyle=stroke; g.setLineDash(dash); g.lineWidth=1;
    g.beginPath(); g.moveTo(a,b); g.lineTo(c,d); g.stroke();
  }
  function dot(i,q,fill,r=3.4) {
    g.fillStyle=fill; g.strokeStyle="#000"; g.lineWidth=1.5; g.setLineDash([]);
    g.beginPath(); g.arc(x(i),y(q),r,0,2*Math.PI); g.fill(); g.stroke();
  }
  const font=narrow?10:12;
  g.font=font+"px Segoe UI, sans-serif"; g.textBaseline="middle";
  // Positive/negative readouts are relative to the selected 50 % instant,
  // or to sample zero when no transition can be resolved.
  const span=high-low, ref=e?.mid??0;
  const a=(start-ref)*dt,b=(end-ref)*dt,range=Math.max(dt,b-a);
  const unit=range>=3e6?1e6:range>=3e3?1e3:1, suffix=unit===1?"нс":unit===1e3?"мкс":"мс";
  const step=ticks(range,Math.max(2,Math.floor(width/(narrow?62:86))));
  g.textAlign="center";
  for(let j=Math.ceil(a/step);j<=Math.floor(b/step);j++) {
    const pos=x(ref+j*step/dt),label=number(j*step/unit)+" "+suffix;
    line(pos,top,pos,bottom,j?"#292f34":"#97a8b8",j?[]:[4,3]);
    const mw=g.measureText(label).width/2+1;
    g.fillStyle=j?"#a8b5bd":level;
    g.fillText(label,clamp(pos,mw,w-mw),bottom+13);
  }
  for(let i=0;i<=6;i++) line(left,top+i*height/6,right,top+i*height/6,"#262b2f");
  // A small signal inside a large excursion may not have room for five
  // separate axis labels. Fall back to a plain voltage axis in that case.
  const swing=span*height/(hi-lo), delta=font+2;
  const labels=swing*(50-p.percent)/100>delta;
  const refs=swing*p.percent/100>delta?[0,p.percent,50,100-p.percent,100]:[p.percent,50,100-p.percent];
  for(const z of labels?refs:[0,25,50,75,100]) {
    const q=labels?low+span*z/100:lo+(hi-lo)*z/100,pos=y(q);
    const reference=labels && z>0 && z<100;
    if(labels) line(left,pos,right,pos,reference?"#71808c":"#51585e",reference?[4,4]:[2,3]);
    g.fillStyle=reference?level:"#a6b0b9";
    g.textAlign="right"; g.fillText(number(v(q))+" В",left-4,pos,left-6);
    if(labels) { g.textAlign="left"; g.fillText(z+"%",right+4,pos,w-right-5); }
  }
  const finish=p.rising?high:low;
  if(e?.duration!=null) {
    const len=e.last-e.first;
    g.fillStyle="#ffae5710";
    if(e.before) g.fillRect(x(e.first-3*len),top,dx*3*len,height);
    if(e.after) g.fillRect(x(e.last),top,dx*3*len,height);
    if(e.end!=null) {
      const band=span*p.tolerance/100,ya=y(finish+band),yb=y(finish-band);
      g.fillStyle="#60e4a833";
      g.fillRect(x(e.mid),ya,x(e.end)-x(e.mid),yb-ya);
      line(x(e.mid),ya,x(e.end),ya,"#60e4a870",[4,4]);
      line(x(e.mid),yb,x(e.end),yb,"#60e4a870",[4,4]);
      line(x(e.end),top,x(e.end),bottom,"#60e4a880",[1,4]);
    }
    for(const i of [e.first,e.last]) line(x(i),top,x(i),bottom,"#bddeff70",[2,3]);
    if(e.stable!=null) line(x(e.stable),top,x(e.stable),bottom,"#60e4a8a0",[4,3]);
  }
  g.setLineDash([]); g.lineWidth=1.65; g.strokeStyle=color;
  g.beginPath();
  pathSamples(row,start,end,Math.max(1,Math.floor(width)),i=>g.lineTo(x(i),y(row[i])));
  g.stroke();
  if(dx>=5 || start===end) {
    g.fillStyle=color;
    for(let i=start;i<=end;i++) g.fillRect(x(i)-1.5,y(row[i])-1.5,3,3);
  }
  if(e) {
    dot(e.mid,(low+high)/2,level);
    if(e.duration!=null) {
      const first=low+span*(p.rising?p.percent:100-p.percent)/100;
      dot(e.first,first,level); dot(e.last,low+high-first,level);
      for(const point of [e.before,e.after])
        if(point?.percent) dot(point.x,row[point.x],peak,4.6);
      if(e.stable!=null) {
        const i=Math.floor(e.stable);
        dot(e.stable,row[i]+(row[i+1]-row[i])*(e.stable-i),stable,4.6);
      }
    } else if(e.reason==="sparse") {
      for(const i of [Math.floor(e.first),Math.ceil(e.last)]) dot(i,row[i],peak);
    }
  }
  return {start,end,x,y,top,bottom:h-bottom,index:pos=>clamp(Math.round(start+(pos-left)/dx),start,end)};
}
