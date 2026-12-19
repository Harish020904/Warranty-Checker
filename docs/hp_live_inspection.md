# HP Live Warranty Lookup Inspection

> **Browser tested:** Real Microsoft Edge via Playwright (`channel="msedge"`, `headless=False`)  
> **Scope:** Strictly live read-only inspection of HP's official public warranty check pages (`in-en` region) and their browser-session network calls. Every URL, selector, status code, error string, and JSON field below was directly observed in live Edge runs.

---

## 1. Live Entry URLs & Redirects

1. **Base Redirect URL:**  
   `https://support.hp.com/check-warranty` -> `HTTP 302` -> `https://support.hp.com/in-en/check-warranty`
2. **Canonical Regional Landing Page (India):**  
   `https://support.hp.com/in-en/check-warranty` (`HTTP 200`, title: `Official HP® Warranty Check - India | HP® Support`)
   - Angular SPA (`app-check-warranty`, lazy route chunk `check.warranty.routes-*.js` + `check-warranty-landing.component-*.js`).
   - Tab toggle switches between Single Product (`/in-en/check-warranty`) and Multiple Products (`https://support.hp.com/in-en/check-warranty#multiple`, max `WARRANTY_CHECK_PRODUCT_LIMIT = 15`).
   - `"Learn more"` link (`#SNLearnMore`, `#PNLearnMore`) opens `https://support.hp.com/in-en/document/ish_2039298-1862169-16`.
3. **Resolved Warranty Results URL:**  
   `https://support.hp.com/in-en/warrantyresult/<productSeriesSEOName>/<productSeriesOid>/model/<productNameOid>?sku=<productNumber>&serialnumber=<serialNumber>`
   - Example observed (`HU265BM18V` + `J4Y51AA`):  
     `https://support.hp.com/in-en/warrantyresult/hp-premium-messenger/7318043/model/7318045?sku=J4Y51AA&serialnumber=HU265BM18V`
   - Example observed (`5CG0000000` + `T6E76LA`):  
     `https://support.hp.com/in-en/warrantyresult/hp-245-g4-notebook-pc/7609934/model/7609945?sku=T6E76LA&serialnumber=5CG0000000`
   - Direct navigation to `/in-en/warrantyresult/...?sku=<PN>&serialnumber=<SN>` in a fresh Edge session also works and triggers `POST /wcc-services/profile/devices/warranty/specs`.

---

## 2. Exact DOM Structure & Quirks

Inspection confirmed **zero Shadow DOM (`shadowHosts: []`)** and **no lookup form iframe**. Three iframes exist on load: two hidden utility iframes (`ot-text-resize` and an empty frame) plus the Google reCAPTCHA Enterprise invisible anchor iframe.

### 2.1 Cookie Consent Banner (OneTrust)
Overlaps the bottom of the page on first visit:
- Banner container: `#onetrust-banner-sdk`
- Accept button: `#onetrust-accept-btn-handler` (`"Accept All Cookies"`)
- Cookie settings button: `#onetrust-pc-btn-handler` (`"Cookies Settings"`)

### 2.2 Single Product Form (`app-single-product` on `/in-en/check-warranty`)
- **Mode tabs:** `#SingleProduct` (`div[role="button"]`, active by default) and `#MultipleProduct` (`div[role="button"]`).
- **Country/Region of purchase:** `button#country-region` (defaults to `"India"` on `in-en`) backed by hidden `input[formcontrolname="countryOfPurchase"]` (value `"in"`).
- **Serial Number input:**  
  `input#inputtextpfinder[formcontrolname="serialNumber"][maxlength="18"]`  
  Placeholder displays a publicly visible example serial: `"Example: HU265BM18V"`.
  - Live client-side rules from `/wcc-services/config/in-en/checkWarranty`:
    `WARRANTY_CHECK_SERIAL_NUMBER_MIN_LENGTH = 5`, `MAX_LENGTH = 18`, `REGEX = ^[a-zA-Z0-9.-]+$`.
  - Entering `< 5` characters (`ABC`) or disallowed characters (`AB/123`) keeps Submit `disabled` and displays `.field-info.errorTxt`:  
    `"The serial number entered is incorrect. Please check and correct the serial number below and try again."`
