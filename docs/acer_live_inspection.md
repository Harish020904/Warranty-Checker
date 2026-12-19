# Acer India Live Warranty Lookup Inspection

> **Browser tested:** Real Microsoft Edge via Playwright (`channel="msedge"`, `headless=False`)  
> **Scope:** Live read-only inspection of Acer India support & warranty endpoints (`in-en`), frontend bundles (`supportInput`, `NewProductSupport`, `common.bundle.js`), and browser-session API calls on 2026-12-17.

---

## 1. Live Entry URLs Observed

1. **Acer India Support Landing Page (Primary):**  
   `https://www.acer.com/in-en/support` (`HTTP 200`, title: `Support | Acer India`)
   - Hosts the Serial / SNID / Part Number search bar (`input[name="support"].search-box__input`).
2. **Product Support Target Page (when product resolved):**  
   `https://www.acer.com/in-en/support/product-support/<model>/downloads?sn=<SERIAL>`
3. **Static Limited Warranty Terms Page (reference PDFs only, no lookup form):**  
   `https://www.acer.com/in-en/support/warranty/wst` (`Limited Warranty | Acer India` — displays static PDF table by product family, not a per-serial lookup).
4. **Legacy India Warranty Inquiry Link (Broken):**  
   `"Warranty Inquiry"` link on `/in-en/support` (`https://apn.acer.co.in/Rpt/EC_CustomerView.aspx`) redirected to `HTTP 404` (`https://apn.acer.co.in/Main/PageNotFound`).

---

## 2. Exact DOM Structure & Frontend Logic (`supportInput` & `NewProductSupport`)

- **Cookie Consent Banner (OneTrust):** `#onetrust-banner-sdk` / `#onetrust-accept-btn-handler` (`"Accept All"`).
- **Support Search Input (`input[name="support"]`):**
  - Placeholder: `"Example: NKV5AA0034471244579900"`
  - Attributes: `data-check-endpoint="/in-en/api/support/find"`, `data-searchpage="/in-en/search/search-support"`, `data-supporthome="/in-en/support/product-support"`, `maxlength="50"`.
- **Inline Error Element:** `p#error_msgs.support-dm__label` with `data-msgs='["Part Number not found.","Serial Number not found.","SNID not found."]'`.
- **Client-side input classification (`supportInput.bundle.js`):**
  - 22 alphanumeric chars (`^[A-Z0-9]{22}$`): Serial Number -> lookup code `"03"`
  - 11 digits (`^[0-9]{11}$`): SNID -> lookup code `"04"`
  - Part Number (`^[A-Z]{2}.[A-Z0-9]{5}.[A-Z0-9]{3}$`): lookup code `"01"` (`BL*`) / `"02"`
- **Product Support Warranty Container (`NewProductSupport.bundle.js`):**
  - Container: `#warrantyContainer`
  - Renders `warrantyInfo` fields (`warrantyExpireDate` formatted via helper, `"No Acer Warranty"` when `warrantyType == "NoWarranty"`, or `NoSNIDurlAtStatement` when warranty lookup returns `null`).

---

## 3. Observed Network Endpoints & JSON Schemas

### 3.1 Product Resolution (`GET`)
- **Endpoint:** `GET https://www.acer.com/in-en/api/support/find/<type_code>/<SERIAL_OR_SNID>`
  - Tested live on `03/NKV5AA0034471244579900`, `03/NXEF2SI001123456789012`, `04/11111111111`:
  - Response (`200 OK`): `{"$id": "1", "url": ""}` (when not found) or `{"$id": "1", "url": "/<Model>/downloads"}` (when product exists).

### 3.2 Warranty Query (`POST`)
- **Endpoint:** `POST https://www.acer.com/in-en/microService/queryWarranty`
- **Headers:** `Content-Type: application/json`
- **Payload:** `{"sn": "<SERIAL_OR_SNID>"}`
- **Observed / Bundle Schema (`200 OK`):**
  - Not found / invalid serial: `{"warrantyInfo": null}` (observed live for `NKV5AA0034471244579900`).
  - Valid serial (`NewProductSupport` bundle + live structure):
    ```json
    {
      "warrantyInfo": {
        "country": "US",
        "warrantyExpireDate": "2023-11-05",
        "reveal": "Y",
        "warrantyType": "...",
        "sn": "...",
        "purchaseLink": "...",
        "esp": "..."
      }
    }
    ```
  - **Start Date Note:** Acer's `queryWarranty` schema exposes `warrantyExpireDate` (`YYYY-MM-DD`) and does **not** expose a warranty start date -> adapter outputs blank `Warranty Start`, `Status = OK`, `Error = "start date not shown by vendor"`.

