// An independent, single-channel big-endian DSW1 writer shared by the
// numerical suite and the offline browser test. No instrument required.
import { crc32 } from "node:zlib";

export function stepWave({factor=1,channel=1,partial=false,legacy=false,n=1024,
  sample=i=>8000+Math.min(8000,Math.max(0,i-313)*400)}={}) {
  const tile=891, start=tile+56032, a=Buffer.alloc(start+2*n);
  const u=(i,x)=>a.writeUInt32BE(x,i), s=(i,x)=>a.writeUInt16BE(x,i);
  [50,841,tile,56032,start,2*n,a.length,0x44535731].forEach((value,i)=>u(4*i,value));
  s(tile,203); s(tile+2,138); s(420,1);
  s(32,251); a[34]=24; a[35]=1; a[44]=1; a[86]=a[45]=+partial;
  u(40,0xbbaca8ce);
  u(288,n); s(78,63); u(228,64); u(236,64);
  a[101+65*channel]=1;
  a.writeBigUInt64BE(1000000n,117+65*channel);
  a.writeInt32BE(125,129+65*channel);
  a.writeBigUInt64BE(475000000000n*BigInt(factor),316);
  a.writeBigUInt64BE(475000000000n,324);
  for(let i=0;i<n;i++) s(start+2*i,sample(i));
  if(legacy) { a.fill(0,28,50); return a; }
  u(36,crc32(a.subarray(start)));
  u(46,crc32(a.subarray(0,start)));
  return a;
}