- **Submit button dynamic ID quirk:**
  - Initially: `button#FindMyProduct[type="submit"].primary-button.submitBtn` (`"Submit"`, `disabled` until valid input).
  - Once Product Number becomes required (`productNumberRequired() === true`), Angular dynamically changes the button `id` to `#FindMyProductNumber` (single) or `#FindMyProductNumber-multiple` (multiple)! Always select via `button.submitBtn, #FindMyProduct, #FindMyProductNumber`.
- **Conditional Product Number field (only shown when HP demands PN):**
  - Not present in the DOM on initial page load.
  - Rendered dynamically after a `406 Multiple products, need PN` response:
    - Error prompt: `.field-info.errorTxt.is-invalid-field` -> `"This product cannot be identified using the serial number alone. Please add a product number in the field below:"`
    - Input **ID contains a space**: `id="product-number inputtextPN"` (`formcontrolname="productNumber"`, `placeholder="Example: 7NM78PA"`, `maxlength="22"`). Target via `input[formcontrolname='productNumber']` instead of `#id`!
    - Live PN config rules: `MIN_LENGTH = 2`, `MAX_LENGTH = 22`, `REGEX = ^[a-zA-Z0-9#/-]+$`.
- **Not-Found / Mismatch Error Banner:**
  - `.errorTitle` + `.field-info.errorTxt`:  
    `"We were unable to match your product based on the information provided"`  
    `"One or more of the following pieces of information you submitted is incorrect. Please review this information and correct any errors. Country of purchase: Verify that your product was purchased in the country selected Serial Number: Verify that your serial number is entered correctly"` (or `"Product Number: Verify that your product number is entered correctly"` on SN/PN mismatch).
- **Service Unavailable Modal (when Verify/Warranty returns 500):**
  - `.error-modal-container` / `.modal-content` (`"Service unavailable"` / `"This service is temporarily unavailable. Please try again later."`).

### 2.3 Results Page (`app-warranty-details` on `/in-en/warrantyresult/...`)
- **Left Summary Panel (`app-left-panel`, `.leftPanelContainer`, `#warrantyStatus`):**
  - Status text: `.warrantyStatus` (e.g., `"Expired"`)
  - Coverage type: `.WarrantyTypeDescription` (e.g., `"Factory warranty"`)
  - Formats `warrantyStartDate` / `warrantyEndDate` in UTC as `MMMM D, YYYY` (e.g., `"September 03, 2015"`).
- **Detail Accordion (`Additional Information` -> `.info-item`):**
  - `.label` / `.text` pairs: `Coverage type`, `Service type`, `Status`, `Start date`, `End date`, `Time Remaining`, `Deliverables`.
  - Dates render in UTC as `MMMM DD, YYYY` (e.g., `"September 03, 2015"`, `"September 02, 2016"`, `"December 11, 2022"`, `"December 10, 2023"`).

---

## 3. Observed Network XHR/Fetch Calls & JSON Schemas

When Submit is clicked on `/in-en/check-warranty`, HP's Angular app executes two sequential browser calls:

### 3.1 Step A — SN/PN Verification Pre-check (`GET`)
- **Endpoint:**  
  `GET https://support.hp.com/wcc-services/searchresult/in-en?q=<SERIAL>&context=pdp&navigation=false&authState=anonymous&template=WarrantyLanding`  
  (Includes `&productNumber=<PN>` when a Product Number is supplied.)
