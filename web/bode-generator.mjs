// Physical limits of the DPOS350P sine generator. USB can narrow them.
// Work in integer millivolts including half a millivolt at odd Vpp values.
export const generatorLimits = { maxOffsetMv: 2500, maxVppMv: 5000 };

// CH1 normally measures GEN directly. A load can also reduce its voltage,
// so flag a consistent decade error without modifying readings or settings.
export function checkProbe(config, points) {
  if (config.source !== "usb" || !(config.vpp > 0)) return false;
  const first = points.find(p => !p.code && p.vpp1 > 0);
  if (!first) return false;
  const decade = Math.round(Math.log10(first.vpp1 / config.vpp));
  if (![1, 2].includes(Math.abs(decade))) return false;
  const expected = config.vpp * 10 ** decade;
  return points.every(p => p.code || (p.vpp1 >= expected * 0.7 && p.vpp1 <= expected * 1.3));
}

export function offsetLimit(mv, limits = generatorLimits) {
  return Math.min(limits.maxOffsetMv, 3000 - Math.ceil(mv / 2));
}

export function driveSettings(config, limits = generatorLimits) {
  if (config.external || config.source === "external") return { mv: 0, offsetMv: 0 };
  const exact = v => Number.isFinite(v) && Math.abs(v * 1000 - Math.round(v * 1000)) < 1e-8;
  const offset = config.offset === undefined ? 0 : config.offset;
  const mv = Math.round(config.vpp * 1000), offsetMv = Math.round(offset * 1000);
  if (!exact(config.vpp) || mv < 10 || mv > limits.maxVppMv) {
    throw new Error("Размах GEN от 0,010 до " + limits.maxVppMv / 1000 + " В с шагом 1 мВ.");
  }
  if (!exact(offset)) throw new Error("Смещение GEN задаётся с шагом 1 мВ.");
  if (offsetMv && !limits.maxOffsetMv) throw new Error("Смещение GEN недоступно. Задайте 0 В или проверьте поддержку DC на Plus T8.");
  const max = offsetLimit(mv, limits);
  if (Math.abs(offsetMv) > max) throw new Error("При этом размахе допустимо смещение GEN до ±" + max / 1000 + " В.");
  return { mv, offsetMv };
}
