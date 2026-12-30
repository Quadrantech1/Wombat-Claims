import { Button } from '@controls/button';
import { Cell } from '@controls/cell';
import { Label } from '@controls/label';
import { Select } from '@controls/select';
import { Table } from '@controls/table';
import { TextBox } from '@controls/textbox';
import { LossDetailApprovedTableData } from '@data/orca/loss-detail-approved-table-data';
import { BasePage } from '@pages/base-page';
import { expect } from '@playwright/test';
import { logger } from '@utils/logger-util';
import { timeouts } from '@utils/timeouts-util';
import { AlertPanel } from '../common-section/alert-section';
import { LoadingPanel } from '../common-section/loading-section';
import { AddNewVetPopup } from './add-new-vet-modal';
import { EditVetPopup } from './edit-a-vet-modal';
import { IncidentPopup } from './incident-modal';
import { VetSearchPopup } from './vet-search-modal';
import { readFile } from 'fs/promises';
// import { IncidentPopup, IncidentModal } from './incident-modal';
import path from 'path';
import { VetData } from '@data/orca/vet-data';
import { getStateNameFromCode, getStateCodeFromName, isValidStateCode, getStateCodeFromAddress, getStateCodeFromAddressOrThrow, getZipCodeFromAddress } from '@utils/state-code-util';
import { getCleanDescription } from '@utils/description-util';



export class LossDetailScreen extends BasePage {
  loadingSection = new LoadingPanel(this.page);

  dateOfServiceTextBox = new TextBox(this.page, "//input[@id='LossDto_DateOfService']");

  petSelect = new Select(this.page, "//select[@id='pet' or @id='group-pet']");
  vetSelect = new Select(this.page, "#vet");

  findVetButton = new Button(this.page, "//a[contains(.,'Find a Vet')]");
  editVetButton = new Button(this.page, "//a[@class='ajax-get span6 btn btn-inverse']");

  incidentsPlusButton = new Button(this.page, "//legend/span/a/i");
  checkMarkButton = new Button(this.page, "//input[@class='add-incident']");
  saveButton = new Button(this.page, "(//div[@class='pull-right']/*[@name='ButtonPressed'])[1]");

  incidentTable = new Table(this.page, '//legend[contains(.,"Incidents")]/..//table');
  approvedTable = new Table(this.page, '//table[@class="table table-bordered loss-incident-lines"]');

  denialReasonHeader = new Label(this.page, "//div[@id='loss']//h3[contains(text(),'Denial Reason')]");
  documentRateVersionLabel = new Label(this.page, '//div[@id="loss"]//div[contains(@class,"control-group")][.//*[normalize-space(.)="Version Number"]]');

  addNewItemButton = new Button(this.page, "#btn-add-line-item");

  procedureColumnCell = new Cell(2, "input", "Procedure");
  quantityColumnCell = new Cell(3, "input", "Quantity");
  descriptionColumnCell = new Cell(4, "input", "Description");
  incidentColumnCell = new Cell(5, "select", "Incident");
  submittedColumnCell = new Cell(8, "input", "Submitted");
  allowedColumnCell = new Cell(9, "input", "Allowed");

  //Locator below only applicable for Canada (Orca CA)
  addTaxButton = new Button(this.page, "//label[@class='checkbox']//input[contains(@id, '__LossIncidentLine_IsTaxExclusive')]");
  addPSTButton = new Button(this.page, "//label[@class='checkbox']//input[contains(@id, '__LossIncidentLine_IsProvincialSalesTaxApplied')]");
  totalWithTaxTextBox = new TextBox(this.page, "//input[contains(@class, 'total-amount-including-tax')]");

  vetSearchModal = new VetSearchPopup(this.page);
  incidentModal = new IncidentPopup(this.page);
  // incidentCreateModal = new IncidentModal(this.page);
  addNewVetModal = new AddNewVetPopup(this.page);
  editVetModal = new EditVetPopup(this.page);
  // Alert
  alertSection = new AlertPanel(this.page);