- **Observed `verifyResponse` payloads (`HTTP 200` outer envelope):**
  - `code: 200` (`status: "OK"`): unique product resolved (`data.SEOFriendlyName`, `data.productSeriesOID`, `data.productNameOID`, `data.productNumber`, `data.altProductNumber`, `data.serialNumber`, `data.targetUrl`).
  - `code: 406` (`status: "NOT_ACCEPTABLE"`, `message: "Multiple products, need PN"`): serial maps to multiple product numbers; Product Number required.
  - `code: 204` (`status: "NO_CONTENT"`, `message: "Device Not Found"` or `"Device not found, PN not matching with SN"`).
  - `code: 500` (`status: "INTERNAL_SERVER_ERROR"`, `message: "Something happened..."`): Verify backend error.

### 3.2 Step B — Warranty Specs & Entitlements (`POST`)
- **Endpoint:**  
  `POST https://support.hp.com/wcc-services/profile/devices/warranty/specs?authState=anonymous&template=WarrantyLanding`  
  (Also called with `template=UW-SingleWarranty`, `template=MultipleWarrantyLanding`, or `template=checkWarranty`.)
- **Observed Request Headers:**
  - `Content-Type: application/json`
  - `Accept: application/json, text/plain, */*`
  - `syncapierror: true`
  - `Referer: https://support.hp.com/in-en/check-warranty`
- **Observed Request Payload:**
  ```json
  {
    "cc": "in",
    "lc": "en",
    "utcOffset": "P0530",
    "devices": [
      {
        "countryOfPurchase": "in",
        "serialNumber": "HU265BM18V",
        "productNumber": "",
        "displayProductNumber": ""
      }
    ],
    "skipSyncCall": false,
    "captchaToken": "<reCAPTCHA Enterprise token (~2.4-2.6 KB)>"
  }
  ```
  - **reCAPTCHA Dependency:** `captchaToken` is generated live via `window.grecaptcha.enterprise.execute("6LfX93IaAAAAAKlH_84kr8WSMGbZ-qDaxJxNzrnB", {action: "submit"})` inside the Edge browser session (`WARRANCY_RECAPTCHA_REQUIRED: true`). Submitting through the real Edge form (or executing inside the loaded session) supplies a fresh token on each lookup.

