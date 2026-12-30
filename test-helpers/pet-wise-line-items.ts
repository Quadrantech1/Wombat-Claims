import type { InvoiceLossLineItem } from '@pages/orca/loss/add-loss-items-page';
import { logger } from '@utils/logger-util';

export type PetServiceDate = {
    date: number;
    clinicName: string;
    clinicAddress: string;
    lineItems: InvoiceLossLineItem[];
};

export type PetLineItemGroup = {
    petName: string;
    sourceFile: string;
    serviceDates: PetServiceDate[];
};

export function alignSinglePetGroupWithPolicy(
    groups: PetLineItemGroup[],
    policyPetNames: string[]
): PetLineItemGroup[] {
    if (groups.length !== 1 || policyPetNames.length !== 1) {
        return groups;
    }

    const extractedPet = groups[0];
    const policyPetName = policyPetNames[0].trim();
    if (!policyPetName) {
        throw new Error('Policy pet name must not be empty.');
    }
    if (extractedPet.petName !== policyPetName) {
        logger.warning(
            `Using policy pet name "${policyPetName}" instead of OCR-extracted label "${extractedPet.petName}" for the single-pet claim.`
        );
        return [{ ...extractedPet, petName: policyPetName }];
    }

    return groups;
}

type JsonRecord = Record<string, unknown>;

function isRecord(value: unknown): value is JsonRecord {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function fillMissingClinicDetailsFromMetadata(
    groups: PetLineItemGroup[],
    metadataDocuments: unknown[]
): PetLineItemGroup[] {
    return groups.map(group => {
        const fileMetadata = metadataDocuments.filter(
            (document): document is JsonRecord =>
                isRecord(document) && document.source_file === group.sourceFile
        );
        const petKey = group.petName.trim().toLowerCase();
        const petMetadata = fileMetadata.filter(document => {
            const names = Array.isArray(document.pet_names)
                ? document.pet_names
                : typeof document.pet_names === 'string'
                    ? [document.pet_names]
                    : [];
            return names.some(
                name => typeof name === 'string' && name.trim().toLowerCase() === petKey
            );
        });
        const candidates = petMetadata.length > 0 ? petMetadata : fileMetadata;
        const metadataClinicName = candidates.find(
            document => typeof document.clinic_name === 'string' && document.clinic_name.trim()
        )?.clinic_name;
        const metadataClinicAddress = candidates.find(
            document => typeof document.clinic_address === 'string' && document.clinic_address.trim()
        )?.clinic_address;
        let filledClinicDetails = false;

        const serviceDates = group.serviceDates.map(serviceDate => {
            const clinicName = serviceDate.clinicName.trim()
                ? serviceDate.clinicName
                : typeof metadataClinicName === 'string'
                    ? metadataClinicName.trim()
                    : '';
            const clinicAddress = serviceDate.clinicAddress.trim()
                ? serviceDate.clinicAddress
                : typeof metadataClinicAddress === 'string'
                    ? metadataClinicAddress.trim()
                    : '';
            filledClinicDetails ||= clinicName !== serviceDate.clinicName
                || clinicAddress !== serviceDate.clinicAddress;

            return { ...serviceDate, clinicName, clinicAddress };
        });

        if (filledClinicDetails) {
            logger.info('Filled missing pet-wise clinic details from matching document metadata.');
        }

        return { ...group, serviceDates };
    });
}

function positiveAllowedAmount(value: unknown): string | undefined {
    if (typeof value !== 'string' && typeof value !== 'number') {
        return undefined;
    }

    const amount = String(value).trim();
    const numericAmount = Number(amount.replace(/[$,\s]/g, ''));
    return Number.isFinite(numericAmount) && numericAmount > 0 ? amount : undefined;
}

function tryDateToTimestamp(value: unknown): number | undefined {
    if (typeof value !== 'string') {
        return undefined;
    }

    const trimmed = value.trim();
    if (!trimmed) {
        return undefined;
    }

    const isoMatch = trimmed.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    const usMatch = trimmed.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/);
    if (!isoMatch && !usMatch) {
        return undefined;
    }

    const shortYear = !isoMatch && Number(usMatch?.[3]) < 100;
    const year = isoMatch
        ? Number(isoMatch[1])
        : Number(usMatch?.[3]) + (shortYear ? 2000 : 0);
    const month = Number(isoMatch ? isoMatch[2] : usMatch?.[1]);
    const day = Number(isoMatch ? isoMatch[3] : usMatch?.[2]);
    const timestamp = Date.UTC(year, month - 1, day);
    const date = new Date(timestamp);
    if (
        date.getUTCFullYear() !== year
        || date.getUTCMonth() !== month - 1
        || date.getUTCDate() !== day
    ) {
        return undefined;
    }
    return timestamp;
}

