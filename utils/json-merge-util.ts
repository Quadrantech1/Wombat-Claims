import * as fs from 'fs';
import * as path from 'path';

/**
 * Combines all_extracted_metadata.json and pet_wise_line_items.json
 * Adds pet_wise_line_items data as "pets" field at the end of metadata
 * @param dirPath - Path to the directory containing the JSON files
 * @param outputFileName - Optional custom output filename (default: "combined-output.json")
 * @returns The full path to the combined JSON file
 */
export function combineClaimJsonFiles(
  dirPath: string,
  outputFileName: string = 'combined-output.json'
): string {
  if (!fs.existsSync(dirPath)) {
    throw new Error(`Directory does not exist: ${dirPath}`);
  }

  const metadataFile = path.join(dirPath, 'all_extracted_metadata.json');
  const lineItemsFile = path.join(dirPath, 'pet_wise_line_items.json');

  if (!fs.existsSync(metadataFile)) {
    throw new Error(`File not found: all_extracted_metadata.json in ${dirPath}`);
  }

  if (!fs.existsSync(lineItemsFile)) {
    throw new Error(`File not found: pet_wise_line_items.json in ${dirPath}`);
  }

  // Read both JSON files
  const metadataContent = fs.readFileSync(metadataFile, 'utf-8');
  const lineItemsContent = fs.readFileSync(lineItemsFile, 'utf-8');

  const metadata = JSON.parse(metadataContent);
  const lineItems = JSON.parse(lineItemsContent);

  // Add lineItems as "pets" field to metadata
  const combined = {
    ...metadata,
    pets: lineItems,
  };

  // Write the combined output
  const outputPath = path.join(dirPath, outputFileName);
  fs.writeFileSync(outputPath, JSON.stringify(combined, null, 2));

  return outputPath;
}

