import { TabClaimOptions, TabsClaimDetailPanel } from '@pages/orca/claim/tabs-claim-detail-section';
import { BasePage } from '@pages/base-page';
import { getStateCodeFromAddressOrThrow, getStateNameFromCode, getZipCodeFromAddress } from '@utils/state-code-util';
import { logger } from '@utils/logger-util';
import { LossDetailScreen } from './loss-detail-page';

export interface InvoiceLossLineItem {
    description: string;
    quantity: string;
    allowed: string;
}

function formatOrcaDate(timestamp: number): string {
    const date = new Date(timestamp);
    const month = String(date.getUTCMonth() + 1).padStart(2, '0');
    const day = String(date.getUTCDate()).padStart(2, '0');
    const year = date.getUTCFullYear();
    return `${month}/${day}/${year}`;
}

export class AddLossItemsScreen extends BasePage {
    private readonly claimTabs = new TabsClaimDetailPanel(this.page);
    private readonly lossDetail = new LossDetailScreen(this.page);

    async addLossItemsForServiceDate(
        petName: string,
        serviceDate: number,
        lineItems: InvoiceLossLineItem[],
        clinicName?: string,
        clinicAddress?: string,
        skipVetSelection = false
    ): Promise<void> {
        if (lineItems.length === 0) {
            throw new Error(`No invoice line items were provided for pet "${petName}".`);
        }

        const addLossesButton = this.claimTabs.processingTabSection.addLossesButton;
        const urlBeforeProcessingTab = this.page.url();
        await this.claimTabs.openTab(TabClaimOptions.processingTab, false);
        await this.page.waitForTimeout(3_000);
        if (!await addLossesButton.isDisplayed()) {
            if (this.page.url() !== urlBeforeProcessingTab) {
                await this.page.goBack({ waitUntil: 'domcontentloaded' });
                await this.page.waitForTimeout(3_000);
            }
            await this.claimTabs.openTab(TabClaimOptions.processingTab, false);
            await this.page.waitForTimeout(3_000);
        }
        await addLossesButton.waitForVisible();
        await addLossesButton.click();

        await this.lossDetail.dateOfServiceTextBox.click();
        await this.lossDetail.dateOfServiceTextBox.setTextAndTab(formatOrcaDate(serviceDate));
        await this.lossDetail.saveButton.click();
        await this.lossDetail.alertSection.confirmSuccessAlertMessage('Successfully saved loss details');

        await this.lossDetail.petSelect.selectOptionByLabel(petName);
        const selectedPetName = await this.lossDetail.petSelect.getTextOptionSelected();
        if (selectedPetName !== petName) {
            throw new Error(`Expected loss details for "${petName}", but selected "${selectedPetName}".`);
        }
        if (skipVetSelection) {
            logger.info(`Skipping vet selection for pet "${petName}" because clinic details are unavailable.`);
        } else if (clinicName?.trim() && clinicAddress?.trim()) {
            const state = getStateNameFromCode(getStateCodeFromAddressOrThrow(clinicAddress));
            const zipCode = getZipCodeFromAddress(clinicAddress) ?? '';
            const normalizedClinicName = clinicName.replace(', Inc', ' ').replace('content: ', '').trim();
            const vetSelected = await this.lossDetail.findAndChooseVetIfAvailable(
                state,
                normalizedClinicName,
                1,
                zipCode
            );
            if (!vetSelected) {
                logger.warning(`No vet was found for pet "${petName}"; continuing without vet details.`);
            }
        } else {
            await this.lossDetail.findAndChooseVet();
        }
        await this.lossDetail.saveButton.click();
        await this.lossDetail.alertSection.confirmSuccessAlertMessage('Successfully saved loss details');

        await this.lossDetail.populateApprovedTableFromPets({
            pet_name: petName,
            line_items: lineItems
        });
        await this.lossDetail.saveApprovedButton.click();
        await this.lossDetail.alertSection.confirmSuccessAlertMessage('Successfully saved loss details');
        await this.lossDetail.returnToClaimOverviewButton.click();
    }
}