export function parsePetLineItemGroups(value: unknown, description: string): PetLineItemGroup[] {
    if (!Array.isArray(value) || value.length === 0) {
        throw new Error(`${description} must contain at least one pet line-item group.`);
    }

    const groups = value.map((group, groupIndex) => {
        const groupLocation = `${description} entry ${groupIndex}`;
        if (
            !isRecord(group)
            || typeof group.pet_name !== 'string'
            || group.pet_name.trim() === ''
            || typeof group.source_file !== 'string'
            || group.source_file.trim() === ''
            || !Array.isArray(group.service_dates)
            || group.service_dates.length === 0
        ) {
            throw new Error(`${groupLocation} must have pet_name, source_file, and service_dates.`);
        }

        let sourceLineItemCount = 0;
        const serviceDates = group.service_dates.flatMap((serviceDate, dateIndex): PetServiceDate[] => {
            const dateLocation = `${groupLocation}.service_dates[${dateIndex}]`;
            if (
                !isRecord(serviceDate)
                || (serviceDate.clinic_name != null && typeof serviceDate.clinic_name !== 'string')
                || (serviceDate.clinic_address != null && typeof serviceDate.clinic_address !== 'string')
                || !Array.isArray(serviceDate.line_items)
            ) {
                throw new Error(`${dateLocation} must have a service date and line_items; clinic details are optional.`);
            }

            sourceLineItemCount += serviceDate.line_items.length;
            const date = tryDateToTimestamp(serviceDate.service_date);
            if (date === undefined) {
                logger.warning(`${dateLocation} skipped because it has no valid service date.`);
                return [];
            }

            const lineItems = serviceDate.line_items.flatMap((item, itemIndex): InvoiceLossLineItem[] => {
                if (!isRecord(item)) {
                    throw new Error(
                        `${dateLocation}.line_items[${itemIndex}] must be an object.`
                    );
                }
                const allowed = positiveAllowedAmount(item.allowed);
                if (allowed === undefined) {
                    logger.warning(
                        `${dateLocation}.line_items[${itemIndex}] skipped because its allowed amount is not finite and positive.`
                    );
                    return [];
                }
                if (
                    typeof item.description !== 'string'
                    || item.description.trim() === ''
                    || (typeof item.quantity !== 'string' && typeof item.quantity !== 'number')
                    || String(item.quantity).trim() === ''
                ) {
                    throw new Error(
                        `${dateLocation}.line_items[${itemIndex}] must have description and quantity.`
                    );
                }
                return [{
                    description: item.description.trim(),
                    quantity: String(item.quantity).trim(),
                    allowed
                }];
            });

            return [{
                date,
                clinicName: typeof serviceDate.clinic_name === 'string' ? serviceDate.clinic_name.trim() : '',
                clinicAddress: typeof serviceDate.clinic_address === 'string'
                    ? serviceDate.clinic_address.trim()
                    : '',
                lineItems
            }];
        });

        if (typeof group.line_item_count !== 'number' || group.line_item_count !== sourceLineItemCount) {
            throw new Error(`${groupLocation}.line_item_count must match the extracted service-date line item count.`);
        }

        return {
            petName: group.pet_name.trim(),
            sourceFile: group.source_file.trim(),
            serviceDates
        };
    });

    const validLineItemCount = groups.reduce(
        (total, group) => total + group.serviceDates.reduce(
            (dateTotal, serviceDate) => dateTotal + serviceDate.lineItems.length,
            0
        ),
        0
    );
    if (validLineItemCount === 0) {
        throw new Error(`${description} does not contain any line items with a valid service date and a finite, positive allowed amount.`);
    }

    return groups;
}
