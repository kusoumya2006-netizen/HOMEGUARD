/**
 * Pure TypeScript offline ISO/IEC 18004 QR Code encoder (Byte mode, EC Level M, Versions 1–10).
 * Keeps provisioning URIs strictly inside the local browser without external image or API calls.
 */

export interface QrMatrix {
  size: number;
  modules: boolean[][];
}

// Capacity in bytes and block layout for Versions 1..10 at EC Level M (ISO/IEC 18004 Table 7 & 9).
// Tuple: [totalDataCodewords, ecPerBlock, g1Blocks, g1Data, g2Blocks, g2Data]
const VERSION_M_SPECS: ReadonlyArray<[number, number, number, number, number, number]> = [
  [0, 0, 0, 0, 0, 0], // placeholder 0
  [16, 10, 1, 16, 0, 0], // v1 (21x21, max 14 bytes)
  [28, 16, 1, 28, 0, 0], // v2 (25x25, max 26 bytes)
  [44, 26, 1, 44, 0, 0], // v3 (29x29, max 42 bytes)
  [64, 18, 2, 32, 0, 0], // v4 (33x33, max 62 bytes)
  [86, 24, 2, 43, 0, 0], // v5 (37x37, max 84 bytes)
  [108, 16, 4, 27, 0, 0], // v6 (41x41, max 106 bytes)
  [124, 18, 4, 31, 0, 0], // v7 (45x45, max 122 bytes)
  [154, 22, 2, 38, 2, 39], // v8 (49x49, max 152 bytes)
  [182, 22, 3, 36, 2, 37], // v9 (53x53, max 180 bytes)
  [216, 26, 4, 43, 1, 44], // v10 (57x57, max 213 bytes)
];

const ALIGNMENT_POSITIONS: ReadonlyArray<ReadonlyArray<number>> = [
  [],
  [],
  [6, 18],
  [6, 22],
  [6, 26],
  [6, 30],
  [6, 34],
  [6, 22, 38],
  [6, 24, 42],
  [6, 26, 46],
  [6, 28, 50],
];

function gfMultiply(a: number, b: number): number {
  let res = 0;
  let x = a;
  let y = b;
  for (let i = 0; i < 8; i++) {
    if ((y & 1) !== 0) {
      res ^= x;
    }
    const carry = x & 0x80;
    x = (x << 1) & 0xff;
    if (carry !== 0) {
      x ^= 0x11d;
    }
    y >>= 1;
  }
  return res;
}

function buildRsDivisor(ecCount: number): Uint8Array {
  let poly = new Uint8Array([1]);
  let root = 1;
  for (let i = 0; i < ecCount; i++) {
    const next = new Uint8Array(poly.length + 1);
    for (let j = 0; j < poly.length; j++) {
      next[j] ^= poly[j]!;
      next[j + 1] ^= gfMultiply(poly[j]!, root);
    }
    poly = next;
    root = gfMultiply(root, 2);
  }
  return poly;
}

function computeRsRemainder(data: Uint8Array, ecCount: number): Uint8Array {
  const divisor = buildRsDivisor(ecCount);
  const buffer = new Uint8Array(data.length + ecCount);
  buffer.set(data, 0);
  for (let i = 0; i < data.length; i++) {
    const factor = buffer[i]!;
    if (factor === 0) {
      continue;
    }
    for (let j = 0; j < divisor.length; j++) {
      buffer[i + j] ^= gfMultiply(divisor[j]!, factor);
    }
  }
  return buffer.slice(data.length);
}

function selectVersion(byteLength: number): number {
  for (let v = 1; v < VERSION_M_SPECS.length; v++) {
    const headerBytes = v <= 9 ? 2 : 3;
    const totalDataCap = VERSION_M_SPECS[v]![0];
    if (byteLength + headerBytes <= totalDataCap) {
      return v;
    }
  }
  throw new Error("Input exceeds supported QR payload length");
}

function encodeDataCodewords(bytes: Uint8Array, version: number): Uint8Array {
  const totalData = VERSION_M_SPECS[version]![0];
  const bits: number[] = [];
  const pushBits = (val: number, len: number) => {
    for (let i = len - 1; i >= 0; i--) {
      bits.push((val >>> i) & 1);
    }
  };

  // Byte mode indicator 0100 + char count (8 bits for v1..9, 16 bits for v10)
  pushBits(0b0100, 4);
  pushBits(bytes.length, version <= 9 ? 8 : 16);
  for (const b of bytes) {
    pushBits(b, 8);
  }

  const totalBits = totalData * 8;
  const terminatorLen = Math.min(4, totalBits - bits.length);
  pushBits(0, terminatorLen);
  while (bits.length % 8 !== 0) {
    bits.push(0);
  }

  const out = new Uint8Array(totalData);
  for (let i = 0; i < bits.length / 8; i++) {
    let byteVal = 0;
    for (let bit = 0; bit < 8; bit++) {
      byteVal = (byteVal << 1) | bits[i * 8 + bit]!;
    }
    out[i] = byteVal;
  }

  let padToggle = 0;
  for (let i = bits.length / 8; i < totalData; i++) {
    out[i] = padToggle === 0 ? 0xec : 0x11;
    padToggle ^= 1;
  }
  return out;
}