  // Overview section buttons
  returnToClaimOverviewButton = new Button(this.page, "(//div[@class='pull-right']/a[@title='Return to Claim'])[1]");
  requestMedicalRecordsOverviewButton = new Button(this.page, "(//div[@class='pull-right']/a[@title='Request Medical Records'])[1]");
  saveOverviewButton = new Button(this.page, "(//div[@class='pull-right']/*[@name='ButtonPressed'])[1]");

  // Approved section buttons
  returnToClaimApprovedButton = new Button(this.page, "(//div[@class='pull-right']/a[@title='Return to Claim'])[last()]");
  requestMedicalRecordsApprovedButton = new Button(this.page, "(//div[@class='pull-right']/a[@title='Request Medical Records'])[last()]");
  saveApprovedButton = new Button(this.page, "(//div[@class='pull-right']/*[@name='ButtonPressed'])[last()]");

  // Deny section controls (used to add denial reasons)
  denyButton = new Button(this.page, "//a[text()=' Deny']");
  createNewDenialReasonButton = new Button(this.page, "//a[text()=' Create a New Denial Reason']");
  saveDenyButton = new Button(this.page, "//button[@class='btn btn-success']");
  cancelDenyButton = new Button(this.page, "//button[@class='btn btn-inverse']");

      vetNameTextBox = new TextBox(this.page, '#VetDto_Name');
    vetAddressOneTextBox = new TextBox(this.page, '#VetDto_Address1');
    cityTextBox = new TextBox(this.page, '#VetDto_City');
    postalCodeTextBox = new TextBox(this.page, '#VetDto_PostalCode');
    phoneTextBox = new TextBox(this.page, '#VetDto_PhoneDay');
    emailTextBox = new TextBox(this.page, '#VetDto_Email');

    // Select Dropdown
    stateProvinceDropdown = new Select(this.page, '//select[@id="vet-add-state-prov-select"]');

    // Button
    save2Button = new Button(this.page, '#btn-save');
  /**
   * Get the View button for a specific incident by name (opens in new tab)
   * @param incidentName - The name of the incident (e.g., 'Staph Infection')
   * @returns Button control for use with navigation.clickAndGetNewTab()
   */
  viewIncidentButton(incidentName: string): Button {
    return new Button(this.page, `//tbody//tr[contains(.,'${incidentName}')]//a[@title='View']`);
  }

  /**
   * this method is to fill the approved table
   * @param approvedData fill data for approved table
   * @param row : default row value = 1
   */
  async populateApprovedTable(approvedData?: Partial<LossDetailApprovedTableData>, row: number = 1): Promise<void> {
    logger.info(`[LossDetailPage.fillTheApprovedTable] Filling the approved table with data: ${JSON.stringify(approvedData)}`);
    await this.page.waitForLoadState('networkidle');
    if (approvedData?.procedure !== undefined && approvedData.procedure !== '') {
      try {
        await this.approvedTable.setTextSelect(
          this.procedureColumnCell.position,
          row,
          approvedData.procedure,
          approvedData.procedure
        );
      } catch (error) {
        if (!(error instanceof Error)
          || !error.message.startsWith('[TextBox.selectTextOption] No match for ')) {
          throw error;
        }
        await this.approvedTable.setTextTable(this.procedureColumnCell.position, row, '');
      }
    }
    if (approvedData?.quantity !== undefined) {
      await this.approvedTable.setTextTable(this.quantityColumnCell.position, row, approvedData.quantity.toString());
    }
    if (approvedData?.description !== undefined) {
      await this.approvedTable.setTextTable(this.descriptionColumnCell.position, row, approvedData.description);
    }

    if (approvedData?.incident !== undefined) {
      if (approvedData.incident == '1') {
        await this.approvedTable.selectFirstValue(this.incidentColumnCell.position, row);
      } else {
        await this.approvedTable.select(this.incidentColumnCell.position, row, approvedData.incident);
      }
    }

    if (approvedData?.submitted !== undefined) {
      await this.approvedTable.setTextTable(this.submittedColumnCell.position, row, approvedData.submitted.toString());
    }
    if (approvedData?.allowed !== undefined) {
      await this.approvedTable.setTextTable(this.allowedColumnCell.position, row, approvedData.allowed.toString());
    }
  }

