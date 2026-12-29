// Common R21 instruction adapters. The same function is evaluated in the
// display worker and the CPU-only harness. See plus/cpu_test.py.
"use strict";
function installPlusCpu() {
  // This subset executes VFPv3 in the same round-to-nearest and default
  // NaN mode (FPSCR.DN) as the Plus guest. Preserve raw payloads on moves.
  const c = DisplayCPU.prototype;
  const wide = c.thumbWide, fail = c.fail, vector = c.vector, arm = c.armStep;
  function put(cpu, dbl, index, value) {
    if (!Number.isNaN(value)) (dbl ? cpu.vd : cpu.vs)[index] = value;
    else if (!dbl) cpu.vi[index] = 0x7fc00000;
    else {
      cpu.vi[2*index] = 0;
      cpu.vi[2*index+1] = 0x7ff80000;
    }
    return true;
  }
  c.vector = function (w) {
    const fp = w & 0x0fbf0fd0, dbl = !!(w & 256);
    const bits = this.vi, r = this.r, floats = dbl ? this.vd : this.vs;
    const dest = w >>> 12 & 15, src = w & 15, left = w >>> 16 & 15;
    const sd = 2*dest + (w >>> 22 & 1), sm = 2*src + (w >>> 5 & 1);
    const dd = dest + 16*(w >>> 22 & 1), dm = src + 16*(w >>> 5 & 1);
    const to = dbl ? dd : sd, from = dbl ? dm : sm;
    const lane = dbl ? 2*dd : sd;
    if ((w & 0x0fffffff) === 0x0ef1fa10) { // VMRS APSR_nzcv
      Object.assign(this,this.vflags ?? {n:false,z:false,c:false,v:false});
      return true;
    }
    if ((w & 0x0fef0fff) === 0x0ee10a10 && dest !== 15) {
      // VMRS Rt, FPSCR / VMSR FPSCR, Rt. Retain the control and sticky
      // fields across a save/restore. R21 arithmetic only models the
      // default-NaN, round-to-nearest mode used by the firmware.
      if (w & 0x100000) {
        const f = this.vflags ?? {};
        r[dest] = (f.n<<31) | (f.z<<30) | (f.c<<29) | (f.v<<28) |
          (this.fpControl ?? 0x02000000);
      } else {
        const v = r[dest];
        this.fpControl = v & 0x0ff7009f;
        this.vflags = { n: !!(v >>> 31), z: !!(v & 0x40000000),
                        c: !!(v & 0x20000000), v: !!(v & 0x10000000) };
      }
      return true;
    }
    if ((w & 0x0fe00fd0) === 0x0c400b10) { // VMOV Dm, Rt, Rt2 (both directions)
      if (w & 0x100000) {
        r[dest] = bits[2*dm];
        r[left] = bits[2*dm+1];
      } else {
        bits[2*dm] = r[dest];
        bits[2*dm+1] = r[left];
      }
      return true;
    }
    if ((w & 0x0fe00f7f) === 0x0e000a10 && dest !== 15) {
      const index = 2*left + (w >>> 7 & 1);
      if (w & 0x100000) r[dest] = bits[index];
      else bits[index] = r[dest];
      return true;
    }
    if ((w & 0x0f200e00) === 0x0d000a00) { // VLDR / VSTR
      const base = left===15 ? (this.at+(this.thumb?4:8)) & ~3 : r[left];
      const addr = (base + (w & 0x800000 ? 4 : -4)*(w & 255)) >>> 0;
      for(let i=0; i<(dbl?2:1); ++i) {
        if(w & 0x100000) bits[lane+i]=this.read(addr+4*i);
        else this.write(addr+4*i,bits[lane+i]);
      }
      return true;
    }
    const multi = w & 0x0fa00e00;
    if (multi === 0x0ca00a00 || multi === 0x0d200a00) { // VLDM/VSTM IA! and DB!
      const num = w & 255, db = multi === 0x0d200a00;
      if (left === 15 || num === 0 || (dbl && (num & 1)) || lane+num > (dbl?64:32)) return false;
      const start = (r[left] - (db ? 4*num : 0)) >>> 0;
      for (let i=0; i<num; ++i) {
        if (w & 0x100000) bits[lane+i] = this.read(start+4*i);
        else this.write(start+4*i,bits[lane+i]);
      }
      r[left] = db ? start : start+4*num;
      return true;
    }
    if ((fp & ~0x10100) === 0x0eba0ac0) { // VCVT from fixed-point
      const x = bits[lane];
      floats[to] = (w & 0x10000 ? x : x | 0) * 2 ** (sm - 32);
      return true;
    }
    if ((w & 0x0fb00ef0) === 0x0eb00a00) { // VMOV immediate
      const exp = (left & 3) + (left & 4 ? -3 : 1);
      floats[to] = (left & 8 ? -1 : 1) * (1 + src / 16) * 2 ** exp;
      return true;
    }
    if ((fp & ~0x10180) === 0x0eb40a40) { // VCMP / VCMPE
      const a = floats[to], b = fp & 0x10000 ? 0 : floats[from];
      this.vflags = { n: a < b, z: a === b, c: !(a < b), v: Number.isNaN(a) || Number.isNaN(b) };
      return true;
    }
    if ((fp & ~0x10180) === 0x0ebc0a40) { // VCVT truncates, VCVTR rounds to nearest even
      const signed = !!(fp & 0x10000), value = floats[from];
      const whole = Math.floor(value), delta = value - whole;
      const rounded = fp & 128 ? Math.trunc(value) :
        whole + Number(delta > 0.5 || delta === 0.5 && (whole & 1));
      bits[sd] = Math.max(signed ? -2147483648 : 0,Math.min(signed ? 2147483647 : 4294967295, rounded));
      return true;
    }
    switch (fp & ~256) {
      case 0x0eb00a40: case 0x0eb10a40: case 0x0eb00ac0: { // VMOV, VNEG, VABS
        const srcWord = dbl ? 2*dm : sm;
        const sign = bits[srcWord + Number(dbl)];
        if (dbl) bits[lane] = bits[srcWord];
        bits[lane + Number(dbl)] = fp & 128 ? sign & 0x7fffffff : fp & 0x10000 ? sign ^ 0x80000000 : sign;
        return true;
      }
      case 0x0eb80a40: floats[to] = bits[sm]; return true; // U32
      case 0x0eb80ac0: floats[to] = bits[sm] | 0; return true; // S32
      case 0x0eb70ac0: return put(this,!dbl,dbl?sd:dd,floats[from]);
      case 0x0eb10ac0: return put(this,dbl,to,Math.sqrt(floats[from]));
    }
    const lhs = floats[dbl ? left + 16*(w >>> 7 & 1) : 2*left + (w >>> 7 & 1)], rhs = floats[from];
    switch (w & 0x0fb00e50) {
      case 0x0e000a00: case 0x0e000a40:
      case 0x0e100a00: case 0x0e100a40: {
        const product = dbl ? lhs*rhs : Math.fround(lhs*rhs);
        const reverse = !!(w & 0x100000);
        const x = reverse ? -floats[to] : floats[to];
        return put(this,dbl,to,(w & 64 ? -product : product) + x);
      }
      case 0x0e200a00: return put(this,dbl,to,lhs*rhs);
      case 0x0e200a40: return put(this,dbl,to,-(lhs*rhs));
      case 0x0e300a00: return put(this,dbl,to,lhs+rhs);
      case 0x0e300a40: return put(this,dbl,to,lhs-rhs);
      case 0x0e800a00: return put(this,dbl,to,lhs/rhs);
    }
    return vector.call(this,w);
  };
  function usub16(cpu, a, b) {
    const low = (a & 65535) - (b & 65535), high = (a >>> 16) - (b >>> 16);
    cpu.byteMask = (high < 0 ? 0 : 0xffff0000) | (low < 0 ? 0 : 0xffff);
    return (high << 16) | (low & 65535);
  }
  function select(cpu, a, b) {
    const mask = cpu.byteMask ?? 0;
    return (a & mask) | (b & ~mask);
  }
  function saturate(cpu, value, unsigned, bits, asr, shift) {
    // Both SSAT and USAT take a signed input. The immediate is one
    // less than the width for SSAT, exactly the width for USAT.
    const x = asr ? value >> (shift || 31) : value << shift;
    const limit = 2 ** bits, low = unsigned ? 0 : -limit;
    if (x >= low && x < limit) return x;
    cpu.q = true;
    return x < low ? low : limit-1;
  }
  function halfProduct(cpu,a,b,d,acc,topA,topB) {
    const x=topA ? a>>16 : a<<16>>16, y=topB ? b>>16 : b<<16>>16;
    const sum=x*y+(acc===15 ? 0 : cpu.r[acc]|0);
    if ((sum|0)!==sum) cpu.q=true;
    cpu.r[d]=sum;
  }
  function dual(cpu, a, b, d, acc, wide) {
    const r = cpu.r, product = (a<<16>>16)*(b<<16>>16) + (a>>16)*(b>>16);
    if (wide) {
      const sum = (BigInt(r[acc])<<32n) + BigInt(r[d]) + BigInt(product);
      r[d] = Number(sum & 0xffffffffn);
      r[acc] = Number(sum>>32n & 0xffffffffn);
    } else {
      const sum = (acc===15 ? 0 : r[acc]|0) + product;
      if ((sum|0)!==sum) cpu.q = true;
      r[d] = sum;
    }
  }
  c.armStep = function () {
    // Decode the DSP instructions before the model's generic transfer
    // patterns. In particular SMLAD is not a store to the accumulator.
    const w = this.u32[(this.pc - 0x40000000) >>> 2], op = w & 0x0ff000f0;
    const half=(w & 0x0ff00090)===0x01000080;
    if ((w & 0x0e000010) !== 0x06000010 && op !== 0x00600090 && !half) return arm.call(this);
    if ((w >>> 28) !== 14 && ((w >>> 28) === 15 || !this.condition(w >>> 28))) return arm.call(this);
    const r = this.r, d = w >>> 12 & 15, n = w >>> 16 & 15, m = w & 15, s = w >>> 8 & 15;
    if (half) halfProduct(this,r[m],r[s],n,d,w&32,w&64);
    else if ((w & 0x0fa00030) === 0x06a00010)
      r[d] = saturate(this,r[m],w & 0x400000,w >>> 16 & 31,w & 64,w >>> 7 & 31);
    else if ((w & 0x0ff00ff0) === 0x06500f70) r[d] = usub16(this,r[n],r[m]);
    else if ((w & 0x0ff00ff0) === 0x06800fb0) r[d] = select(this,r[n],r[m]);
    else if (op === 0x00600090) r[n] = r[d] - Math.imul(r[m],r[s]);
    else if (op === 0x07000010) dual(this,r[m],r[s],n,d,false);
    else if (op === 0x07400010) dual(this,r[m],r[s],d,n,true);
    else return arm.call(this);
    r[15] = this.pc + 8;
    this.pc += 4;
  };
  function logical(cpu, op, n, d, b, flags) {
    const a = n===15 ? 0 : cpu.r[n];
    const value = op===0 ? a&b : op===1 ? a&~b : op===2 ? a|b : op===3 ? a|~b : a^b;
    if (d!==15) cpu.r[d] = value;
    if (flags) cpu.nz(value);
  }
  c.fail = function (message) {
    if (this.thumb && (message.startsWith("Thumb 0x") || message === "signed load")) {
      const h = this.read(this.at, 2), r = this.r;
      if ((h & 0xff00) === 0xba00 && (h & 0xc0) !== 0x80) {
        // REV / REV16 / REVSH. The halfword form sign-extends only
        // after reversing the two low bytes. All three preserve flags.
        const x = r[h >>> 3 & 7], kind = h >>> 6 & 3;
        const pairs = ((x & 0xff00ff) << 8) | ((x >>> 8) & 0xff00ff);
        r[h & 7] = kind === 0 ? (pairs << 16) | (pairs >>> 16)
          : kind === 1 ? pairs : (pairs << 16) >> 16;
        return;
      }
      if ((h & 0xf000) === 0xc000) { // STMIA / LDMIA
        const n = h >>> 8 & 7, load = h & 0x800;
        let a = r[n];
        for (let i = 0; i < 8; ++i) if (h & (1 << i)) {
          if (load) r[i] = this.read(a);
          else this.write(a, r[i]);
          a += 4;
        }
        if (!load || !(h & (1 << n))) r[n] = a;
        return;
      }
      if ((h & 0xf600) === 0x5600) { // LDRSB / LDRSH with a register offset
        const size = h & 0x800 ? 2 : 1, high = 32 - size * 8;
        r[h & 7] = this.read(r[h >>> 3 & 7] + r[h >>> 6 & 7], size) << high >> high;
        return;
      }
    }
    return fail.call(this, message);
  };
  c.thumbWide = function (h, j) {
    const r = this.r, t = j >>> 12;
    if ((h & 0xfff0) === 0xfa90 && (j & 0xf0f0) === 0xf0a0 && (h&15) === (j&15)) {
      // ARMv7-A RBIT T1. Swap adjacent bits, then pairs, nibbles,
      // bytes and halfwords. Both encoded Rm fields must agree.
      const src=h&15, dst=j>>>8&15;
      if (src===13 || src===15 || dst===13 || dst===15) return wide.call(this,h,j);
      let n=r[src];
      n=((n&0x55555555)<<1) | ((n>>>1)&0x55555555);
      n=((n&0x33333333)<<2) | ((n>>>2)&0x33333333);
      n=((n&0x0f0f0f0f)<<4) | ((n>>>4)&0x0f0f0f0f);
      n=((n&0x00ff00ff)<<8) | ((n>>>8)&0x00ff00ff);
      r[dst]=(n<<16)|(n>>>16);
      return;
    }
    if ((h & 0xfff0) === 0xfb10 && !(j & 0xc0))
      return halfProduct(this,r[h&15],r[j&15],j>>>8&15,t,j&32,j&16); // SMLAxy / SMULxy
    if ((h & 0xfff0) === 0xfb20 && !(j & 0xf0))
      return dual(this,r[h&15],r[j&15],j>>>8&15,t,false); // SMLAD / SMUAD
    if ((h & 0xfff0) === 0xfbc0 && (j & 0xf0) === 0xc0)
      return dual(this,r[h&15],r[j&15],t,j>>>8&15,true); // SMLALD
    if ((h & 0xff90) === 0xfb80 && !(j & 0xf0)) { // {S,U}{MULL,MLAL}
      const a = r[h & 15], b = r[j & 15], high = j >>> 8 & 15;
      let n = h & 32 ? BigInt(a)*BigInt(b) : BigInt(a | 0)*BigInt(b | 0);
      if (h & 64) n += (BigInt(r[high]) << 32n) + BigInt(r[t]);
      r[t] = Number(n & 0xffffffffn);
      r[high] = Number(n >> 32n & 0xffffffffn);
      return;
    }
    if ((h & 0xfe40) === 0xe840 && (h & 0x120) && (h & 15) !== 15) {
      // LDRD/STRD immediate, including negative offsets and write-back.
      const n = h & 15, t2 = j >>> 8 & 15;
      const next = (r[n] + (h & 128 ? 4 : -4) * (j & 255)) >>> 0;
      const base = h & 256 ? next : r[n];
      if (h & 16) {
        r[t] = this.read(base);
        r[t2] = this.read(base + 4);
      } else {
        this.write(base,r[t]);
        this.write(base + 4,r[t2]);
      }
      if (h & 32) r[n] = next;
      return;
    }
    // T32 logical instructions must keep the shifter carry when S is set.
    const n = h & 15, d = j >>> 8 & 15, flags = !!(h & 16);
    const op = h >>> 5 & 15;
    if ((h & 0xfe00) === 0xea00 && op<=4 && !(j & 0x8000)) {
      const shift = (j >>> 12 & 7)*4 + (j >>> 6 & 3);
      const b = this.shift(r[j & 15], j >>> 4 & 3, shift, false, flags);
      return logical(this,op,n,d,b,flags);
    }
    if ((h & 0xfa00) === 0xf000 && !(j & 0x8000) && (op<=4 || op===10 || op===11)) {
      const k = ((h & 1024)<<1) | ((j >>> 12 & 7)<<8) | (j & 255);
      let value = k & 255;
      if (k >= 1024) {
        const byte = 128 | (k & 127), rot = k >>> 7;
        value = (byte >>> rot) | (byte << (32-rot));
        if (op<=4 && flags) this.c = !!(value >>> 31);
      } else if (k >= 768) value *= 0x01010101;
      else if (k >= 512) value = (value<<8) | (value<<24);
      else if (k >= 256) value |= value<<16;
      if (op<=4) return logical(this,op,n,d,value,flags);
      // ADC/SBC use the pre-instruction operand even when Rn == Rd.
      const a = r[n], b = (op===10 ? value : ~value) >>> 0;
      const sum = a + b + Number(this.c);
      r[d] = sum;
      if (flags) {
        this.nz(sum);
        this.c = sum>=2**32;
        this.v = (~(a^b)&(a^sum))<0;
      }
      return;
    }
    if ((h & 0xff50) === 0xf300 && !(j & 0x8020)) { // SSAT / USAT
      const shift = (j >>> 12 & 7)*4 + (j >>> 6 & 3);
      if ((h & 32) && !shift) return wide.call(this,h,j); // SSAT16 / USAT16
      r[d] = saturate(this,r[n],h & 128,j & 31,h & 32,shift);
      return;
    }
    if ((h & 0xfff0) === 0xf340 && !(j & 0x8020)) { // SBFX T1
      const lo = (j >>> 12 & 7)*4 + (j >>> 6 & 3), top = lo + (j & 31);
      if (top > 31 || n===13 || n===15 || d===13 || d===15) return wide.call(this,h,j);
      // Move the field's sign to bit 31 before shifting it back. This
      // also handles a one-bit all-ones result and the full 32-bit field.
      r[d] = (r[n] << (31-top)) >> (31-(j & 31));
      return;
    }
    if ((h & 0xfff0) === 0xf360 && !(j & 0x8020)) { // BFI / BFC
      const lo = (j >>> 12 & 7)*4 + (j >>> 6 & 3), hi = j & 31;
      const mask = (0xffffffff >>> (31-hi)) & (0xffffffff << lo);
      r[d] = (r[d] & ~mask) | (((n===15 ? 0 : r[n])<<lo) & mask);
      return;
    }
    if ((h & 0xffe0) === 0xfa00 && (j & 0xf0c0) === 0xf080) { // SXTAH / UXTAH
      const shift = (j >>> 4 & 3) * 8, value = r[j & 15];
      const half = ((value >>> shift) | (value << (32 - shift))) & 65535;
      r[d] = (n === 15 ? 0 : r[n]) + (h & 16 ? half : half << 16 >> 16);
      return;
    }
    if ((h & 0xfff0) === 0xfad0 && (j & 0xf0f0) === 0xf040) {
      r[d] = usub16(this,r[n],r[j & 15]);
      return;
    }
    if ((h & 0xfff0) === 0xfaa0 && (j & 0xf0f0) === 0xf080) {
      r[d] = select(this,r[n],r[j & 15]);
      return;
    }
    if ((h & 0xff80) === 0xfa00 && (j & 0xf0f0) === 0xf000) { // shifts by register
      const result = this.shift(r[h & 15], h >>> 5 & 3, r[j & 15] & 255, true, !!(h & 16));
      r[j >>> 8 & 15] = result;
      if (h & 16) this.nz(result);
      return;
    }
    if ((h & 0xff70) === 0xf910) { // LDRSB
      wide.call(this, h & ~0x100, j);
      r[t] = r[t] << 24 >> 24;
      return;
    }
    if ((h & 0xff7f) === 0xf85f) { // LDR literal uses Align(PC,4)
      const value = this.read(((this.at + 4) & ~3) + ((h & 128) ? 1 : -1) * (j & 4095));
      if (t === 15) this.jump(value);
      else r[t] = value;
      return;
    }
    return wide.call(this, h, j);
  };
}

module.exports = { installPlusCpu };
