export const US_STATE_CODES: Record<string, string> = {
  AL: 'Alabama',
  AK: 'Alaska',
  AZ: 'Arizona',
  AR: 'Arkansas',
  CA: 'California',
  CO: 'Colorado',
  CT: 'Connecticut',
  DE: 'Delaware',
  FL: 'Florida',
  GA: 'Georgia',
  HI: 'Hawaii',
  ID: 'Idaho',
  IL: 'Illinois',
  IN: 'Indiana',
  IA: 'Iowa',
  KS: 'Kansas',
  KY: 'Kentucky',
  LA: 'Louisiana',
  ME: 'Maine',
  MD: 'Maryland',
  MA: 'Massachusetts',
  MI: 'Michigan',
  MN: 'Minnesota',
  MS: 'Mississippi',
  MO: 'Missouri',
  MT: 'Montana',
  NE: 'Nebraska',
  NV: 'Nevada',
  NH: 'New Hampshire',
  NJ: 'New Jersey',
  NM: 'New Mexico',
  NY: 'New York',
  NC: 'North Carolina',
  ND: 'North Dakota',
  OH: 'Ohio',
  OK: 'Oklahoma',
  OR: 'Oregon',
  PA: 'Pennsylvania',
  RI: 'Rhode Island',
  SC: 'South Carolina',
  SD: 'South Dakota',
  TN: 'Tennessee',
  TX: 'Texas',
  UT: 'Utah',
  VT: 'Vermont',
  VA: 'Virginia',
  WA: 'Washington',
  WV: 'West Virginia',
  WI: 'Wisconsin',
  WY: 'Wyoming',
  DC: 'District of Columbia',
};

/**
 * Returns the full US state name for a given 2-letter state code
 * @param stateCode - 2-letter state code (e.g., 'CA', 'TX', 'NY')
 * @returns The full state name, or null if the code is not found
 */
export function getStateNameFromCode(stateCode: string): string  {
  const upperCode = stateCode.toUpperCase();
  return US_STATE_CODES[upperCode] || '';
}

/**
 * Returns the full US state name for a given 2-letter state code
 * Throws an error if the code is not found
 * @param stateCode - 2-letter state code (e.g., 'CA', 'TX', 'NY')
 * @returns The full state name
 * @throws Error if the state code is not found
 */
export function getStateNameFromCodeOrThrow(stateCode: string): string {
  const stateName = getStateNameFromCode(stateCode);
  if (!stateName) {
    throw new Error(`Invalid state code: ${stateCode}`);
  }
  return stateName;
}

/**
 * Returns the 2-letter state code for a given full state name
 * @param stateName - Full state name (e.g., 'California', 'Texas')
 * @returns The 2-letter state code, or null if the name is not found
 */
export function getStateCodeFromName(stateName: string): string | null {
  const normalizedName = stateName.trim().toUpperCase();
  for (const [code, name] of Object.entries(US_STATE_CODES)) {
    if (name.toUpperCase() === normalizedName) {
      return code;
    }
  }
  return null;
}

/**
 * Returns all available US state codes
 * @returns Array of all 2-letter state codes
 */
export function getAllStateCodes(): string[] {
  return Object.keys(US_STATE_CODES);
}

/**
 * Returns all available US state names
 * @returns Array of all state names
 */
export function getAllStateNames(): string[] {
  return Object.values(US_STATE_CODES);
}

/**
 * Returns an array of state code and name tuples
 * @returns Array of [code, name] tuples
 */
export function getAllStates(): Array<[string, string]> {
  return Object.entries(US_STATE_CODES);
}

/**
 * Checks if a given state code is valid
 * @param stateCode - 2-letter state code to validate
 * @returns true if the code is valid, false otherwise
 */
export function isValidStateCode(stateCode: string): boolean {
  return getStateNameFromCode(stateCode) !== null;
}

/**
 * Extracts the 2-letter state code from a clinic address string
 * Supports common address formats like:
 * - "7775 East Main Street, Reynoldsburg, OH 43068"
 * - "123 Main St, City, California 90210"
 * - "456 Oak Ave, Springfield, IL"
 * @param address - Full clinic address string
 * @returns The 2-letter state code, or null if unable to extract
 */
export function getStateCodeFromAddress(address: string): string | null {
  address=address.replace("MaryLand","MD")
  if (!address || typeof address !== 'string') {
    return null;
  }

  const addressParts = address.trim().split(',').map(part => part.trim());

  if (addressParts.length < 2) {
    return null;
  }

  const stateParts = addressParts.slice(-2).reverse();
  for (const part of stateParts) {
    const withoutZip = part.replace(/\s+\d{5}(?:-\d{4})?$/, '').trim();
    const codeMatch = withoutZip.match(/(?:^|\s)([A-Z]{2})$/i);
    if (codeMatch && isValidStateCode(codeMatch[1])) {
      return codeMatch[1].toUpperCase();
    }

    const exactStateCode = getStateCodeFromName(withoutZip);
    if (exactStateCode) {
      return exactStateCode;
    }

    const stateNameMatch = Object.entries(US_STATE_CODES)
      .sort(([, left], [, right]) => right.length - left.length)
      .find(([, name]) => withoutZip.toLowerCase().endsWith(` ${name.toLowerCase()}`));
    if (stateNameMatch) {
      return stateNameMatch[0];
    }
  }

  return null;
}

export function getZipCodeFromAddress(address: string): string | null {
  const zipCodes = address.match(/\b\d{5}(?:-\d{4})?\b/g);
  const zipCode = zipCodes?.[zipCodes.length - 1];
  return zipCode?.slice(0, 5) ?? null;
}

/**
 * Extracts the 2-letter state code from a clinic address
 * Throws an error if unable to extract the state
 * @param address - Full clinic address string
 * @returns The 2-letter state code
 * @throws Error if unable to extract state code from address
 */
export function getStateCodeFromAddressOrThrow(address: string): string {
  const stateCode = getStateCodeFromAddress(address);
  if (!stateCode) {
    throw new Error(`Unable to extract state code from address: ${address}`);
  }
  return stateCode;
}