---

## 4. Anti-Bot / Akamai HTTP/2 Behavior (Important!)

- Acer runs Akamai Bot Manager (`https://www.acer.com/akam/13/a59c4fe`, sensor script `CZkJVSYYGcHfC3XQULKyCY18KRU/...`) and mPulse (`c.go-mpulse.net`).
- **Observed live timing behavior in Edge (`channel="msedge"`, `headless=False`):**
  - Executing in-page `fetch()` calls to `/in-en/api/support/find/...` and `/in-en/microService/queryWarranty` **immediately after `page.goto(..., wait_until="domcontentloaded")`** consistently returned **HTTP 200** (`{"$id":"1","url":""}` and `{"warrantyInfo": null}`).
  - Waiting `3–8` seconds on the page after load before navigating or sending XHRs allowed Akamai's background sensor to flag `navigator.webdriver === true`, causing `net::ERR_HTTP2_PROTOCOL_ERROR` / `TypeError: Failed to fetch` on subsequent requests in that browser context (for example, submitting the input after waiting 7 seconds triggered `ERR_HTTP2_PROTOCOL_ERROR`, and Acer's frontend fell back to displaying `"Serial Number not found."`).
- **Adapter implication:** Trigger the initial `fetch()` checks right after `domcontentloaded`, detect `Failed to fetch` / `ERR_HTTP2_PROTOCOL_ERROR` as transient/blocked errors rather than false `NOT FOUND`, and surface `HTTP 403`/`429` or challenge pages through `captcha_handler`.

---

## 5. Primary Public Endpoint: `https://apn.acer.co.in/Acer/WarrantyValidation` (Added 2026-12-18)

Live browser inspection (`2026-12-18`) confirmed that while `https://apn.acer.co.in/` redirects to a partner login and `/Rpt/EC_CustomerView.aspx` returns `404`, **`https://apn.acer.co.in/Acer/WarrantyValidation`** (`HTTP 200`, `WarrantyValidation - Acer Application`) loads publicly without login, CAPTCHA, or Akamai HTTP/2 blocks.

- **Form Elements:**
  - Radio selector: `input[name="validationType"]` (`warrantyValidation` checked by default, `serialTracking` alternate).
  - Serial input: `#serialno` (`name="serial_no"`, `type="text"`, client validation `/^[a-zA-Z0-9]+$/`).
  - Search button: `button.submit-button.serialnobtn` (`type="button"`).
  - Validation span: `span.SerialNoErrormessage`; Result container: `#ECCustomerViewPartialviewdiv` / `#cbd`.
- **Network Endpoint & Payload:**
  - **Endpoint:** `POST https://apn.acer.co.in/Acer/WarrantyValidationDetails`
  - **Content-Type:** `application/x-www-form-urlencoded; charset=UTF-8`
  - **Body:** `Serial_no=<SERIAL>`
  - **Note on DevTools `"Paused in debugger"`:** Acer's own inline click handler contains literal `debugger` statements before `$.ajax` and inside `success`. Calling `POST /Acer/WarrantyValidationDetails` via same-origin `fetch()` avoids `#pageloader` overlay delays and `debugger` pauses cleanly.
- **Response Formats (`200 OK`):**
  - **Valid serial (`text/html`):** HTML fragment containing a `Product Information` table (`Product Serial Number`, `Product SNID`, `Alternate Serial Number`, `Easy Care Serial Number`, `Product Model`, `Model Description`, `Warranty Type`, `Warranty Description`, **`Installation Date`** `dd/mm/yyyy` -> `Warranty Start`, and **`Warranty Expiry Date`** `dd/mm/yyyy` -> `Warranty End`).
  - **Invalid/not found (`application/json`):** `"Incorrect Serial Number."` (or `"Incorrect Serial Number or Easy Care number"`).
- **Resources Observed (`36` HTTP requests on initial load):** `/Acer/WarrantyValidation`, `app.js`, `jquery.min.js`, `bootstrap.min.js`, `jqGrid`, `select2`, `bootstrap-datepicker`, `morris.min.js`, `raphael-min.js`, `jszip.min.js`, CSS assets, `Acer-Logo_2011.png`, `page-loader.GIF` (note: two non-critical assets `/LayoutContent/Assets/js/jqgrid.js` and `/assets/plugins/switchery/switchery.min.js` return 404).