function interleaveCodewords(data: Uint8Array, version: number): Uint8Array {
  const [, ecPerBlock, g1Blocks, g1Data, g2Blocks, g2Data] = VERSION_M_SPECS[version]!;
  const blocks: Uint8Array[] = [];
  const ecBlocks: Uint8Array[] = [];
  let offset = 0;

  for (let b = 0; b < g1Blocks; b++) {
    const slice = data.slice(offset, offset + g1Data);
    offset += g1Data;
    blocks.push(slice);
    ecBlocks.push(computeRsRemainder(slice, ecPerBlock));
  }
  for (let b = 0; b < g2Blocks; b++) {
    const slice = data.slice(offset, offset + g2Data);
    offset += g2Data;
    blocks.push(slice);
    ecBlocks.push(computeRsRemainder(slice, ecPerBlock));
  }

  const maxDataLen = Math.max(g1Data, g2Data);
  const result: number[] = [];
  for (let i = 0; i < maxDataLen; i++) {
    for (const blk of blocks) {
      if (i < blk.length) {
        result.push(blk[i]!);
      }
    }
  }
  for (let i = 0; i < ecPerBlock; i++) {
    for (const ecBlk of ecBlocks) {
      result.push(ecBlk[i]!);
    }
  }
  return new Uint8Array(result);
}

function computeFormatBits(maskIndex: number): number {
  // EC Level M = 00 -> 5 data bits = maskIndex
  const data = maskIndex;
  let rem = data << 10;
  const gen = 0x537;
  for (let i = 14; i >= 10; i--) {
    if ((rem & (1 << i)) !== 0) {
      rem ^= gen << (i - 10);
    }
  }
  return ((data << 10) | rem) ^ 0x5412;
}

function computeVersionBits(version: number): number {
  let rem = version << 12;
  const gen = 0x1f25;
  for (let i = 17; i >= 12; i--) {
    if ((rem & (1 << i)) !== 0) {
      rem ^= gen << (i - 12);
    }
  }
  return (version << 12) | rem;
}

function maskMatches(maskIndex: number, r: number, c: number): boolean {
  switch (maskIndex) {
    case 0:
      return (r + c) % 2 === 0;
    case 1:
      return r % 2 === 0;
    case 2:
      return c % 3 === 0;
    case 3:
      return (r + c) % 3 === 0;
    case 4:
      return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
    case 5:
      return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6:
      return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
    case 7:
    default:
      return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
  }
}

function penaltyScore(modules: boolean[][]): number {
  const n = modules.length;
  let score = 0;

  // Rule 1: 5+ consecutive same-color modules in row or column
  for (let r = 0; r < n; r++) {
    let runColor = modules[r]![0]!;
    let runLen = 1;
    for (let c = 1; c < n; c++) {
      if (modules[r]![c]! === runColor) {
        runLen += 1;
      } else {
        if (runLen >= 5) score += 3 + (runLen - 5);
        runColor = modules[r]![c]!;
        runLen = 1;
      }
    }
    if (runLen >= 5) score += 3 + (runLen - 5);
  }
  for (let c = 0; c < n; c++) {
    let runColor = modules[0]![c]!;
    let runLen = 1;
    for (let r = 1; r < n; r++) {
      if (modules[r]![c]! === runColor) {
        runLen += 1;
      } else {
        if (runLen >= 5) score += 3 + (runLen - 5);
        runColor = modules[r]![c]!;
        runLen = 1;
      }
    }
    if (runLen >= 5) score += 3 + (runLen - 5);
  }

  // Rule 2: 2x2 same-color blocks
  for (let r = 0; r < n - 1; r++) {
    for (let c = 0; c < n - 1; c++) {
      const m = modules[r]![c]!;
      if (
        m === modules[r]![c + 1]! &&
        m === modules[r + 1]![c]! &&
        m === modules[r + 1]![c + 1]!
      ) {
        score += 3;
      }
    }
  }

  // Rule 4: dark ratio balance around 50%
  let dark = 0;
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      if (modules[r]![c]!) dark += 1;
    }
  }
  const pct = (dark * 100) / (n * n);
  score += Math.floor(Math.abs(pct - 50) / 5) * 10;
  return score;
}

