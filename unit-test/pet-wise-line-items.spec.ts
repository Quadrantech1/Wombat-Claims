import { expect, test } from '@playwright/test';
import {
    alignSinglePetGroupWithPolicy,
    fillMissingClinicDetailsFromMetadata,
    parsePetLineItemGroups,
    type PetLineItemGroup
} from '@test-helpers/pet-wise-line-items';

test('filters line items with non-positive or non-finite allowed amounts', () => {
    const groups = parsePetLineItemGroups(
        [
            {
                pet_name: 'Boba',
                source_file: 'invoice.pdf',
                line_item_count: 6,
                service_dates: [
                    {
                        service_date: '03/17/2025',
                        clinic_name: 'Test Clinic',
                        clinic_address: '100 Main St, Austin, Texas 78701',
                        line_items: [
                            { description: 'Valid amount', quantity: '1', allowed: '12.50' },
                            { description: 'Null amount', quantity: '1', allowed: null },
                            { description: 'NaN amount', quantity: '1', allowed: 'NaN' },
                            { description: 'Zero amount', quantity: '1', allowed: '0.00' },
                            { description: 'Negative amount', quantity: '1', allowed: '-2.00' },
                            { description: 'Numeric NaN amount', quantity: '1', allowed: Number.NaN }
                        ]
                    }
                ]
            }
        ],
        'test data'
    );

    expect(groups[0].serviceDates[0].lineItems).toEqual([
        { description: 'Valid amount', quantity: '1', allowed: '12.50' }
    ]);
});

test('fails clearly when no line items have a positive finite allowed amount', () => {
    expect(() => parsePetLineItemGroups(
        [
            {
                pet_name: 'Boba',
                source_file: 'invoice.pdf',
                line_item_count: 1,
                service_dates: [
                    {
                        service_date: '03/17/2025',
                        clinic_name: 'Test Clinic',
                        clinic_address: '100 Main St, Austin, Texas 78701',
                        line_items: [
                            { description: 'Invalid amount', quantity: '1', allowed: 0 }
                        ]
                    }
                ]
            }
        ],
        'test data'
    )).toThrow('does not contain any line items with a valid service date and a finite, positive allowed amount');
});

test('accepts a pet-wise service date without a clinic address', () => {
    const groups = parsePetLineItemGroups(
        [
            {
                pet_name: 'Christmas',
                source_file: 'invoice.pdf',
                line_item_count: 1,
                service_dates: [
                    {
                        service_date: '12/18/2026',
                        clinic_name: 'Oradell Animal Hospital',
                        clinic_address: null,
                        line_items: [
                            { description: 'Consult', quantity: '1', allowed: '270.00' }
                        ]
                    }
                ]
            }
        ],
        'test data'
    );

    expect(groups[0].serviceDates[0].clinicAddress).toBe('');
});

test('uses the policy pet name when OCR mislabels a single-pet invoice', () => {
    const extractedGroup: PetLineItemGroup = {
        petName: 'Fecal Analysis',
        sourceFile: 'invoice.pdf',
        serviceDates: []
    };

    expect(alignSinglePetGroupWithPolicy([extractedGroup], ['Boba'])).toEqual([
        { ...extractedGroup, petName: 'Boba' }
    ]);
});

test('does not remap extracted names for multi-pet claims', () => {
    const extractedGroups: PetLineItemGroup[] = [
        { petName: 'OCR Pet One', sourceFile: 'invoice.pdf', serviceDates: [] },
        { petName: 'OCR Pet Two', sourceFile: 'invoice.pdf', serviceDates: [] }
    ];

    expect(alignSinglePetGroupWithPolicy(extractedGroups, ['Policy Pet One', 'Policy Pet Two']))
        .toBe(extractedGroups);
});

test('skips service dates without a valid date and keeps other dated items', () => {
    const groups = parsePetLineItemGroups(
        [
            {
                pet_name: 'Boba',
                source_file: 'invoice.pdf',
                line_item_count: 2,
                service_dates: [
                    {
                        service_date: null,
                        clinic_name: 'Test Clinic',
                        clinic_address: null,
                        line_items: [
                            { description: 'Undated item', quantity: '1', allowed: '15.00' }
                        ]
                    },
                    {
                        service_date: '03/17/2025',
                        clinic_name: 'Test Clinic',
                        clinic_address: null,
                        line_items: [
                            { description: 'Dated item', quantity: '1', allowed: '20.00' }
                        ]
                    }
                ]
            }
        ],
        'test data'
    );

    expect(groups[0].serviceDates).toHaveLength(1);
    expect(groups[0].serviceDates[0].lineItems).toEqual([
        { description: 'Dated item', quantity: '1', allowed: '20.00' }
    ]);
});

test('fills missing clinic fields from pet-matched metadata without overwriting existing values', () => {
    const groups = parsePetLineItemGroups(
        [
            {
                pet_name: 'Boba',
                source_file: 'invoice.pdf',
                line_item_count: 2,
                service_dates: [
                    {
                        service_date: '03/17/2025',
                        clinic_name: 'Pet-wise Clinic',
                        clinic_address: null,
                        line_items: [
                            { description: 'Exam', quantity: '1', allowed: '20.00' }
                        ]
                    },
                    {
                        service_date: '03/18/2025',
                        clinic_name: null,
                        clinic_address: null,
                        line_items: [
                            { description: 'Lab', quantity: '1', allowed: '30.00' }
                        ]
                    }
                ]
            }
        ],
        'test data'
    );

    const enriched = fillMissingClinicDetailsFromMetadata(groups, [
        {
            source_file: 'other-invoice.pdf',
            pet_names: ['Boba'],
            clinic_name: 'Wrong File Clinic',
            clinic_address: '1 Wrong St, Austin, Texas 78701'
        },
        {
            source_file: 'invoice.pdf',
            pet_names: ['Another Pet'],
            clinic_name: 'Other Pet Clinic',
            clinic_address: '2 Other St, Austin, Texas 78702'
        },
        {
            source_file: 'invoice.pdf',
            pet_names: ['Boba'],
            clinic_name: 'Metadata Clinic',
            clinic_address: '3 Metadata St, Austin, Texas 78703'
        }
    ]);

    expect(enriched[0].serviceDates.map(serviceDate => ({
        clinicName: serviceDate.clinicName,
        clinicAddress: serviceDate.clinicAddress
    }))).toEqual([
        {
            clinicName: 'Pet-wise Clinic',
            clinicAddress: '3 Metadata St, Austin, Texas 78703'
        },
        {
            clinicName: 'Metadata Clinic',
            clinicAddress: '3 Metadata St, Austin, Texas 78703'
        }
    ]);
});
