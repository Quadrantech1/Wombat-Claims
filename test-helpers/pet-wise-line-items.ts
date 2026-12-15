import type { InvoiceLossLineItem } from '@pages/orca/loss/add-loss-items-page';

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

type JsonRecord = Record<string, unknown>;

function isRecord(value: unknown): value is JsonRecord {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function dateToTimestamp(value: unknown, description: string): number {
    if (typeof value !== 'string') {
        throw new Error(`${description} must be a date string.`);
    }

    const trimmed = value.trim();
    const isoMatch = trimmed.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    const usMatch = trimmed.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/);
    if (!isoMatch && !usMatch) {
        throw new Error(`${description} has an unsupported date format: "${trimmed}".`);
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
        throw new Error(`${description} is not a valid calendar date: "${trimmed}".`);
    }
    return timestamp;
}

export function parsePetLineItemGroups(value: unknown, description: string): PetLineItemGroup[] {
    if (!Array.isArray(value) || value.length === 0) {
        throw new Error(`${description} must contain at least one pet line-item group.`);
    }

    return value.map((group, groupIndex) => {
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

        const serviceDates = group.service_dates.map((serviceDate, dateIndex): PetServiceDate => {
            const dateLocation = `${groupLocation}.service_dates[${dateIndex}]`;
            if (
                !isRecord(serviceDate)
                || typeof serviceDate.clinic_name !== 'string'
                || serviceDate.clinic_name.trim() === ''
                || typeof serviceDate.clinic_address !== 'string'
                || serviceDate.clinic_address.trim() === ''
                || !Array.isArray(serviceDate.line_items)
            ) {
                throw new Error(`${dateLocation} must have clinic_name, clinic_address, and line_items.`);
            }

            const lineItems = serviceDate.line_items.map((item, itemIndex): InvoiceLossLineItem => {
                if (
                    !isRecord(item)
                    || typeof item.description !== 'string'
                    || item.description.trim() === ''
                    || (typeof item.quantity !== 'string' && typeof item.quantity !== 'number')
                    || String(item.quantity).trim() === ''
                    || (typeof item.allowed !== 'string' && typeof item.allowed !== 'number')
                    || String(item.allowed).trim() === ''
                ) {
                    throw new Error(
                        `${dateLocation}.line_items[${itemIndex}] must have description, quantity, and allowed amount.`
                    );
                }
                return {
                    description: item.description.trim(),
                    quantity: String(item.quantity).trim(),
                    allowed: String(item.allowed).trim()
                };
            });

            return {
                date: dateToTimestamp(serviceDate.service_date, `${dateLocation}.service_date`),
                clinicName: serviceDate.clinic_name.trim(),
                clinicAddress: serviceDate.clinic_address.trim(),
                lineItems
            };
        });

        const lineItemCount = serviceDates.reduce((total, serviceDate) => total + serviceDate.lineItems.length, 0);
        if (typeof group.line_item_count !== 'number' || group.line_item_count !== lineItemCount) {
            throw new Error(`${groupLocation}.line_item_count must match the service-date line item count.`);
        }

        return {
            petName: group.pet_name.trim(),
            sourceFile: group.source_file.trim(),
            serviceDates
        };
    });
}
