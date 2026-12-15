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
  if (!address || typeof address !== 'string') {
    return null;
  }

  // Remove extra whitespace and normalize
  const cleanAddress = address.trim();

  // Split by comma to get address parts
  const addressParts = cleanAddress.split(',').map(part => part.trim());

  if (addressParts.length < 2) {
    return null;
  }

  // The state is typically in the last or second-to-last part
  // Last part usually contains state and zip code
  const lastPart = addressParts[addressParts.length - 1];

  // Extract the first 2-letter uppercase portion that matches state codes
  const stateMatch = lastPart.match(/([A-Z]{2})/);
  if (stateMatch) {
    const extractedCode = stateMatch[1];
    if (isValidStateCode(extractedCode)) {
      return extractedCode;
    }
  }

  // Try to find state name or code in the last two parts
  for (let i = addressParts.length - 1; i >= Math.max(0, addressParts.length - 2); i--) {
    const part = addressParts[i].trim();

    // Check if it's a 2-letter state code
    if (part.length === 2 && isValidStateCode(part)) {
      return part;
    }

    // Check if it contains a state code followed by zip
    const codeWithZip = part.match(/^([A-Z]{2})\s+\d{5}/);
    if (codeWithZip && isValidStateCode(codeWithZip[1])) {
      return codeWithZip[1];
    }

    // Check if it's a full state name
    const stateCode = getStateCodeFromName(part);
    if (stateCode) {
      return stateCode;
    }
  }

  return null;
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
