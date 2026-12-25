type Decimal = { numerator: bigint; denominator: bigint };

function decimal(value: number | string | null | undefined): Decimal | null {
  if (value == null || (typeof value === 'number' && !Number.isFinite(value))) return null;
  const match = String(value).trim().match(/^([+-]?)(\d+)(?:\.(\d*))?(?:e([+-]?\d+))?$/i);
  if (!match) return null;
  const fraction = match[3] ?? '';
  const exponent = Number(match[4] ?? 0) - fraction.length;
  if (!Number.isSafeInteger(exponent) || Math.abs(exponent) > 350) return null;
  let numerator = BigInt(match[2] + fraction);
  let denominator = 1n;
  if (exponent >= 0) numerator *= 10n ** BigInt(exponent);
  else denominator = 10n ** BigInt(-exponent);
  if (match[1] === '-') numerator = -numerator;
  return { numerator, denominator };
}

/** Formata BTC com quatro casas, descartando as casas excedentes sem arredondar. */
export function formatBtc(value: number | string | null | undefined, divisor?: number): string {
  const input = decimal(value);
  if (!input) return '—';
  const rate = divisor === undefined ? { numerator: 1n, denominator: 1n } : decimal(divisor);
  if (!rate || rate.numerator <= 0n) return '—';
  const numerator = input.numerator * rate.denominator;
  const denominator = input.denominator * rate.numerator;
  const scaled = numerator * 10000n / denominator;
  if (scaled === 0n && numerator !== 0n) return numerator > 0n ? '<0,0001' : '>-0,0001';
  const absolute = scaled < 0n ? -scaled : scaled;
  const whole = String(absolute / 10000n).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  return `${scaled < 0n ? '-' : ''}${whole},${String(absolute % 10000n).padStart(4, '0')}`;
}