- **Observed `200 OK` Response Schema (`data.devices[0]`):**
  Contains two nested objects: `productSpecs` and `warranty`.

  1. **Valid Resolved Device (`HU265BM18V` + `J4Y51AA`):**
     ```json
     {
       "code": 200,
       "data": {
         "devices": [
           {
             "productSpecs": {
               "code": 200,
               "status": "OK",
               "message": "Success",
               "data": {
                 "serialNumber": "HU265BM18V",
                 "productNumber": "J4Y51AA",
                 "altProductNumber": "J4Y51AA",
                 "productName": "HP Premium Messenger",
                 "productSeriesOid": 7318043,
                 "productNameOid": 7318045,
                 "productSeriesSEOName": "hp-premium-messenger",
                 "warrantyDetailsLink": "/in-en/warrantyresult/hp-premium-messenger/7318043/model/7318045?sku=J4Y51AA&serialnumber=HU265BM18V"
               }
             },
             "warranty": {
               "code": 200,
               "status": "OK",
               "message": "Success",
               "data": {
                 "serialNumber": "HU265BM18V",
                 "productNumber": "J4Y51AA",
                 "altProductNumber": "J4Y51AA",
                 "state": "OW",
                 "status": "Expired",
                 "statusCode": 5,
                 "statusDetail": "Expired",
                 "warrantyType": "1",
                 "warrantyTypeDescription": "Factory warranty",
                 "warrantyStartDate": "2015-09-03T00:00:00Z",
                 "warrantyEndDate": "2016-09-02T00:00:00Z",
                 "hardwareCarePackEndDate": "2016-09-02T00:00:00Z",
                 "entitlements": [
                   {
                     "serviceType": "Wty: HP HW Maintenance Offsite Support",
                     "status": "Expired",
                     "statusCode": "5",
                     "warrantyStartDate": "2015-09-03T00:00:00Z",
                     "warrantyEndDate": "2016-09-02T00:00:00Z",
                     "warrantyType": "1",
                     "warrantyTypeDescription": "Factory warranty"
                   },
                   {
                     "serviceType": "Wty: HP Support for Initial Setup",
                     "status": "Expired",
                     "statusCode": "5",
                     "warrantyStartDate": "2015-09-03T00:00:00Z",
                     "warrantyEndDate": "2015-12-01T00:00:00Z",
                     "warrantyType": "1",
                     "warrantyTypeDescription": "Factory warranty"
                   }
                 ]
               }
             }
           }
         ]
       }
     }
     ```
  2. **CRITICAL TRAP — Product Number Required (`productSpecs.code: 406`):**
     When HP cannot uniquely identify the product from serial alone (`HU265BM18V`, `5CG0000000`, `5CD0000000` without PN):
     - `productSpecs`: `{"code": 406, "status": "NOT_ACCEPTABLE", "message": "Multiple products, need PN", "data": {"errorItems": ["Error from Verify API", "Multiple devices in verify response"]}}`
     - `warranty.data`: **still includes a candidate/ambiguous `"productNumber"` / `"altProductNumber"`** (e.g., `"J4Y51AA"` for `HU265BM18V`, `"T6E76LA"` for `5CG0000000`, `"T3L03LT"` for `5CD0000000`), while setting `"state": "MI"`, `"status": "Missing information"`, `"statusCode": 6`, `"entitlements": []`.
     - **Rule:** Never read or resubmit that candidate `altProductNumber`! Because `productSpecs.code == 406` / `state == "MI"` indicates HP demands a Product Number and none was supplied, return `PRODUCT ID NOT AVAILABLE`.
  3. **CRITICAL TRAP — SN/PN Mismatch (`productSpecs.code: 204`):**
     Tested `HU265BM18V` + wrong PN `7NM78PA`:
     - `productSpecs`: `{"code": 204, "status": "NO_CONTENT", "message": "Device not found, PN not matching with SN"}`
     - `warranty.data`: populated with dates for `7NM78PA#ACJ` (`2023-10-31T00:00:00Z`), which the Angular UI ignores because `productSpecs.code !== 200`! Always require `productSpecs.code == 200` before trusting `warranty.data` dates.

---

## 4. Live Behavior Matrix & Bot / CAPTCHA Observations

| Input Tested | `searchresult` (`verifyResponse`) | `warranty/specs` (`productSpecs` / `warranty`) | Observed UI Outcome & Target Status |
| :--- | :--- | :--- | :--- |
| `INVALID000` | `204` (`"Device Not Found"`) | `productSpecs.code: 204` (`"Device Not Found"`), `state: "UN"`, `statusCode: 4` | Inline `"We were unable to match your product..."` -> `NOT FOUND` |
| `HU265BM18V` (serial only, HP placeholder) | `406` on 2026-11-28; `200` (`Officejet Pro 8620`, `A7F65A`) on 2026-12-17 | `406`/`MI` when ambiguous; `200` when uniquely mapped | When `406` -> `PRODUCT ID NOT AVAILABLE`; when `200` -> `OK` (`dd-mm-yyyy`) |
| `5CG0000000` (serial only) | `406` (`"Multiple products, need PN"`) | `productSpecs.code: 406` (`"Multiple products, need PN"`), `state: "MI"`, `statusCode: 6` | Reveals Product Number field -> `PRODUCT ID NOT AVAILABLE` |
| `5CD0000000` (serial only) | `406` (`"Multiple products, need PN"`) | `productSpecs.code: 406` (`"Multiple products, need PN"`), `state: "MI"`, `statusCode: 6` | Reveals Product Number field -> `PRODUCT ID NOT AVAILABLE` |
| `CND0000000` / `MXL0000000` | `500` (`"Something happened..."`) | `productSpecs.code: 500` (Feign Verify deserialization fault), `state: "MI"` | `Service unavailable` modal -> `ERROR` |
| `HU265BM18V` + `J4Y51AA` | `200` (`HP Premium Messenger`) | `productSpecs.code: 200`, `warranty.code: 200`, `state: "OW"`, `2015-09-03` .. `2016-09-02` | Navigates to `/warrantyresult/...`; renders `Start date: September 03, 2015`, `End date: September 02, 2016` -> `OK` (`03-09-2015` .. `02-09-2016`) |
| `5CG0000000` + `T6E76LA` | `200` (`HP 245 G4 Notebook PC`) | `productSpecs.code: 200`, `warranty.code: 200`, `state: "OW"`, `2022-12-11` .. `2023-12-10` | Navigates to `/warrantyresult/...`; renders `Start date: December 11, 2022`, `End date: December 10, 2023` -> `OK` (`11-12-2022` .. `10-12-2023`) |
| `HU265BM18V` + `7NM78PA` (wrong PN) | `204` (`"Device not found, PN not matching with SN"`) | `productSpecs.code: 204` (`PN not matching with SN`) | Inline mismatch error (`Product Number: Verify...`) -> `NOT FOUND` |
| `ABC` / `AB/123` | Not called | Not called (`Submit` disabled) | `"The serial number entered is incorrect..."` -> `INVALID SERIAL FORMAT` |

