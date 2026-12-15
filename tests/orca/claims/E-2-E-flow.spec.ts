import { PetEndpoints } from '@api-setup/endpoints/pet-endpoints';
import { config } from '@config/env-config';
import { expect, test } from '@fixtures/api-fixtures';
import { type PetLineItemGroup, type PetServiceDate, parsePetLineItemGroups } from '@test-helpers/pet-wise-line-items';
import { TabClaimOptions } from '@pages/orca/claim/tabs-claim-detail-section';
import { OrcaScreenManager } from '@pages/page-managers/orca-page-manager';
import type { Locator, Page } from '@playwright/test';
import { promises as fs } from 'fs';
import path from 'path';
import { runOrcaBpiCpuNotebook } from '@test-helpers/orca-bpi-cpu-notebook';
import { loginToOrca } from '@utils/login-orca-util';

type PolicyPet = {
    petId: string | number;
    petName: string;
};

function isRecord(value: unknown): value is Record<string, unknown> {
    return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function dateToTimestamp(value: string, description: string): number {
    const trimmed = value.trim();
    const isoMatch = trimmed.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    const usMatch = trimmed.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/);
    if (!isoMatch && !usMatch) {
        throw new Error(`${description} has an unsupported date format: "${trimmed}".`);
    }

    const yearValue = Number(isoMatch ? isoMatch[1] : usMatch?.[3]);
    const year = !isoMatch && yearValue < 100 ? yearValue + 2000 : yearValue;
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

function extractDisplayedDate(value: string, description: string): number {
    const match = value.match(/\b(?:\d{1,2}\/\d{1,2}\/\d{4}|\d{4}-\d{2}-\d{2})\b/);
    if (!match) {
        throw new Error(`${description} does not contain a readable date: "${value}".`);
    }
    return dateToTimestamp(match[0], description);
}

async function readDateOfServiceValues(
    table: Locator,
    description: string,
    petName: string
): Promise<number[]> {
    const headers = await table.locator('thead th').allTextContents();
    const dateColumnIndex = headers.findIndex(header =>
        /date\s+of\s+service/i.test(header.replace(/\s+/g, ' ').trim())
    );
    if (dateColumnIndex < 0) {
        throw new Error(`${description} does not contain a Date of Service column.`);
    }

    const dates: number[] = [];
    for (const [index, row] of (await table.locator('tbody tr').all()).entries()) {
        const cells = await row.locator('td').allTextContents();
        if (!cells.some(cell => cell.toLowerCase().includes(petName.toLowerCase()))) {
            continue;
        }
        const dateText = (cells[dateColumnIndex] ?? '').trim();
        if (dateText) {
            dates.push(extractDisplayedDate(dateText, `${description}, row ${index + 1} Date of Service`));
        }
    }
    return dates;
}

async function clickTabAndWaitForContent(
    page: Page,
    tab: Locator,
    expectedContent: Locator,
    retryAfterFirstClick = false
): Promise<void> {
    const urlBeforeClick = page.url();
    await tab.click();
    await page.waitForTimeout(3_000);
    if (retryAfterFirstClick || !await expectedContent.isVisible()) {
        if (page.url() !== urlBeforeClick) {
            await page.goBack({ waitUntil: 'domcontentloaded' });
            await page.waitForTimeout(3_000);
        }
        await expect(tab).toBeVisible();
        await tab.click();
        await page.waitForTimeout(3_000);
    }
    await expect(expectedContent).toBeVisible();
}

async function addServiceDates(
    orca: OrcaScreenManager,
    pet: PetLineItemGroup,
    serviceDates: PetServiceDate[]
): Promise<void> {
    for (const serviceDate of serviceDates) {
        await orca.addLossItemsPage.addLossItemsForServiceDate(
            pet.petName,
            serviceDate.date,
            serviceDate.lineItems,
            serviceDate.clinicName,
            serviceDate.clinicAddress
        );
    }
}

test(
    'Orca > E-2-E claim attachment extraction and loss processing',
    { tag: ['@Regression', '@Orca', '@ClaimsTest', '@OCR', '@E2E'] },
    async ({ page, internalApi }) => {
        test.setTimeout(60 * 60_000);
        const referenceClaimId = process.env.ORCA_E2E_CLAIM_ID ?? '2434719';
        const orca = new OrcaScreenManager(page);

        await test.step('Log in and open the reference claim', async () => {
            await page.goto(new URL('/account/login?returnUrl=%2F', config.URL_ORCA).toString());
            await loginToOrca(page);
            await page.goto(
                new URL(`/Claim/ClaimDetail?claimId=${encodeURIComponent(referenceClaimId)}`, config.URL_ORCA).toString()
            );
            await expect(page.getByRole('group', { name: 'Overview' }).locator('#ClaimDto_ReceivedOn'))
                .toBeVisible();
        });

        const referenceReceivedOn = (
            await page.getByRole('group', { name: 'Overview' }).locator('#ClaimDto_ReceivedOn').inputValue()
        ).trim();
        extractDisplayedDate(referenceReceivedOn, 'Reference claim Received On');

        const { documentPath, extraction } = await test.step('Download and extract additional claim information', async () => {
            const downloadedPath = await orca.claimAttachmentDownloadPage
                .downloadAdditionalClaimInfo(referenceClaimId);
            const notebookResult = await runOrcaBpiCpuNotebook(downloadedPath);
            expect(notebookResult.metadata.total_documents).toBeGreaterThan(0);
            expect(notebookResult.metadata.documents).toHaveLength(notebookResult.metadata.total_documents);
            return { documentPath: downloadedPath, extraction: notebookResult };
        });

        const petGroups = parsePetLineItemGroups(
            extraction.petGroups,
            path.join(extraction.workDirectory, 'outputs', 'pet_wise_line_items.json')
        );
        const scenario = petGroups.length > 1 ? 'multi-pet' : 'single-pet';
        test.info().annotations.push({ type: 'scenario', description: scenario });

        await page.goto(new URL(`/Claim/ClaimDetail?claimId=${referenceClaimId}`, config.URL_ORCA).toString());
        await page.getByRole('link', { name: 'Return to Policy' }).first().click();
        const policyId = new URL(page.url()).searchParams.get('policyId');
        if (!policyId) {
            throw new Error(`Claim ${referenceClaimId} did not return to a policy URL with a policyId.`);
        }
        const policyDetailsUrl = page.url();

        await test.step(`Verify extracted pets in the policy for the ${scenario} scenario`, async () => {
            const petsTable = page.locator('#pets-table > div > table#search-results');
            await clickTabAndWaitForContent(
                page,
                page.getByRole('link', { name: 'Pet(s)' }),
                petsTable,
                true
            );
            const petRows = petsTable.locator('tbody tr');
            await expect(petRows).toHaveCount(petGroups.length);
            const namesInPolicy = (await petRows.locator('td:first-child').allTextContents())
                .map(name => name.trim())
                .sort();
            expect(namesInPolicy).toEqual(petGroups.map(pet => pet.petName).sort());
            for (const pet of petGroups) {
                await expect(petRows.getByRole('cell', { name: pet.petName, exact: true })).toBeVisible();
            }
            if (page.url() !== policyDetailsUrl) {
                await page.goBack({ waitUntil: 'domcontentloaded' });
                await page.waitForTimeout(3_000);
                await expect(page).toHaveURL(policyDetailsUrl);
            }
        });

        const policyPetsResponse = await internalApi.get<unknown>(PetEndpoints.GET_PET_BY_POLICY_ID(policyId));
        const policyPets = Array.isArray(policyPetsResponse.data)
            ? policyPetsResponse.data
            : isRecord(policyPetsResponse.data) && Array.isArray(policyPetsResponse.data.pets)
                ? policyPetsResponse.data.pets
                : null;
        if (!policyPets || policyPets.some(pet =>
            !isRecord(pet)
            || (typeof pet.petId !== 'string' && typeof pet.petId !== 'number')
            || typeof pet.petName !== 'string'
        )) {
            throw new Error(`Could not read pet IDs and names for policy ${policyId}.`);
        }
        expect(policyPets).toHaveLength(petGroups.length);
        for (const group of petGroups) {
            const matchingPet = policyPets.find(
                (pet): pet is PolicyPet => isRecord(pet) && pet.petName === group.petName
            );
            expect(matchingPet, `Pet "${group.petName}" should be present on policy ${policyId}`).toBeDefined();
        }

        const claimsTable = page.locator('#policy-claims > table');
        const claimsTab = page.getByRole('link', { name: 'Claim(s)' });
        await clickTabAndWaitForContent(page, claimsTab, claimsTable);
        const claimRows = claimsTable.locator('tbody tr:has(a[title="View Claim"])');
        const headers = (await claimsTable.locator('thead th').allTextContents())
            .map(header => header.replace(/\s+/g, ' ').trim());
        const statusColumnIndex = headers.findIndex(header => /^status$/i.test(header));
        const receivedOnColumnIndex = headers.findIndex(header => /^received\s+on$/i.test(header));
        if (statusColumnIndex < 0 || receivedOnColumnIndex < 0) {
            throw new Error(`The policy claims table is missing Status or Received On columns for policy ${policyId}.`);
        }

        const referenceClaimRow = claimRows.filter({
            has: page.getByRole('link', { name: referenceClaimId, exact: true })
        });
        await expect(referenceClaimRow).toHaveCount(1);
        const referenceClaimStatus = (
            await referenceClaimRow.locator('td').nth(statusColumnIndex).innerText()
        ).trim();
        if (['assigned', 'void'].includes(referenceClaimStatus.toLowerCase())) {
            throw new Error(`Reference claim ${referenceClaimId} is ${referenceClaimStatus} and cannot be used.`);
        }

        const findClaimWithPetAndDos = async (targetPetName: string, targetDos: number): Promise<boolean> => {
            for (const [index, row] of (await claimRows.all()).entries()) {
                const status = (await row.locator('td').nth(statusColumnIndex).innerText()).trim();
                if (['assigned', 'void'].includes(status.toLowerCase())) {
                    continue;
                }

                const claimNumberLink = row.locator('a[href^="#claim-accordion"]');
                const claimNumber = (await claimNumberLink.innerText()).trim();
                if (claimNumber === referenceClaimId) {
                    continue;
                }
                const detailsTable = row.locator('xpath=following-sibling::tr[1]').locator('table').first();
                if (!await detailsTable.isVisible()) {
                    await claimNumberLink.click();
                    await expect(detailsTable).toBeVisible();
                }

                let serviceDates = await readDateOfServiceValues(
                    detailsTable,
                    `Expanded details for claim row ${index + 1}`,
                    targetPetName
                );
                if (serviceDates.length === 0) {
                    await row.locator('a[title="View Claim"]').click();
                    await orca.claimDetailPage.tabsClaimDetailSection.openTab(TabClaimOptions.processingTab);
                    const lossesPanel = page.locator('#losses-table');
                    const lossesTable = lossesPanel.locator('table').first();
                    const noLossesMessage = lossesPanel.getByText('No Results(s)', { exact: true });
                    const claimId = new URL(page.url()).searchParams.get('claimId') ?? claimNumber;
                    await expect.poll(
                        async () => await lossesTable.isVisible() || await noLossesMessage.isVisible(),
                        {
                            timeout: 60_000,
                            message: `Losses table did not load for claim ${claimId} and pet "${targetPetName}".`
                        }
                    ).toBe(true);
                    if (await lossesTable.isVisible()) {
                        serviceDates = await readDateOfServiceValues(lossesTable, `Claim ${claimId}`, targetPetName);
                    }
                    await page.getByRole('link', { name: 'Return to Policy' }).first().click();
                    await clickTabAndWaitForContent(page, claimsTab, claimsTable);
                }

                if (serviceDates.includes(targetDos)) {
                    return true;
                }
            }
            return false;
        };

        await referenceClaimRow.locator('a[title="View Claim"]').click();
        await page.waitForLoadState('networkidle');
        await addServiceDates(orca, petGroups[0], petGroups[0].serviceDates);
        await page.getByRole('link', { name: 'Return to Policy' }).first().click();
        await clickTabAndWaitForContent(page, claimsTab, claimsTable);

        let claimCount = await claimRows.count();
        const createdClaimIds: string[] = [];
        for (const pet of petGroups.slice(1)) {
            const firstServiceDate = pet.serviceDates[0];
            if (!firstServiceDate) {
                throw new Error(`No service dates were extracted for pet "${pet.petName}".`);
            }
            if (await findClaimWithPetAndDos(pet.petName, firstServiceDate.date)) {
                continue;
            }

            const invoiceFilePath = path.resolve(documentPath);
            await fs.access(invoiceFilePath);
            const claimId = await orca.claimCreationPage.createClaim(referenceReceivedOn);
            createdClaimIds.push(claimId);
            await page.locator("input[type='file']").setInputFiles(invoiceFilePath);
            await page.locator("button:has-text('Save')").click();
            await expect(page.locator("//div[@class='alert alert-success']"))
                .toContainText('Successfully added attachment');
            await expect(
                page.getByRole('group', { name: 'Attachment Details' }).getByRole('textbox').first()
            ).toHaveValue(/\.pdf$/i);
            await page.getByRole('button', { name: 'Save', exact: true }).click();
            await page.waitForLoadState('networkidle');
            const returnToClaimLink = page.getByRole('link', { name: 'Return to claim' });
            if (await returnToClaimLink.isVisible()) {
                await returnToClaimLink.click();
            }
            const submitToProcessing = page.getByRole('link', { name: 'Submit to Processing' }).first();
            await submitToProcessing.waitFor({ state: 'visible' });
            await submitToProcessing.click();
            await page.waitForLoadState('networkidle');
            await expect(page.locator("//div[@class='alert alert-success']"))
                .toContainText('Successfully updated 1 claims to claim status');

            await addServiceDates(orca, pet, pet.serviceDates);
            await page.getByRole('link', { name: 'Return to Policy' }).first().click();
            await clickTabAndWaitForContent(page, claimsTab, claimsTable);
            await expect(claimRows).toHaveCount(claimCount + 1);
            const createdClaimRow = claimRows.filter({
                has: page.getByRole('link', { name: claimId, exact: true })
            });
            await expect(createdClaimRow).toHaveCount(1);
            const actualReceivedOn = (
                await createdClaimRow.locator('td').nth(receivedOnColumnIndex).innerText()
            ).trim();
            expect(
                extractDisplayedDate(actualReceivedOn, `Received On for claim ${claimId}`)
            ).toBe(extractDisplayedDate(referenceReceivedOn, 'Reference claim Received On'));
            claimCount += 1;
        }

        expect(new Set(createdClaimIds).size).toBe(createdClaimIds.length);
    }
);