  /**
   * Search and select a vet using the vet search modal
   * @param state - The state to search in (default: 'Texas')
   * @param searchInitial - The initial search term for vet name (default: 'c')
   * @param row - The row number to select from results (default: 1)
   */
  async findAndChooseVet(state: string = 'Texas', searchInitial: string = 'c', row: number = 1,zipcode: string = ''): Promise<void> {
    logger.info(`[LossDetailPage.searchAndSelectVet] Searching and selecting vet in state: ${state}`);
    await this.openVetSearchModal();
    await this.vetSearchModal.stateProvinceSelect.selectValue(state);
    await this.vetSearchModal.postalCodeTextBox.setText(zipcode);
    await this.vetSearchModal.pressSelectButton(row, searchInitial);
  }

  async findAndChooseVetIfAvailable(
    state: string,
    searchInitial: string,
    row: number,
    zipcode: string
  ): Promise<boolean> {
    const lossDetailUrl = this.page.url();
    logger.info(`[LossDetailPage.findAndChooseVetIfAvailable] Searching for vet in state: ${state}`);
    await this.openVetSearchModal();
    await this.vetSearchModal.stateProvinceSelect.selectValue(state);
    await this.vetSearchModal.postalCodeTextBox.setText(zipcode);

    const selected = await this.vetSearchModal.tryPressSelectButton(row, searchInitial);
    if (!selected) {
      if (this.page.url() !== lossDetailUrl) {
        await this.page.goBack({ waitUntil: 'domcontentloaded', timeout: timeouts.veryShort });
      }
      await this.petSelect.getLocator().waitFor({ state: 'visible', timeout: timeouts.veryShort });
    }
    return selected;
  }

  private async openVetSearchModal(): Promise<void> {
    await this.findVetButton.waitForVisible();
    await this.findVetButton.click();
    const stateProvinceSelect = this.vetSearchModal.stateProvinceSelect.getLocator();
    await this.page.waitForTimeout(3_000);
    if (!await stateProvinceSelect.isVisible()) {
      await this.page.reload({ waitUntil: 'domcontentloaded' });
      await this.page.waitForTimeout(3_000);
      await this.findVetButton.waitForVisible();
      await this.findVetButton.click();
      await this.page.waitForTimeout(3_000);
    }
    await expect(stateProvinceSelect).toBeVisible({ timeout: 60_000 });
  }

  /**
   * Search and select a vet using the vet search modal for Canada (Orca CA) - province is chosen by the caller
   * @param province - The province to search in
   * @param searchInitial - The initial search term for vet name (default: 'c')
   * @param row - The row number to select from results (default: 1)
   */
  async findAndChooseCanadianVet(province: string, searchInitial: string = 'c', row: number = 1): Promise<void> {
    logger.info(`[LossDetailPage.searchAndSelectVetCanada] Searching and selecting vet in province: ${province}`);
    await this.openVetSearchModal();
    await this.vetSearchModal.stateProvinceSelect.selectValue(province);
    await this.vetSearchModal.pressSelectButton(row, searchInitial);
    await this.vetSelect.firstValue();
  }

