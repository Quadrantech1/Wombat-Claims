import { BasePage } from '@pages/base-page';
import { ClaimDetailScreen } from '@pages/orca/claim/claim-detail-page';
import { TabClaimOptions } from '@pages/orca/claim/tabs-claim-detail-section';
import { config } from '@config/env-config';
import { promises as fs } from 'fs';
import path from 'path';
import { downloadPdf } from '@utils/download-util';

export class ClaimAttachmentDownloadScreen extends BasePage {
    async downloadAdditionalClaimInfo(claimId: string): Promise<string> {
        if (!claimId.trim()) {
            throw new Error('[ClaimAttachmentDownloadScreen.downloadAdditionalClaimInfo] claimId is required.');
        }

        const documentName = `${claimId}-additional-claim-info.pdf`;
        const runDirectory = path.resolve(
            'download',
            'claim-attachments',
            'notebook-cpu-runs',
            `${claimId}-additional-claim-info`
        );
        const inputsDirectory = path.join(runDirectory, 'inputs');
        const documentPath = path.join(inputsDirectory, documentName);
        await fs.mkdir(inputsDirectory, { recursive: true });
        const claimDetailPage = new ClaimDetailScreen(this.page);
        await this.page.goto(
            new URL(`/Claim/ClaimDetail?claimId=${encodeURIComponent(claimId)}`, config.URL_ORCA).toString()
        );
        await claimDetailPage.tabsClaimDetailSection.openTab(TabClaimOptions.attachmentTab);

        const attachmentPanel = claimDetailPage.tabsClaimDetailSection.attachmentTabSection;
        await attachmentPanel.confirmClaimResultLinkLoaded();
        await attachmentPanel.claimsResultLink.clickAndWait();

        const attachmentLink = await attachmentPanel.claimPdfLinkLocatorNamed('Additional Claim Info');
        const pdfUrl = await attachmentLink.getAttribute('href');
        if (!pdfUrl) {
            throw new Error(`[ClaimAttachmentDownloadScreen.downloadAdditionalClaimInfo] Claim ${claimId} attachment has no URL.`);
        }

        const attachmentUrl = new URL(pdfUrl, this.page.url()).toString();
        const attachmentTabPromise = this.page.waitForEvent('popup');
        await attachmentLink.click();
        const attachmentTab = await attachmentTabPromise;
        try {
            await attachmentTab.waitForLoadState('load');
            await downloadPdf(
                this.page,
                attachmentUrl,
                path.join('claim-attachments', 'notebook-cpu-runs', `${claimId}-additional-claim-info`, 'inputs'),
                documentName
            );
            const pdfBytes = await fs.readFile(documentPath);
            if (pdfBytes.subarray(0, 1024).indexOf(Buffer.from('%PDF-')) === -1) {
                throw new Error(
                    `[ClaimAttachmentDownloadScreen.downloadAdditionalClaimInfo] Downloaded attachment is not a PDF: ${attachmentUrl}`
                );
            }
        } finally {
            await attachmentTab.close();
        }

        return documentPath;
    }
}
