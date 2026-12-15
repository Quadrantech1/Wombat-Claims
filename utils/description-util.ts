import { logger } from "./logger-util";

/**
 * Returns empty string if description contains ignored keywords (consultation, idexx, etc.)
 * Removes special characters from the description
 * Otherwise returns the cleaned description
 * @param description - The description text to check
 * @returns Empty string if matches ignored keywords, otherwise the description without special characters
 */
export function getCleanDescription(description: string ): string {
  if (!description) {
    return '';
  }

  const ignoredKeywords = [ 'consult', 'Idexx', 'exam', 'examination', 'visit','imaging','Radiology','Biohazard','Nursing','General Chemistry','Aerobic',
    'venous','Plasmalyte','Maropitant', 'Owner','Invoice','Internal','Renal','ICU monitoring','FLUID Single','Venoset','Assessment'
  ];
  const replaceKeywords = ['Consultation', 'Tablets','100mg','One Body Part','FASTPOCUS', 'scan', 'Level I','ICU','I.V.','Admit Fee',
    '50 mgml Inj per ml', 'Vetmedin 10mg tablet BV', 'Admit Fee', 'Complete', 'Recheck within 6 months Dr' , 'per 12 hours', 'disposal','Abdomen',
    'Medical Assessment','1 Site Cytology',' impression cytac','CanineFeline cbc','pcvts','VSC vua', 'POCUS', 'Addon ','Testing aerobic vscadd',
    'single','placement','Zofran injectable 2mgml ml','Protonix injectable 4mgml ml','Reglan injectable 5mgml ml','Baytril injectable 227mgml ml',
    'dispensed per liter','each','Inhouse','15mg tablet','per 12 hour','Zofran 8mg tablet', 'Baytril 136mg tablet','Chem 18 VMRS IVLS','Chem Electrolyte Panel Lyte 4 IVLS'
  ];
  let lowerDescription = description.replace(/[^a-zA-Z0-9\s]/g, '').trim();

  // Replace multiple spaces with single space
  lowerDescription = lowerDescription.replace(/\s+/g, ' ');

  //  lowerDescription = lowerDescription.toLowerCase();

  for(const keyword of replaceKeywords) {
    if (lowerDescription.includes(keyword)) {
      lowerDescription = lowerDescription.replace(keyword, '').trim();
    }
  }

  lowerDescription = lowerDescription.replace('Exam Emergency', 'Emergency Exam');
  lowerDescription = lowerDescription.replace('PCVTS', 'PCV/TS');

  for (const keyword of ignoredKeywords) {
    if (lowerDescription.includes(keyword)) {
      return '';
    }
  }
  logger.info('Cleaned description:', lowerDescription);
  
  // Capitalize first character of each word
  const capitalizedDescription = lowerDescription
    .split(' ')
    .map(word => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
  
  return capitalizedDescription;
}

