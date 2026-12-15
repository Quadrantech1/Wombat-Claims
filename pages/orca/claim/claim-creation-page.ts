import { Button } from '@controls/button';
import { TextBox } from '@controls/textbox';
import { BasePage } from '@pages/base-page';
import { expect } from '@playwright/test';

export class ClaimCreationScreen extends BasePage {
    addClaimButton = new Button(this.page, "//a[@title='Add Claim']");
    receivedOnTextBox = new TextBox(
        this.page,
        this.page.getByRole('group', { name: 'Overview' }).locator('#ClaimDto_ReceivedOn')
    );
    saveButton = new Button(this.page, "//div[@class='row-fluid'][1]//*[contains(text(),'Save')]");
    attachmentsTab = new Button(this.page, "//a[@title='Attachment(s)' or @title='Attachments(s)']");
    addAttachmentButton = new Button(this.page, "//a[@title='Add Attachment']");

    async createClaim(receivedOn: string): Promise<string> {
        await this.addClaimButton.click();
        await expect(this.receivedOnTextBox.getLocator()).toBeVisible();
        await this.receivedOnTextBox.click();
        await this.receivedOnTextBox.setText(receivedOn);
        await this.saveButton.click();

        const readSavedClaimId = async (): Promise<string> => {
            const claimIdFromUrl = new URL(this.page.url()).searchParams.get('claimId');
            if (claimIdFromUrl && claimIdFromUrl !== '0') {
                return claimIdFromUrl;
            }

            const attachmentsHref = await this.attachmentsTab.getLocator().getAttribute('href');
            if (attachmentsHref) {
                const claimIdFromAttachments = new URL(attachmentsHref, this.page.url())
                    .searchParams.get('claimId');
                if (claimIdFromAttachments && claimIdFromAttachments !== '0') {
                    return claimIdFromAttachments;
                }
            }

            const claimIdsInForm = await this.page.locator('input#ClaimDto_ClaimId')
                .evaluateAll(inputs => inputs.map(input => (input as HTMLInputElement).value.trim()));
            return claimIdsInForm.find(claimId => claimId !== '' && claimId !== '0') ?? '';
        };
        await expect.poll(readSavedClaimId, { timeout: 60_000 }).not.toBe('');
        const claimId = await readSavedClaimId();
        if (!claimId || claimId === '0') {
            throw new Error('Claim creation completed without a claim ID.');
        }

        await this.openAttachmentsTab();
        await this.addAttachmentButton.clickAndWait('load');
        await this.page.waitForTimeout(2_000);
        await expect(this.page.locator('input[type="file"]')).toBeAttached();
        return claimId;
    }

    private async openAttachmentsTab(): Promise<void> {
        await this.attachmentsTab.clickAndWait('load');
        await this.page.waitForTimeout(2_000);
        if (!await this.addAttachmentButton.getLocator().isVisible()) {
            await this.page.goBack({ waitUntil: 'domcontentloaded' });
            await this.page.waitForTimeout(2_000);
            await expect(this.attachmentsTab.getLocator()).toBeVisible();
            await this.attachmentsTab.clickAndWait('load');
            await this.page.waitForTimeout(2_000);
        }
        await expect(this.addAttachmentButton.getLocator()).toBeVisible();
    }
}