export function encodeQrMatrix(text: string): QrMatrix {
  const bytes = new TextEncoder().encode(text);
  const version = selectVersion(bytes.length);
  const size = version * 4 + 17;
  const codewords = interleaveCodewords(encodeDataCodewords(bytes, version), version);

  const isFunction = Array.from({ length: size }, () => Array<boolean>(size).fill(false));
  const baseModules = Array.from({ length: size }, () => Array<boolean>(size).fill(false));

  const setFunc = (r: number, c: number, dark: boolean) => {
    if (r >= 0 && r < size && c >= 0 && c < size) {
      baseModules[r]![c] = dark;
      isFunction[r]![c] = true;
    }
  };

  const drawFinder = (top: number, left: number) => {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) {
        const inBounds = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
        const dark =
          inBounds &&
          (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
        setFunc(top + dr, left + dc, dark);
      }
    }
  };

  drawFinder(0, 0);
  drawFinder(0, size - 7);
  drawFinder(size - 7, 0);

  // Alignment patterns
  const alignCoords = ALIGNMENT_POSITIONS[version]!;
  for (const ar of alignCoords) {
    for (const ac of alignCoords) {
      if (
        (ar <= 8 && ac <= 8) ||
        (ar <= 8 && ac >= size - 9) ||
        (ar >= size - 9 && ac <= 8)
      ) {
        continue;
      }
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          const dark = Math.abs(dr) === 2 || Math.abs(dc) === 2 || (dr === 0 && dc === 0);
          setFunc(ar + dr, ac + dc, dark);
        }
      }
    }
  }

  // Timing patterns
  for (let i = 8; i < size - 8; i++) {
    setFunc(6, i, i % 2 === 0);
    setFunc(i, 6, i % 2 === 0);
  }

  // Dark module + format reservation
  setFunc(size - 8, 8, true);
  for (let i = 0; i < 9; i++) {
    if (i !== 6) {
      isFunction[8]![i] = true;
      isFunction[i]![8] = true;
    }
  }
  for (let i = 0; i < 8; i++) {
    isFunction[8]![size - 1 - i] = true;
    if (i < 7) {
      isFunction[size - 1 - i]![8] = true;
    }
  }

  // Version info blocks for v7..10
  if (version >= 7) {
    const vBits = computeVersionBits(version);
    for (let i = 0; i < 18; i++) {
      const dark = ((vBits >>> i) & 1) !== 0;
      const a = Math.floor(i / 3);
      const b = size - 11 + (i % 3);
      setFunc(a, b, dark);
      setFunc(b, a, dark);
    }
  }

  // Zigzag placement of data + EC bits
  let bitIdx = 0;
  const totalPayloadBits = codewords.length * 8;
  for (let right = size - 1; right >= 1; right -= 2) {
    const col = right === 6 ? 5 : right;
    if (right === 6) {
      right = 5;
    }
    const upward = ((size - 1 - col) & 2) === 0;
    for (let step = 0; step < size; step++) {
      const r = upward ? size - 1 - step : step;
      for (let dc = 0; dc < 2; dc++) {
        const c = col - dc;
        if (isFunction[r]![c]!) {
          continue;
        }
        let dark = false;
        if (bitIdx < totalPayloadBits) {
          const byteVal = codewords[bitIdx >>> 3]!;
          dark = ((byteVal >>> (7 - (bitIdx & 7))) & 1) !== 0;
          bitIdx += 1;
        }
        baseModules[r]![c] = dark;
      }
    }
  }

  // Evaluate masks 0..7 and select lowest penalty
  let bestModules = baseModules;
  let bestScore = Number.POSITIVE_INFINITY;
  for (let maskIdx = 0; maskIdx < 8; maskIdx++) {
    const candidate = baseModules.map((row, r) =>
      row.map((cell, c) => (isFunction[r]![c]! ? cell : maskMatches(maskIdx, r, c) ? !cell : cell)),
    );
    const fmt = computeFormatBits(maskIdx);
    for (let i = 0; i < 15; i++) {
      const bit = ((fmt >>> i) & 1) !== 0;
      if (i < 6) candidate[8]![i] = bit;
      else if (i < 8) candidate[8]![i + 1] = bit;
      else candidate[8]![size - 15 + i] = bit;

      if (i < 8) candidate[size - 1 - i]![8] = bit;
      else if (i < 9) candidate[7]![8] = bit;
      else candidate[14 - i]![8] = bit;
    }
    const s = penaltyScore(candidate);
    if (s < bestScore) {
      bestScore = s;
      bestModules = candidate;
    }
  }

  return { size, modules: bestModules };
}

export function buildQrSvgPath(matrix: QrMatrix): string {
  const parts: string[] = [];
  for (let r = 0; r < matrix.size; r++) {
    for (let c = 0; c < matrix.size; c++) {
      if (matrix.modules[r]![c]!) {
        parts.push(`M${c},${r}h1v1h-1z`);
      }
    }
  }
  return parts.join("");
}
