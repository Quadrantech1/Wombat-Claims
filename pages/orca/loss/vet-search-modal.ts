import { TextBox } from '@controls/textbox';
import { Button } from '@controls/button';
import { Select } from '@controls/select';
import { Table } from '@controls/table';
import { BasePage } from '@pages/base-page';
import { logger } from '@utils/logger-util';
import { AlertPanel } from '../common-section/alert-section';
import { timeouts } from '@utils/timeouts-util';

function isTimeoutError(error: unknown): error is Error {
  return error instanceof Error && error.name === 'TimeoutError';
}

export class VetSearchPopup extends BasePage {

  nameTextBox = new TextBox(this.page, "#SearchCriteria_Name");
  phoneTextBox = new TextBox(this.page, "#SearchCriteria_PhoneNo");
  cityTextBox = new TextBox(this.page, "#SearchCriteria_City");
  postalCodeTextBox = new TextBox(this.page, "//input[@name='SearchCriteria.PostalCode']");

  stateProvinceSelect = new Select(this.page, "//select[@id='vet-search-state-prov-select']");
 
  runSearchButton = new Button(this.page, "//button[contains(.,'Run Search')]");
  cancelButton = new Button(this.page, "//button[contains(.,'Cancel')]");
  createNewVetButton = new Button(this.page, "//a[@title='Add New Vet']");
  
  vetsResultTable = new Table(this.page, "//table[@id='vets-table']");
  
  // Alert
  alertSection = new AlertPanel(this.page);

  async pressSelectButton(row: number, initialSearch: string): Promise<void> {
    logger.info(`[VetSearchModal.clickOnSelectButton] Selecting vet from row: ${row} with initial search: ${initialSearch}`);
    await this.nameTextBox.setText(initialSearch);
    await this.runSearchButton.click();
    const selectButton = new Button(this.page, `(//table[@id='vets-table']//a[@title='Select Vet'])[${row}]`);
    await selectButton.click();
    await this.page.waitForTimeout(timeouts.polling);
    await this.alertSection.successfullyAlertLabel.waitForVisible();
    await this.alertSection.confirmSuccessAlertMessage('Successfully assigned vet to loss');
    logger.info(`[VetSearchModal.clickOnSelectButton] Vet selected successfully`);
  }

  async tryPressSelectButton(row: number, initialSearch: string): Promise<boolean> {
    logger.info(`[VetSearchModal.tryPressSelectButton] Searching for vet: ${initialSearch}`);
    await this.nameTextBox.setText(initialSearch);
    await this.runSearchButton.click();

    const selectButton = this.page.locator(
      `(//table[@id='vets-table']//a[@title='Select Vet'])[${row}]`
    );
    try {
      await selectButton.waitFor({ state: 'visible', timeout: timeouts.veryShort });
    } catch (error) {
      if (!isTimeoutError(error)) {
        throw error;
      }
      logger.warning(`[VetSearchModal.tryPressSelectButton] No vet result appeared; skipping vet selection.`);
      await this.cancelSearch();
      return false;
    }

    try {
      await selectButton.click({ timeout: timeouts.veryShort });
      await this.alertSection.successfullyAlertLabel.getLocator().waitFor({
        state: 'visible',
        timeout: timeouts.veryShort
      });
    } catch (error) {
      if (!isTimeoutError(error)) {
        throw error;
      }
      logger.warning(`[VetSearchModal.tryPressSelectButton] Vet details were not populated; skipping vet selection.`);
      await this.cancelSearch();
      return false;
    }

    await this.page.waitForTimeout(timeouts.polling);
    await this.alertSection.confirmSuccessAlertMessage(
      'Successfully assigned vet to loss',
      timeouts.veryShort
    );
    logger.info(`[VetSearchModal.tryPressSelectButton] Vet selected successfully`);
    return true;
  }

  async cancelSearch(): Promise<void> {
    logger.info(`[VetSearchModal.cancelSearch] Closing vet search without selecting a vet.`);
    await this.cancelButton.click(timeouts.veryShort);
  }

  async pressSelectButtonInRow(row: number): Promise<void> {  
    const selectButton = new Button(this.page, `(//table[@id='vets-table']//a[@title='Select Vet'])[${row}]`);
    await selectButton.click();
  }
}