### Anti-Bot / CAPTCHA Findings
1. **Google reCAPTCHA Enterprise (invisible):** Loaded on every page load via `https://www.google.com/recaptcha/enterprise.js?render=6LfX93IaAAAAAKlH_84kr8WSMGbZ-qDaxJxNzrnB` and an always-visible `256x60` badge anchor iframe (`iframe[src*="recaptcha/enterprise/anchor"]`).
   - **Important:** Do **not** treat `iframe[src*="recaptcha/enterprise/anchor"]` as a blocking CAPTCHA challenge, or every HP lookup will pause falsely! Only pause via `captcha_handler` when a visible challenge popup (`iframe[src*="recaptcha/enterprise/bframe"]`, `iframe[src*="recaptcha/api2/bframe"]`, `iframe[title*="recaptcha challenge" i]`), another visible CAPTCHA (`hcaptcha`, `turnstile`), or HTTP `403`/`429` / block page appears.
2. **Akamai Bot Manager:** Sets `_abck`, `bm_sz`, and `aka_client_code` cookies.
3. **Live result:** Across all headed Edge tests (`channel="msedge"`, `headless=False`) with 3–8 second pacing, invisible reCAPTCHA Enterprise resolved automatically with valid tokens and zero visual puzzles or `403`/`429` blocks.

---

## 5. Recommended `vendors["HP"]` Config Snippet

```json
    "HP": {
      "enabled": true,
      "url": "https://support.hp.com/in-en/check-warranty",
      "date_format": "%B %d, %Y",
      "selectors": {
        "serial_input": "#inputtextpfinder",
        "submit_button": "button.submitBtn, #FindMyProduct, #FindMyProductNumber",
        "product_id_input": "input[formcontrolname='productNumber']",
        "product_id_prompt": ".field-info.errorTxt.is-invalid-field, input[formcontrolname='productNumber']",
        "error_message": ".errorTitle, .field-info.errorTxt",
        "service_unavailable_modal": ".error-modal-container, .modal-content",
        "warranty_details_root": "app-warranty-details, .details-container, app-left-panel",
        "warranty_status": "#warrantyStatus .warrantyStatus, .warrantyStatus",
        "info_item": ".info-item",
        "cookie_accept": "#onetrust-accept-btn-handler",
        "cookie_banner": "#onetrust-banner-sdk",
        "captcha_indicator": "iframe[src*='recaptcha/enterprise/bframe' i], iframe[src*='recaptcha/api2/bframe' i], iframe[title*='recaptcha challenge' i], iframe[src*='hcaptcha' i], iframe[src*='turnstile' i], .h-captcha, #sec-if-cpt-container, #px-captcha, #challenge-running, #cf-challenge-running"
      },
      "api_endpoints": {
        "search_result": "/wcc-services/searchresult/",
        "warranty_specs": "/wcc-services/profile/devices/warranty/specs"
      }
    }
```
