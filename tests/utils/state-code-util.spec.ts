import { expect, test } from '@playwright/test';
import { getStateCodeFromAddress, getZipCodeFromAddress } from '@utils/state-code-util';

test('extracts a state name from a city/state/ZIP address', () => {
    expect(getStateCodeFromAddress('3435 Marvin D Love Freeway, Dallas Texas 75224')).toBe('TX');
});

test('extracts the ZIP instead of a five-digit street number', () => {
    expect(getZipCodeFromAddress('11101 Roberson Rd, Winter Garden, FL 34787')).toBe('34787');
});
