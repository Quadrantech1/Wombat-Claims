import { expect, test } from '@playwright/test';
import { VetSearchPopup } from '@pages/orca/loss/vet-search-modal';

test.use({ headless: true });

test('returns without waiting for a missing vet search result', async ({ page }) => {
    await page.setContent(`
        <input id="SearchCriteria_Name">
        <button type="button">Run Search</button>
        <button type="button" onclick="window.cancelClicked = true">Cancel</button>
        <table id="vets-table"></table>
    `);

    const vetSearchPopup = new VetSearchPopup(page);
    const startedAt = Date.now();
    const selected = await vetSearchPopup.tryPressSelectButton(1, 'No matching vet');

    expect(selected).toBe(false);
    expect(await page.evaluate(() => (window as Window & { cancelClicked?: boolean }).cancelClicked)).toBe(true);
    expect(Date.now() - startedAt).toBeLessThan(8_000);
});

test('returns when selecting a vet does not populate vet details', async ({ page }) => {
    await page.setContent(`
        <input id="SearchCriteria_Name">
        <button type="button">Run Search</button>
        <table id="vets-table">
            <tbody><tr><td><a href="#" title="Select Vet">Select</a></td></tr></tbody>
        </table>
        <button type="button" onclick="window.cancelClicked = true">Cancel</button>
    `);

    const vetSearchPopup = new VetSearchPopup(page);
    const startedAt = Date.now();
    const selected = await vetSearchPopup.tryPressSelectButton(1, 'Vet without details');

    expect(selected).toBe(false);
    expect(await page.evaluate(() => (window as Window & { cancelClicked?: boolean }).cancelClicked)).toBe(true);
    expect(Date.now() - startedAt).toBeLessThan(8_000);
});