  /**
   * Fill multiple approved table rows with procedure data
   * @param procedures - Array of procedure data to fill
   * @param saveAfter - Whether to save and verify after filling (default: true)
   */
  async populateSeveralApprovedProcedures(procedures: LossDetailApprovedTableData[]): Promise<void> {
    logger.info(`[LossDetailPage.fillMultipleApprovedProcedures] Filling ${procedures.length} procedures`);
    for (let i = 0; i < procedures.length; i++) {
      await this.populateApprovedTable(procedures[i], i + 1);
      if (i < procedures.length - 1) {
        await this.addNewItemButton.click();
      }
    }
    await this.saveApprovedButton.click();
    await this.alertSection.confirmSuccessAlertMessage('Successfully saved loss details');
  }

  async addNewLoss(jsonPath: string = path.resolve('download', 'all_extracted_metadata.json')): Promise<void> {
    let data: unknown;
    try {
      data = JSON.parse(await readFile(jsonPath, 'utf8'));
    } catch (error) {
      throw new Error(`[LossDetailPage.addNewLoss] Could not read claim JSON at ${jsonPath}: ${String(error)}`);
    }
    if (!data || typeof data !== 'object' || Array.isArray(data)
      || !('documents' in data) || !('pets' in data)) {
      throw new Error(`[LossDetailPage.addNewLoss] JSON must contain documents and pets: ${jsonPath}`);
    }
    const { documents, pets } = data;
    if (!documents || !Array.isArray(documents) || documents.length === 0
      || !Array.isArray(pets)) {
      throw new Error(`[LossDetailPage.addNewLoss] Expected documents to be an object and pets to be an array: ${jsonPath}`);
    }


    logger.info(`[LossDetailPage.addNewLoss] Clicking the add new loss button`);
    await this.addNewItemButton.click();
    await this.dateOfServiceTextBox.click();
    await this.dateOfServiceTextBox.setTextAndTab(
      this.formatInvoiceDate('invoice_date_iso' in documents[0] ? documents[0].invoice_date_iso : undefined)
    );
    await this.saveButton.click();
    await this.alertSection.confirmSuccessAlertMessage('Successfully saved loss details');
    // await this.petSelect.firstValueAndWait();
    await this.petSelect.click();
    await this.petSelect.selectOption(pets[0].pet_name);
    const address = documents[0].clinic_address;
    const zipCode = typeof address === 'string' ? getZipCodeFromAddress(address) ?? undefined : undefined;
    // await this.fillNewVetForm({ 
    //   vetName: '' + documents.clinic_name,
    //   zipCode: 'zipCode'
    // });
    const clinicName = documents[0].clinic_name.replace(', Inc', ' ').replace('content: ', '').trim();
    const state = getStateCodeFromAddressOrThrow(address)
    const stateName = getStateNameFromCode(state); // Returns 'California'
    await this.findAndChooseVet(stateName, clinicName, 1, zipCode);
    // await this.vetSelect.firstValue();

    await this.saveButton.click();
    await this.alertSection.confirmSuccessAlertMessage('Successfully saved loss details');
    // await this.incidentsPlusButton.click();
    // const IncidentData = {
    //         onSetDate: documents[0].invoice_date_iso,
    //         incidentTypeInitial: '175',
    //         incidentType: '175 - Screw Tail',
    //     }

    // await this.incidentModal.createIncident(IncidentData);    

    await this.populateApprovedTableFromPets(pets[0]);
    // const approvedData: Partial<LossDetailApprovedTableData> = { procedure: 'Doxycycline', quantity: '20', description: 'Doxycycline', submitted: '15.75' };
    // await this.populateApprovedTable(approvedData);
    await this.saveButton.click();
    await this.alertSection.confirmSuccessAlertMessage('Successfully saved loss details');
    // await this.returnToClaimApprovedButton.click();
    
  }

