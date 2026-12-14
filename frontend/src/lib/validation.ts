export function positiveWholeNumber(value: string): number | null {
  if (!/^[0-9]+$/.test(value.trim())) return null;
  const amount = Number(value.trim());
  return Number.isSafeInteger(amount) && amount > 0 ? amount : null;
}
