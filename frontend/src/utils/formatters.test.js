import { describe, expect, it } from 'vitest';
import { formatInr } from './formatters';

describe('formatInr', () => {
  it('groups rupees the Indian way', () => {
    expect(formatInr(480)).toBe('₹480');
    expect(formatInr(1500000)).toBe('₹15,00,000');
  });
  it('uses lakh and crore when compact', () => {
    expect(formatInr(1200000, true)).toBe('₹12.00 lakh');
    expect(formatInr(807321600, true)).toBe('₹80.73 Cr');
    expect(formatInr(9999000, true)).toBe('₹1.00 Cr');
    expect(formatInr(9000, true)).toBe('₹9,000');
  });
  it('never shows a missing price as zero', () => {
    expect(formatInr(null)).toBe('Enterprise Quote');
    expect(formatInr(undefined, true)).toBe('Enterprise Quote');
  });
});