  /** Validate the JSON invoice_date (yyyy-mm-dd) and return dd/mm/yyyy. */
  formatInvoiceDate(invoiceDate: unknown): string {
    if (typeof invoiceDate !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(invoiceDate)) {
      throw new Error('[LossDetailPage.formatInvoiceDate] invoice_date must be a date string in yyyy-mm-dd format.');
    }

    const [year, day, month] = invoiceDate.split('-').map(Number);
    const leapYear = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    const daysInMonth = [31, leapYear ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    if (year < 1 || month < 1 || month > 12 || day < 1 || day > daysInMonth[month - 1]) {
      throw new Error('[LossDetailPage.formatInvoiceDate] invoice_date is not a valid calendar date.');
    }

    return `${String(month).padStart(2, '0')}/${String(day).padStart(2, '0')}/${String(year).padStart(4, '0')}`;
  }

  async populateApprovedTableFromPets(pet: unknown): Promise<void> {
    if (!pet || typeof pet !== 'object' || Array.isArray(pet)
      || !('line_items' in pet) || !Array.isArray(pet.line_items)) {
      throw new Error('[LossDetailPage.populateApprovedTableFromPets] A single pet with a line_items array is required.');
    }

    const procedures: Partial<LossDetailApprovedTableData>[] = [];
    for (const [itemIndex, item] of pet.line_items.entries()) {
      const location = `pet.line_items[${itemIndex}]`;
      if (!item || typeof item !== 'object' || Array.isArray(item)) {
        throw new Error(`[LossDetailPage.populateApprovedTableFromPets] ${location} must be an object.`);
      }
      const { description, quantity, allowed } = item;
      if (typeof description !== 'string'
        || (quantity == null)) {
        throw new Error(
          `[LossDetailPage.populateApprovedTableFromPets] ${location} requires a string description and numeric or null quantity and unit_price.`
        );
      }
      
      const cleanDescription = getCleanDescription(description);
      const approvedData: Partial<LossDetailApprovedTableData> = {
        procedure: cleanDescription,
        description: "- "+description
      };
      if (quantity != null) {
        approvedData.quantity = quantity.toString();
        if (quantity == "0") {
          continue;
      }
    }
      if (allowed != null) {
        if(allowed == "0.00") {
          continue;
        }
        approvedData.submitted = allowed.toString();
        // approvedData.allowed = unit_price.toString();
        
      }
      // if (quantity == null || unit_price == null) {
      //   logger.warn(
      //     `[LossDetailPage.populateApprovedTableFromPets] ${location}: missing quantity or unit_price will be left unset for review.`
      //   );
      // }
      procedures.push(approvedData);
    }

    for (const [index, approvedData] of procedures.entries()) {
      if (index > 0) {
        await this.addNewItemButton.click();
    }
      if(index >0 && (index+1)%15 === 0) {
        await this.saveButton.click();
        await this.page.waitForTimeout(10000); // Wait for 2 seconds after saving
        if(index+1 >= 60 ) {
          logger.info(`Reloading page after reaching index ${index+1}`);
          await this.page.waitForTimeout(180000); // Wait for 10 seconds if index is greater than 60
          await this.page.reload( {waitUntil: 'networkidle' });
          await this.addNewItemButton.waitForVisible(60000);
        }
      }
      
      await this.populateApprovedTable(approvedData, index + 1);
    }
  }

  async fillNewVetForm(vetData?: Partial<VetData>): Promise<void> {
        const { vetName, address1, city, postalCode, stateProvince, phone, email } = vetData || {};
        logger.info(`Filling out new vet form with Name: ${vetName}, Address1: ${address1}, City: ${city}, Postal Code: ${postalCode}, State/Province: ${stateProvince}, Phone: ${phone}, Email: ${email}`);
        if (vetName) await this.vetNameTextBox.setText(vetName);
        if (address1) await this.vetAddressOneTextBox.setText(address1);
        if (city) await this.cityTextBox.setText(city);
        if (postalCode) await this.postalCodeTextBox.setText(postalCode);
        if (stateProvince) await this.stateProvinceDropdown.selectOption(stateProvince);
        if (phone) await this.phoneTextBox.setText(phone);
        if (email) await this.emailTextBox.setText(email);

        await this.save2Button.clickAndWait();
        await this.save2Button.waitWhileControlDisappears();
    }
}